"""Job handlers (TDD §20). Each sets the acting user (or '') through db scopes before any access.

Handlers call the agent entry points through `deps.ports` (real agents once W-C/W-D are merged,
StubAgents otherwise; see app/jobs/ports.py).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx

from app.agents.memory.edit import recently_removed_labels
from app.common.concurrency import gather_bounded, limit_for
from app.config import loader
from app.contracts.brief import AudioManifest, BriefScript
from app.contracts.digest import Digest, DigestEntry, StoryFeatures
from app.contracts.sources import HeadlineObservation
from app.db.ids import new_id
from app.db.memory_io import load_memory, save_memory
from app.jobs.agent_inputs import (
    newsroom_history,
    open_question_from_row,
    prior_outcomes,
    save_stories,
    session_record,
    shown_history,
)
from app.jobs.deps import Deps
from app.jobs.ports import UserCtx
from app.jobs.queue import ON_DEMAND_PRIORITY, Job
from app.speech.render import PartialRender, render_brief_audio

log = logging.getLogger(__name__)

Handler = Callable[[Deps, Job], Awaitable[None]]
HANDLERS: dict[str, Handler] = {}


class PermanentJobError(Exception):
    """Don't retry (bad payload, missing user, …)."""


def handler(name: str) -> Callable[[Handler], Handler]:
    def deco(fn: Handler) -> Handler:
        HANDLERS[name] = fn
        return fn

    return deco


def budget_for(name: str) -> dict[str, Any]:
    raw = (loader.agent().get("budgets") or {}).get(name, {})
    return {k: v for k, v in raw.items() if k in ("input_tokens", "output_tokens", "searches", "fetches")}


def flags_for(arm: str) -> Any:
    try:
        return loader.experiment(arm).flags
    except FileNotFoundError:
        return loader.experiment("full").flags


def local_today(tz: str, now: datetime) -> date:
    try:
        return now.astimezone(ZoneInfo(tz)).date()
    except (KeyError, ValueError):
        return now.astimezone(UTC).date()


def save_trace(deps: Deps, kind: str, name: str, trace: Any) -> str | None:
    """Write an agent trace to $TRACE_DIR/<kind>/<name>.json (optional; for debugging and smoke runs)."""
    if not deps.settings.trace_dir or trace is None or not hasattr(trace, "model_dump_json"):
        return None
    path = Path(deps.settings.trace_dir) / kind / f"{name}.json"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(trace.model_dump_json(indent=1))
    except OSError:
        log.exception("could not write trace %s", path)
        return None
    return str(path)


def _need_user(job: Job) -> UUID:
    if job.user_id is None:
        raise PermanentJobError(f"{job.type} needs user_id")
    return job.user_id


# ---- newsroom -----------------------------------------------------------------------------------------


def digest_from_rows(d: dict[str, Any], entries: list[dict[str, Any]]) -> Digest:
    return Digest(
        digest_id=d["id"],
        run_id=d["run_id"],
        beat=d["beat"],
        at=d["at"],
        version=d["version"],
        entries=[
            DigestEntry(
                story_id=e["story_id"],
                headline=e["headline"],
                summary=e["summary"],
                subtopics=list(e["subtopics"] or []),
                entities=list(e["entities"] or []),
                importance=e["importance"],
                evidence=[str(x) for x in e["evidence"] or []],
                is_update_of=e["is_update_of"],
                importance_rules=e["importance_rules"],
                features=StoryFeatures.model_validate(e["features"] or {}),
                urls=list(e["urls"] or []),
            )
            for e in entries
        ],
    )


async def save_digest(s: Any, digest: Digest) -> None:
    await s.digests.upsert(
        id=digest.digest_id, run_id=digest.run_id, beat=digest.beat, at=digest.at, version=digest.version
    )
    for e in digest.entries:
        await s.digest_entries.upsert(
            digest_id=digest.digest_id,
            story_id=e.story_id,
            headline=e.headline,
            summary=e.summary,
            subtopics=e.subtopics,
            entities=e.entities,
            importance=e.importance,
            importance_rules=e.importance_rules,
            evidence=e.evidence,
            is_update_of=e.is_update_of,
            features=e.features,
            urls=e.urls,
        )


