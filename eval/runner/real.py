"""The real agent behind the replay runner (EP-2, docs/eval-plan.md).

`RealAgent` implements `AgentEntryPoints` (eval/runner/interfaces.py) over the same agent code the app
runs, in process and without Postgres:

- newsroom: `run_newsroom` over a collected day's observations (`eval/days/<day>/<beat>/`), then shared
  story notes for every digest story (kept per day, saved next to the digest for reuse);
- per user: memory as an in-memory `MemorySnapshot` (seeded by `extract_onboarding`), brief history as
  `ShownStory` rows rebuilt with the app's own `shown_from_script`, prior session outcomes;
- `cos_daily`: `run_cos_daily` with the run's experiment flags;
- session: `VoiceSession` in text mode with a `MemorySessionStore`, wired to the simulator through an
  in-process transport (no WebSocket);
- `memory_update`: `update_memory_after_session` on a `SessionRecord` built from the store.

Claim check (C8): `install_c8_capture` wraps the C8 entry point the cos pipeline calls
(`app.agents.cos.pipeline.settle_stories`) at the harness level, so each day record keeps every story's
pre-C8 draft and its source pack in `cos["c8_pre"]` (T2 judges pre- vs post-C8 stories of the same run;
no `app/` change, and the wrapper only records: it passes the call through unchanged).

Tools run on their live backends with `mode="live"` and the simulated time as `now`; search is capped at
that time and fetches are recorded (eval/runner/replay_tools.py). Follow-up research is not run (T5 is
cut for the Dec 2026 evaluation); bookmarks are recorded.

Factory for the CLI: `python -m eval.runner run --manifest m.yaml --agent eval.runner.real:factory
--sim-client eval.runner.real:sim_client`.
"""

from __future__ import annotations

import asyncio
import contextvars
import gzip
import json
import os
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from app.agents.cos import run_cos_daily
from app.agents.memory.onboarding import extract_onboarding
from app.agents.memory.reflect import update_memory_after_session
from app.agents.newsroom import run_newsroom
from app.agents.newsroom.note_store import InMemoryNoteStore
from app.agents.newsroom.notes import write_story_notes
from app.agents.voice.context import is_resume_command
from app.agents.voice.session import VoiceConfig, VoiceSession
from app.agents.voice.store import MemorySessionStore
from app.config import loader
from app.contracts.agent_io import (
    SessionOutcome,
    SessionRecord,
    ShownStory,
    TranscriptTurn,
    UserContext,
)
from app.contracts.brief import Candidate
from app.contracts.common import TokenBudget, TraceCtx
from app.contracts.digest import Digest
from app.contracts.memory import MemorySignal, MemorySnapshot, SessionContext
from app.contracts.notes import StoryNote
from app.contracts.session import ClientMessage, ServerMessage
from app.contracts.sources import HeadlineObservation
from app.contracts.tools import ToolContext
from app.jobs.agent_inputs import shown_from_script
from eval.runner.interfaces import DailyBrief, RunContext
from eval.runner.replay_tools import ReplayLog, replay_tools
from eval.runner.traces import RUNS_DIR

DAYS_DIR = Path(os.environ.get("EVAL_DAYS_DIR", "eval/days"))
# Pre-C8 drafts of the cos_daily call running in this context (see install_c8_capture).
_C8_SINK: contextvars.ContextVar[list[dict[str, Any]] | None] = contextvars.ContextVar(
    "c8_sink", default=None
)
HISTORY_DAYS = 14
PRIOR_SESSIONS = 10


def load_day_observations(days_dir: Path, d: date, beat: str) -> list[HeadlineObservation]:
    """A collected evaluation day's observations (`eval/days/<day>/<beat>/observations.jsonl[.gz]`)."""
    base = days_dir / d.isoformat() / beat
    gz, plain = base / "observations.jsonl.gz", base / "observations.jsonl"
    if gz.exists():
        text = gzip.decompress(gz.read_bytes()).decode()
    elif plain.exists():
        text = plain.read_text()
    else:
        raise FileNotFoundError(f"no collected observations for {d} {beat} in {days_dir}")
    return [HeadlineObservation.model_validate_json(x) for x in text.splitlines() if x]


# ---- in-process transport -------------------------------------------------------------------------


class InProcessTransport:
    """The simulator's `SessionTransport` over a `VoiceSession` in the same process."""

    def __init__(self) -> None:
        self.out: asyncio.Queue[ServerMessage] = asyncio.Queue()
        self.session: VoiceSession | None = None

    async def deliver(self, msg: Any) -> None:  # VoiceSession's `send`
        await self.out.put(msg)

    async def send(self, msg: ClientMessage) -> None:
        assert self.session is not None
        await self.session.handle(msg)

    def drain(self) -> int:
        n = 0
        while not self.out.empty():
            self.out.get_nowait()
            n += 1
        return n

    async def recv(self, timeout_s: float | None = None) -> ServerMessage | None:
        try:
            return await asyncio.wait_for(self.out.get(), timeout=timeout_s)
        except TimeoutError:
            return None


class _TrackedSession(VoiceSession):
    """VoiceSession that also logs its own voice tools (get_story, bookmark_question, update_interests,
    save...) in the replay log, so per-turn tool attribution sees them; core tools (search, fetch) are
    logged by the replay wrappers."""

    eval_log: ReplayLog | None = None

    async def _run_voice_tool(self, call, turn_id, nav):  # noqa: ANN001, ANN202
        if self.eval_log is not None:
            self.eval_log.calls.append(call.name)
        return await super()._run_voice_tool(call, turn_id, nav)


# ---- per-user state -------------------------------------------------------------------------------


@dataclass
class UserState:
    user_id: str
    profile_id: str
    memory: MemorySnapshot
    history: list[ShownStory] = field(default_factory=list)
    outcomes: list[SessionOutcome] = field(default_factory=list)
    briefs: dict[str, DailyBrief] = field(default_factory=dict)  # session_id -> brief
    sessions: dict[str, dict[str, Any]] = field(default_factory=dict)  # session_id -> live objects
    last_trace: Any = None  # the latest cos_daily trace (its stored set feeds the session)


def _signal(sig: dict[str, Any], session_id: str, at: datetime) -> MemorySignal:
    return MemorySignal(
        session_id=session_id,
        type=sig["type"],
        story_ref=sig.get("story_ref"),
        interest_hint=sig.get("interest_hint"),
        strength=sig.get("strength", 1.0),
        explicit=sig.get("explicit", False),
        turn_id=sig.get("turn_id"),
        payload=sig.get("payload") or {},
        created_at=at,
    )


def pre_c8_record(order: list[str], units: dict[str, Any], ctx: Any) -> dict[str, Any]:
    """Each story's draft as it enters the claim check: its spoken `story` sentences (the same unit the
    T2 judge grades on the final brief) and the source pack the check and the judge use."""
    stories: dict[str, Any] = {}
    for ref in order:
        u = units.get(ref)
        if u is None:
            continue
        pack = (ctx.packs or {}).get(ref)
        stories[ref] = {
            "sentences": [
                {"sid": s.sid, "text": s.text} for s in u.body if s.kind == "story" and s.story_ref
            ],
            "pack": pack.model_dump(mode="json") if pack is not None else None,
        }
    return {"check": bool(ctx.check), "order": [r for r in order if r in units], "stories": stories}


def install_c8_capture() -> None:
    """Wrap `settle_stories` where the cos pipeline looks it up (idempotent). The wrapper records the
    pre-C8 units into the current context's sink (set by `RealAgent.cos_daily`) and then calls the
    original with the same arguments; outside a sink it is a plain pass-through."""
    from app.agents.cos import pipeline

    orig = pipeline.settle_stories
    if getattr(orig, "_eval_c8_capture", False):
        return

    async def settle_stories(cc, order, units, reserves, ctx, **kw):  # noqa: ANN001, ANN202
        sink = _C8_SINK.get()
        if sink is not None:
            try:
                sink.append(pre_c8_record(list(order), units, ctx))
            except Exception as e:  # noqa: BLE001 - recording must never change the agent's run
                sink.append({"error": f"{type(e).__name__}: {e}"[:300]})
        return await orig(cc, order, units, reserves, ctx, **kw)

    settle_stories._eval_c8_capture = True  # type: ignore[attr-defined]
    settle_stories.__wrapped__ = orig  # type: ignore[attr-defined]
    pipeline.settle_stories = settle_stories