async def collect_observations(
    deps: Deps, ctx: Any, beat_id: str, sources: list[Any], at: datetime
) -> list[HeadlineObservation]:
    """N1: call every headline source of the beat (bounded concurrency), merged in config order.

    A source that returns an error result is logged and skipped. A source that raises still fails the
    job (as the sequential loop did), after the other sources have finished.
    """
    tool = deps.tools["headline_source"]
    results = await gather_bounded(
        [lambda src=src: tool(ctx, source_id=src.id, at=at) for src in sources],
        limit_for("headline_sources"),
        return_exceptions=True,
    )
    observations: list[HeadlineObservation] = []
    for src, r in zip(sources, results, strict=True):
        if isinstance(r, BaseException):
            raise r
        if r.ok:
            observations.extend(r.data.observations)
        else:
            log.warning("newsroom %s: source %s skipped: %s", beat_id, src.id, r.error)
    return observations


@handler("newsroom_run")
async def newsroom_run(deps: Deps, job: Job) -> None:
    beat_id = job.payload["beat"]
    at = datetime.fromisoformat(job.payload["at"])
    beat = loader.beats().get(beat_id)
    if beat is None:
        raise PermanentJobError(f"unknown beat {beat_id}")
    run_row_id = new_id("nr")
    async with deps.db.system_scope() as s:
        await s.newsroom_runs.insert(id=run_row_id, beat=beat_id, at=at, status="running")
    ctx = deps.tool_ctx(budget=budget_for("newsroom_run"), job_id=job.id, role="newsroom")
    observations = await collect_observations(deps, ctx, beat_id, beat.headline_sources, at)
    if not observations:
        # Don't publish an empty digest over the last good one (e.g. source adapters not wired yet).
        async with deps.db.system_scope() as s:
            await s.newsroom_runs.update(run_row_id, status="no_observations")
        log.warning("newsroom %s at %s: no observations from any source; digest not updated", beat_id, at)
        return
    async with deps.db.system_scope() as s:
        rows = [{"id": new_id("ob"), **o.model_dump()} for o in observations]
        await s.headline_observations.insert_many(rows)
        history = await newsroom_history(s, beat_id, at)
        prev = await s.digests.latest(beat_id, at, real_only=_real(deps))
    digest, trace = await deps.ports.run_newsroom(
        beat_id,
        at,
        observations,
        deps.model_client,
        deps.tools,
        flags_for("full"),
        history=history,
        previous_run_at=prev["at"] if prev and prev["at"] < at else None,
        job_id=str(job.id),
    )
    async with deps.db.system_scope() as s:
        await save_digest(s, digest)
        await save_stories(s, getattr(trace, "stories", None) or [])
        await s.newsroom_runs.update(
            run_row_id, status="done", trace_uri=save_trace(deps, "newsroom", digest.digest_id, trace)
        )
    await write_digest_notes(deps, digest, job_id=str(job.id))


async def write_digest_notes(deps: Deps, digest: Digest, *, job_id: str | None = None) -> int:
    """Shared story notes for the new digest (`story_notes` in config/agent.yaml), stored in `story_notes`.

    Skipped without a model client (no key: the quick start still works) or with placeholder agents. A
    failure is logged and never fails the newsroom job: the digest is already saved. Returns notes stored.
    """
    from app.agents.newsroom.note_store import DbNoteStore
    from app.agents.newsroom.notes import StoryNotesSettings, write_story_notes

    st = StoryNotesSettings.from_config()
    if not st.enabled:
        return 0
    if deps.model_client is None or not _real(deps):
        log.info("story notes for %s skipped: no model client configured", digest.digest_id)
        return 0
    store = DbNoteStore(deps.db, run_id=digest.run_id)
    try:
        run = await write_story_notes(
            digest,
            deps.model_client,
            deps.tools,
            settings=st,
            now=deps.clock(),
            job_id=job_id,
            existing=store,
        )
        n = await store.put_many(run.notes)
    except Exception:
        log.exception("story notes for %s failed; digest kept without notes", digest.digest_id)
        return 0
    save_trace(deps, "notes", digest.digest_id, run.trace)
    log.info("story notes for %s: %s", digest.digest_id, run.summary())
    return n


# ---- chief of staff -------------------------------------------------------------------------------------


def _real(deps: Deps) -> bool:
    """Real agents never build on StubAgents placeholder digests (e.g. left by a run without a key)."""
    return getattr(deps.ports, "name", "") != "stub"


async def latest_digests(deps: Deps, at: datetime) -> list[Digest]:
    out = []
    async with deps.db.system_scope() as s:
        for beat_id in loader.beats():
            d = await s.digests.latest(beat_id, at, real_only=_real(deps))
            if d:
                out.append(digest_from_rows(d, await s.digest_entries.list(digest_id=d["id"])))
    return out