class RealAgent:
    def __init__(
        self,
        model_client: Any,
        tools: dict[str, Any] | None = None,
        *,
        days_dir: Path = DAYS_DIR,
        runs_dir: Path = RUNS_DIR,
        notes: bool = True,
        search_cache: Path | None = None,  # default: <runs_dir>/search_cache.jsonl (shared by arms)
    ):
        from app.tools import build_tools

        self.client = model_client
        self.replay_log = ReplayLog()
        cache = search_cache if search_cache is not None else runs_dir / "search_cache.jsonl"
        self.tools = replay_tools(
            tools if tools is not None else build_tools(ledger=None),
            self.replay_log,
            search_cache=cache or None,
        )
        self.days_dir = days_dir
        self.runs_dir = runs_dir
        self.write_notes = notes
        self.users: dict[str, UserState] = {}
        self.note_stores: dict[date, InMemoryNoteStore] = {}
        install_c8_capture()

    # -- newsroom --

    def _notes_path(self, ctx: RunContext, d: date, beat: str) -> Path:
        return self.runs_dir / ctx.digests_run_id / "notes" / f"{d.isoformat()}_{beat}.json"

    async def newsroom_run(self, beat: str, at: datetime, ctx: RunContext) -> Digest:
        obs = load_day_observations(self.days_dir, at.date(), beat)
        digest, _trace = await run_newsroom(
            beat, at, obs, self.client, {}, None, run_id=f"{ctx.digests_run_id}-{beat}"
        )
        if self.write_notes:
            run = await write_story_notes(
                digest, self.client, self.tools, mode="live", now=at, run_id=ctx.digests_run_id
            )
            notes = [o.note for o in run.outcomes if o.note is not None]
            store = self.note_stores.setdefault(at.date(), InMemoryNoteStore())
            await store.put_many(notes)
            p = self._notes_path(ctx, at.date(), beat)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps([n.model_dump(mode="json") for n in notes]))
        return digest

    def _note_store(self, ctx: RunContext, d: date, beats: list[str]) -> InMemoryNoteStore:
        """Notes for day `d` (written by this process, or loaded from a previous newsroom phase)."""
        if d not in self.note_stores:
            notes: list[StoryNote] = []
            for b in beats:
                p = self._notes_path(ctx, d, b)
                if p.exists():
                    notes += [StoryNote.model_validate(x) for x in json.loads(p.read_text())]
            self.note_stores[d] = InMemoryNoteStore(notes)
        return self.note_stores[d]

    # -- users --

    async def create_user(self, profile_id: str, onboarding_text: str, ctx: RunContext) -> str:
        user_id = f"{ctx.run_id}:{profile_id}"
        snap, _ = await extract_onboarding(
            onboarding_text, user_id=user_id, now=ctx.clock.now(), model_client=self.client, run_id=ctx.run_id
        )
        self.users[user_id] = UserState(user_id=user_id, profile_id=profile_id, memory=snap)
        return user_id

    async def cos_daily(
        self, user_id: str, local_date: date, digests: list[Digest], ctx: RunContext
    ) -> DailyBrief:
        u = self.users[user_id]
        now = ctx.clock.now()
        memory = ctx.memory_override or u.memory
        history = [h for h in u.history if (local_date - h.shown_on).days <= HISTORY_DAYS]
        uctx = UserContext(
            user_id=user_id,
            local_date=local_date,
            now=now,
            mode="live",  # live backends, simulated time (see module docstring)
            run_id=ctx.run_id,
            followed_beats=[d.beat for d in digests],
            arm=ctx.experiment.id,
        )
        sink: list[dict[str, Any]] = []
        token = _C8_SINK.set(sink)
        try:
            script, packs, trace = await run_cos_daily(
                uctx,
                digests,
                memory,
                history,
                [],
                ctx.experiment,
                self.client,
                self.tools,
                note_store=self._note_store(ctx, local_date, [d.beat for d in digests]),
            )
        finally:
            _C8_SINK.reset(token)
        u.last_trace = trace
        cos = trace_summary(trace)
        if sink:  # the last C8 call is the one that produced this brief
            cos["c8_pre"] = sink[-1]
        return DailyBrief(brief=script, packs=packs, candidates=_candidates(trace), cos=cos)

    async def open_session(self, user_id: str, daily: DailyBrief, ctx: RunContext):  # noqa: ANN201
        u = self.users[user_id]
        session_id = f"s-{ctx.run_id}-{u.profile_id}-{daily.brief.local_date}"
        store = MemorySessionStore(session_id)
        store.interests = list((ctx.memory_override or u.memory).interests)
        transport = InProcessTransport()
        clock = ctx.clock
        packs = daily.packs if ctx.experiment.flags.prefetch else []  # B4: no pre-fetched packs
        story_set = getattr(u.last_trace, "story_set", None)
        u.last_trace = None

        def tool_ctx(budget: TokenBudget) -> ToolContext:
            return ToolContext(
                mode="live",
                now=clock.now(),
                run_id=ctx.run_id,
                budget=budget,
                trace=TraceCtx(run_id=ctx.run_id),
            )

        calls_before = len(self.replay_log.calls)
        session = _TrackedSession(
            session_id=session_id,
            user_id=None,
            brief=daily.brief,
            packs=packs,
            model=self.client,
            tools=self.tools,
            store=store,
            send=transport.deliver,
            tool_ctx=tool_ctx,
            config=VoiceConfig.from_agent_config(loader.agent(), auto_resume_delay_s=0.0, idle_end_s=0),
            run_id=ctx.run_id,
            story_set=story_set,
            note_store=self._note_store(ctx, daily.brief.local_date, []),
            interests=store.interests,
        )
        session.eval_log = self.replay_log
        transport.session = session
        u.briefs[session_id] = daily
        u.sessions[session_id] = {
            "store": store,
            "session": session,
            "started_at": clock.now(),
            "calls_before": calls_before,
        }
        return session_id, _TurnTrackingTransport(transport, self.replay_log, u.sessions[session_id])

    async def session_turns(self, session_id: str, ctx: RunContext) -> list[dict[str, Any]]:
        u = next(x for x in self.users.values() if session_id in x.sessions)
        s = u.sessions[session_id]
        store: MemorySessionStore = s["store"]
        bookmarked = {q.get("context", {}).get("turn_id") for q in store.questions}
        out = []
        tools_by_turn: list[list[str]] = s.get("tools_by_turn", [])
        agent_turns = [t for t in store.turns if t.get("role") == "agent"]
        for i, t in enumerate(agent_turns):
            tools = list(tools_by_turn[i]) if i < len(tools_by_turn) else []
            if t["id"] in bookmarked and "bookmark_question" not in tools:
                tools.append("bookmark_question")
            timings = t.get("timings") or {}
            out.append(
                {
                    "turn_id": t["id"],
                    "tools": tools,
                    "ttft_ms": timings.get("first_sentence_ms"),
                    "model_latency_ms": timings.get("model_latency_ms"),
                    "citations": t.get("citations") or [],
                }
            )
        return out

    async def memory_update(self, user_id: str, session_id: str, ctx: RunContext) -> MemorySnapshot:
        u = self.users[user_id]
        s = u.sessions[session_id]
        store: MemorySessionStore = s["store"]
        daily = u.briefs[session_id]
        now = ctx.clock.now()
        signals = [_signal(x, session_id, now) for x in store.signals]
        script = daily.brief.model_dump(mode="json")
        packs = {p.story_ref: p.model_dump(mode="json") for p in daily.packs}
        shown = shown_from_script(script, daily.brief.local_date, signals, packs)
        rec = SessionRecord(
            session_id=session_id,
            started_at=s["started_at"],
            ctx=SessionContext(
                time_available_s=None,
                end_reason=store.session.get("end_reason"),
                brief_length_s=script.get("est_duration_s"),
            ),
            transcript=[
                TranscriptTurn(
                    turn_id=t["id"], role=t["role"], text=t.get("text") or "", story_ref=t.get("story_ref")
                )
                for t in store.turns
                if t.get("role") in ("user", "agent")
            ],
            signals=signals,
            shown=shown,
        )
        # Interest edits by voice were applied to the store during the session (as in the app).
        memory = (ctx.memory_override or u.memory).model_copy(update={"interests": list(store.interests)})
        new, report, _proposal, _trace = await update_memory_after_session(
            memory,
            rec,
            model_client=self.client,
            flags=ctx.experiment,
            prior_sessions=u.outcomes[-PRIOR_SESSIONS:],
            now=now,
            run_id=ctx.run_id,
        )
        if report is not None and getattr(report, "outcome", None) is not None:
            u.outcomes.append(report.outcome)
        u.history += shown
        if ctx.memory_override is None:
            u.memory = new
        return new

    async def followup_research(self, user_id: str, ctx: RunContext) -> list[dict[str, Any]]:
        return []  # T5 cut (docs/eval-plan.md); bookmarks are in the session store


class _TurnTrackingTransport:
    """Attributes tool calls (from the replay log) to agent turns: everything called between sending
    an utterance and the next utterance belongs to that utterance's answer."""

    def __init__(self, inner: InProcessTransport, log: ReplayLog, state: dict[str, Any]):
        self.inner = inner
        self.log = log
        self.state = state
        state["tools_by_turn"] = []
        self._mark: int | None = None

    def _close(self) -> None:
        if self._mark is not None:
            self.state["tools_by_turn"].append(list(self.log.calls[self._mark :]))
            self._mark = None

    async def send(self, msg: ClientMessage) -> None:
        if getattr(msg, "type", None) == "utterance" and self._resumes(msg.text):
            # "Go on." on a paused brief resumes it without a model call (VO-11): no agent turn, so no
            # tool slot either (tools_by_turn stays aligned with the store's agent turns).
            self._close()
        elif getattr(msg, "type", None) == "utterance":
            self._close()
            self._mark = len(self.log.calls)
            # In text mode the server sends the whole brief (from the play point) as agent transcript
            # messages at once; the simulator reads the queue in order, so anything still queued from
            # before this utterance would be taken as its answer. Drop it.
            self.inner.drain()
        elif getattr(msg, "type", None) == "control" and getattr(msg, "action", None) == "end":
            self._close()
        await self.inner.send(msg)

    def _resumes(self, text: str) -> bool:
        """Whether the session will take this utterance as a resume command (same test as
        `VoiceSession._on_utterance`)."""
        s = self.inner.session
        return bool(s is not None and is_resume_command(text) and s.interrupted_at and not s.brief_completed)

    async def recv(self, timeout_s: float | None = None) -> ServerMessage | None:
        return await self.inner.recv(timeout_s)