# A first brief requested right after onboarding (GET /api/briefs/today, or the scheduler) must not
# start before onboarding_seed has stored the user's interests, or it is built for nobody in particular.
SEED_WAIT_S = 120.0
SEED_POLL_S = 1.0


async def wait_for_onboarding_seed(deps: Deps, uid: UUID) -> None:
    waited = 0.0
    while True:
        async with deps.db.system_scope() as s:
            row = await s.fetch_one(
                "select count(*) as n from jobs where type = 'onboarding_seed' and user_id = %s"
                " and status in ('queued', 'running')",
                [str(uid)],
            )
        if not row or not row["n"]:
            return
        if waited >= SEED_WAIT_S:
            log.warning("cos_daily for %s: onboarding_seed pending after %.0f s; going ahead", uid, waited)
            return
        await asyncio.sleep(SEED_POLL_S)
        waited += SEED_POLL_S


# On a fresh install the worker builds every beat's first digest at startup (3-5 min). A brief started
# before then would have no shared news ("big news" slots empty), so cos_daily waits for those runs.
# It only waits while a beat has no digest from the last 24 h and a newsroom_run is queued or running,
# so a routine scheduled refresh never delays a brief.
NEWS_WAIT_S = 480.0
NEWS_POLL_S = 2.0
NEWS_FRESH = timedelta(hours=24)


async def news_pending(s: Any, now: datetime) -> bool:
    """True while today's first shared news is still being gathered (see NEWS_WAIT_S)."""
    row = await s.fetch_one(
        "select count(*) as n from jobs where type = 'newsroom_run' and run_id = 'live'"
        " and status in ('queued', 'running')"
    )
    if not row or not row["n"]:
        return False
    for beat_id in loader.beats():
        d = await s.digests.latest(beat_id, now, real_only=True)
        if d is None or d["at"] < now - NEWS_FRESH:
            return True
    return False


async def wait_for_news(deps: Deps, uid: UUID) -> None:
    waited = 0.0
    while True:
        async with deps.db.system_scope() as s:
            pending = await news_pending(s, deps.clock())
        if not pending:
            return
        if waited >= NEWS_WAIT_S:
            log.warning(
                "cos_daily for %s: first newsroom runs pending after %.0f s; going ahead", uid, waited
            )
            return
        if waited == 0:
            log.info("cos_daily for %s: waiting for today's first news digests", uid)
        await asyncio.sleep(NEWS_POLL_S)
        waited += NEWS_POLL_S


def _cos_note_store(deps: Deps, uid: Any) -> Any:
    """Shared story notes for the brief writer (read in the user's scope); None if unavailable."""
    try:
        from app.agents.newsroom.note_store import DbNoteStore
    except ImportError:
        return None
    return DbNoteStore(deps.db, uid, run_id="live")


@handler("cos_daily")
async def cos_daily(deps: Deps, job: Job) -> None:
    uid = _need_user(job)
    await wait_for_onboarding_seed(deps, uid)
    await wait_for_news(deps, uid)
    now = deps.clock()
    arm = job.payload.get("arm", "full")
    async with deps.db.user_scope(uid) as s:
        prof = await s.profiles.me()
        if prof is None:
            raise PermanentJobError("user no longer exists")
        local_date = (
            date.fromisoformat(job.payload["local_date"])
            if job.payload.get("local_date")
            else local_today(prof["timezone"], now)
        )
        existing = await s.briefs.find_one(local_date=local_date, arm=arm, run_id="live")
        if existing and existing["status"] in ("ready", "rendering"):
            return
        memory = await load_memory(s, local_date)
        history = await shown_history(s, local_date)
        questions = await s.open_questions.list(status=["answered", "unanswerable"])
    brief_id = existing["id"] if existing else new_id("br")
    user_ctx = UserCtx(
        user_id=str(uid),
        run_id="live",
        local_date=local_date,
        now=now,
        timezone=prof["timezone"],
        brief_id=brief_id,
        arm=arm,
        job_id=job.id,
        settings=prof["settings"],
    )
    script, packs, trace = await deps.ports.run_cos_daily(
        user_ctx,
        await latest_digests(deps, now),
        memory,
        history,
        [open_question_from_row(q) for q in questions],
        flags_for(arm),
        deps.model_client,
        deps.tools,
        note_store=_cos_note_store(deps, uid),
    )
    script = script.model_copy(update={"brief_id": brief_id, "user_id": str(uid)})
    story_set = getattr(trace, "story_set", None)  # UserStorySet from the real agent; None from stubs
    if story_set is not None:
        story_set = story_set.model_copy(update={"brief_id": brief_id, "user_id": str(uid)})
    async with deps.db.user_scope(uid) as s:
        await s.briefs.upsert(
            conflict=("user_id", "run_id", "local_date", "arm"),
            id=brief_id,
            local_date=local_date,
            arm=arm,
            status="rendering",
            script=script,
            story_set=story_set,
            trace_uri=save_trace(deps, "cos", brief_id, trace),
        )
        for p in packs:
            await s.source_packs.upsert(brief_id=brief_id, story_id=p.story_ref, pack=p)
        if questions:
            await s.open_questions.update_where({"id": [q["id"] for q in questions]}, status="delivered")
    await deps.queue.enqueue(
        "tts_render", {"brief_id": brief_id}, user_id=uid, dedupe_key=f"tts:{brief_id}", priority=job.priority
    )