def trace_summary(trace: Any) -> dict[str, Any]:
    """The parts of the cos_daily trace the graders need and the brief doesn't keep (T2: the
    story-level claim check; T1: slot targets). Empty for the naive arm (no C5-C8).

    - `c8`: `settle_stories`' record (app/agents/cos/story_check.py): `checked`, per-story `stories`
      {status: kept | kept_unchecked | repaired | lengthened | dropped, flagged, teaser_ok}, `repaired`,
      `lengthened`, `dropped_stories`, `unchecked`, `replaced` (dropped ref -> reserve), `dropped_text`;
    - `c8_spoken`: notes from assembling the spoken script; `c6_swaps`: thin stories swapped for reserves;
    - `c5`: slot targets and the selected stories with their slots."""
    out: dict[str, Any] = {}
    for e in getattr(trace, "events", []):
        d = e.detail or {}
        if e.step == "C8" and "checked" in d:
            out["c8"] = d
        elif e.step == "C8" and "spoken" in d:
            out["c8_spoken"] = d["spoken"]
        elif e.step == "C6" and "swapped_for_reserves" in d:
            out["c6_swaps"] = d["swapped_for_reserves"]
        elif e.step == "C5" and e.kind == "code" and "slot_targets" in d:
            out["c5"] = {
                "k": d.get("k"),
                "slot_targets": d.get("slot_targets"),
                "selected": [
                    {"story_ref": x.get("story_ref"), "slot": x.get("slot"), "rank": x.get("rank")}
                    for x in d.get("selected", [])
                ],
            }
    return json.loads(json.dumps(out, default=str))


def _candidates(trace: Any) -> list[Candidate]:
    """Brief and stored-set stories with their C4 scores (subtopics, entities) from the C5 trace event."""
    scores: dict[str, Any] = {}
    for e in getattr(trace, "events", []):
        if e.step == "C5" and e.kind == "code" and "scores" in (e.detail or {}):
            scores = e.detail["scores"]
    ss = getattr(trace, "story_set", None)
    out = []
    for st in ss.stories if ss else []:
        sc = scores.get(st.story_ref)
        out.append(
            Candidate(
                story_ref=st.story_ref,
                origin="personal" if st.story_ref.startswith("u:") else "digest",
                headline=st.headline,
                summary=st.summary,
                urls=list(st.urls),
                scores=sc,
            )
        )
    return out


# ---- factories for the CLI ------------------------------------------------------------------------


def _client(ledger_name: str) -> Any:
    from app.llm.factory import get_client

    # EVAL_LEDGER_DIR: a separate ledger for one invocation (scripts/eval_check.sh); default eval/runs/.
    ledger = Path(os.environ.get("EVAL_LEDGER_DIR") or RUNS_DIR) / ledger_name
    ledger.parent.mkdir(parents=True, exist_ok=True)
    c = get_client(ledger_path=str(ledger))
    if c is None:
        raise SystemExit("OPENROUTER_API_KEY not set")
    return c


def factory() -> RealAgent:
    # EVAL_RUNS_DIR: set it to the runner's --runs-dir when that isn't eval/runs/, so story notes and the
    # search cache live next to that run's digests.
    runs_dir = Path(os.environ.get("EVAL_RUNS_DIR") or RUNS_DIR)
    return RealAgent(_client("agent_ledger.jsonl"), runs_dir=runs_dir)


def sim_client() -> Any:
    return _client("sim_ledger.jsonl")