@handler("tts_render")
async def tts_render(deps: Deps, job: Job) -> None:
    uid = _need_user(job)
    async with deps.db.user_scope(uid) as s:
        b = await s.briefs.get(job.payload["brief_id"])
    if b is None:
        raise PermanentJobError("brief not found")
    manifest = None
    if deps.tts is not None:
        script = BriefScript.model_validate(b["script"])
        # A retry reuses the segments an earlier attempt rendered (kept on the brief while rendering).
        prev = b.get("audio_manifest") if b.get("status") == "rendering" else None
        done = AudioManifest.model_validate(prev).segments if prev else []
        try:
            writer = loader.agent().get("writer") or {}
            default_audio = "story" if writer.get("style", "narrative") == "narrative" else "sentence"
            by_story = writer.get("audio", default_audio) == "story"
            manifest = await render_brief_audio(
                script, deps.tts, deps.storage, voice=None, done=done, by_story=by_story
            )
        except PartialRender as e:
            if e.segments:
                partial = AudioManifest(brief_id=script.brief_id, segments=e.segments)
                async with deps.db.user_scope(uid) as s:
                    await s.briefs.update(b["id"], audio_manifest=partial)
            raise
        if manifest.skipped:
            log.warning("tts_render %s: left out of the audio: %s", b["id"], manifest.skipped)
    else:
        log.info("tts_render %s: no TTS provider configured; brief served without audio", b["id"])
    async with deps.db.user_scope(uid) as s:
        await s.briefs.update(b["id"], status="ready", audio_manifest=manifest, ready_at=deps.clock())


# ---- memory / sessions ------------------------------------------------------------------------------------


@handler("memory_update")
async def memory_update(deps: Deps, job: Job) -> None:
    uid = _need_user(job)
    sid = job.payload["session_id"]
    async with deps.db.user_scope(uid) as s:
        got = await session_record(s, sid)
        if got is None:
            raise PermanentJobError("session not found")
        record, brief = got
        memory = await load_memory(s, deps.clock().date())
        prior = await prior_outcomes(s, sid)
        suppressed = await recently_removed_labels(s, deps.clock())
    new_memory, report = await deps.ports.memory_update(
        memory,
        record,
        flags_for((brief or {}).get("arm", "full")),
        deps.model_client,
        prior_sessions=prior,
        now=deps.clock(),
        job_id=str(job.id),
        suppressed=suppressed,
    )
    async with deps.db.user_scope(uid) as s:
        await save_memory(s, new_memory)
        if report is not None:
            await s.sessions.update(
                sid,
                memory_outcome={
                    "outcome": report.outcome,
                    "report": report.model_dump(mode="json", exclude={"outcome"}),
                },
            )


@handler("followup_research")
async def followup_research(deps: Deps, job: Job) -> None:
    uid = _need_user(job)
    qid = job.payload["question_id"]
    async with deps.db.user_scope(uid) as s:
        q = await s.open_questions.update(qid, status="researching")
    if q is None:
        raise PermanentJobError("question not found")
    result = await deps.ports.run_followup(
        {
            **{k: q[k] for k in ("id", "question", "context", "story_ref", "created_at")},
            "user_id": q["user_id"],
            "run_id": q["run_id"],
            "job_id": job.id,
        },
        deps.model_client,
        deps.tools,
    )
    status = "answered" if result.get("status") == "answered" else "unanswerable"
    cites = [c for sent in result.get("answer_sentences", []) for c in sent.get("cites", [])]
    async with deps.db.user_scope(uid) as s:
        await s.open_questions.update(
            qid, status=status, answer=result, citations=cites, answered_at=deps.clock()
        )


@handler("onboarding_seed")
async def onboarding_seed(deps: Deps, job: Job) -> None:
    uid = _need_user(job)
    interests = await deps.ports.extract_onboarding(uid, job.payload.get("text", ""), deps.model_client)
    async with deps.db.user_scope(uid) as s:
        for i in interests:
            await s.interests.upsert(conflict=("user_id", "run_id", "id"), **i.model_dump())
        prof = await s.profiles.me()
    if prof is None:
        raise PermanentJobError("user no longer exists")
    d = local_today(prof["timezone"], deps.clock())
    await deps.queue.enqueue(
        "cos_daily",
        {"local_date": d.isoformat()},
        user_id=uid,
        dedupe_key=f"cos:{uid}:{d}",
        priority=ON_DEMAND_PRIORITY,
    )


@handler("daily_snapshot")
async def daily_snapshot(deps: Deps, job: Job) -> None:
    uid = _need_user(job)
    d = date.fromisoformat(job.payload["local_date"])
    async with deps.db.user_scope(uid) as s:
        snap = await load_memory(s, d)
        await s.memory_snapshots.upsert(
            conflict=("user_id", "run_id", "as_of_date"), as_of_date=d, payload=snap
        )


# ---- system ------------------------------------------------------------------------------------------------


@handler("cleanup")
async def cleanup(deps: Deps, job: Job) -> None:
    now = deps.clock()
    n_audio = await deps.storage.delete_older_than(now - timedelta(days=7))  # TDD §10.4
    async with deps.db.system_scope() as s:
        n_jobs = await s.execute(
            "delete from jobs where status in ('done', 'cancelled') and finished_at < %s",
            [now - timedelta(days=14)],
        )
        await s.execute("delete from worker_heartbeats where seen_at < %s", [now - timedelta(days=1)])
    log.info("cleanup: %s audio objects, %s jobs removed", n_audio, n_jobs)


@handler("spend_guard")
async def spend_guard(deps: Deps, job: Job) -> None:
    cfg = loader.agent().get("spend_guard", {})
    thresholds = sorted(cfg.get("alert_pct", [40, 60, 80]))
    pause_at = cfg.get("pause_eval_at_pct", 60)
    credits = {"openrouter": deps.settings.credit_openrouter_usd, "tinker": deps.settings.credit_tinker_usd}
    paused: list[str] = []
    async with deps.db.system_scope() as s:
        spend = await s.llm_calls.spend_by_provider()
        for provider, usd in spend.items():
            credit = credits.get(provider)
            if not credit:
                continue
            pct = 100.0 * usd / credit
            for t in thresholds:
                if pct >= t:
                    await s.execute(
                        "insert into admin_alerts (key, kind, message) values (%s, 'spend', %s)"
                        " on conflict (key) do nothing",
                        [
                            f"spend:{provider}:{t}",
                            f"{provider} spend ${usd:.2f} is {pct:.0f}% of ${credit:.0f}",
                        ],
                    )
            if thresholds and pct >= thresholds[0]:
                log.warning("spend_guard: %s at %.0f%% of credit", provider, pct)
            if pct >= pause_at:
                paused.append(provider)
    if paused:
        n = await deps.queue.pause_types("eval_%")
        log.warning("spend_guard: paused %s queued eval jobs (%s over %s%%)", n, paused, pause_at)


@handler("delete_user")
async def delete_user(deps: Deps, job: Job) -> None:
    """Runs after DELETE /api/me removed the per-user rows: purge storage + ledger links + auth user."""
    uid = _need_user(job)
    await deps.storage.delete_prefix(f"{uid}/")
    async with deps.db.system_scope() as s:
        await s.execute("update llm_calls set user_id = null where user_id = %s", [uid])
    await deps.queue.cancel_for_user(uid)
    st = deps.settings
    if st.supabase_url and st.supabase_service_role_key:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.delete(
                f"{st.supabase_url.rstrip('/')}/auth/v1/admin/users/{uid}",
                headers={
                    "Authorization": f"Bearer {st.supabase_service_role_key}",
                    "apikey": st.supabase_service_role_key,
                },
            )
        if r.status_code not in (200, 204, 404):
            raise RuntimeError(f"auth user deletion failed: HTTP {r.status_code}")
