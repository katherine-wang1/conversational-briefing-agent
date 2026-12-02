"""Chief-of-staff daily run (TDD §8): `run_cos_daily` → (BriefScript, source packs, trace).

The per-user stored set (brief stories + the next best by the C5 ranking, `stored_set_size`) comes
back as `trace.story_set` (a `UserStorySet`), so the return shape stays the same for every caller.

Steps C1–C8 (C9 audio render and C10 persistence belong to the job handler). Experiment arms:
- `personalization=false` (B1): no C1–C4; digest stories by importance only (`select_importance_only`).
- `slots.outside_usual=0` (B3): via `selection_overrides` in the experiment config.
- `prefetch=false` (B4): light packs only; the caller must not hand packs to the voice agent.
- `pipeline=naive` (B5): `naive.run_naive`.
- `newsroom_separation=false` (A1): the scorer judges importance itself (digest importance hidden).
- `hn_signal=false` (A2): no HN reaction in packs.
- `claim_check=false`: skip C8.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.agents.cos.brief_notes import add_notes_to_packs, listener_history, swap_thin_stories
from app.agents.cos.claim_check import ToCheck, judge_claims
from app.agents.cos.config import CosConfig, cos_config
from app.agents.cos.llm import CallCtx, StructuredOutputFailure
from app.agents.cos.naive import run_naive
from app.agents.cos.packs import build_pack
from app.agents.cos.plan import plan_searches
from app.agents.cos.pool import PoolItem, build_pool
from app.agents.cos.score import score_pool
from app.agents.cos.search_loop import run_search_loop
from app.agents.cos.selection import (
    ScoredItem,
    k_from_length,
    rank_beyond,
    select,
    select_importance_only,
    subjects,
)
from app.agents.cos.spoken import finish_script
from app.agents.cos.stored_set import build_story_set, listening_order
from app.agents.cos.story_check import Settled, StoryContext, rebuild, settle_stories, split_units
from app.agents.cos.text import short_hash, tokens
from app.agents.cos.trace import RunTrace
from app.agents.cos.write import (
    BriefDraft,
    assemble,
    est_duration_s,
    followup_sentences,
    listener_interests,
    story_block,
    teasers,
    word_budget,
    write_brief,
)
from app.common.concurrency import gather_bounded
from app.config import loader
from app.config.loader import ExperimentCfg, ExperimentFlags
from app.contracts.agent_io import OpenQuestion, ShownStory, UserContext
from app.contracts.brief import (
    BriefScript,
    BriefSentence,
    BriefStory,
    CandidateScores,
    Passage,
    SelectedStory,
    SourcePack,
)
from app.contracts.common import BudgetExceeded, TokenBudget
from app.contracts.digest import Digest
from app.contracts.llm import ModelClient
from app.contracts.memory import MemorySnapshot
from app.contracts.tools import Tool

if TYPE_CHECKING:
    from app.agents.newsroom.note_store import NoteStore


def subtopic_beats() -> dict[str, str | None]:
    return {s.id: (None if s.beat == "none" else s.beat) for s in loader.taxonomy().subtopics}


def to_scored(item: PoolItem, s: CandidateScores, beats: dict[str, str | None]) -> ScoredItem:
    beat = item.beat
    if beat is None:
        beat = next((beats[t] for t in s.subtopics if beats.get(t)), None)
    feats = (
        tokens(item.candidate.headline) | {e.lower() for e in s.entities} | {f"st:{t}" for t in s.subtopics}
    )
    return ScoredItem(
        story_ref=item.ref,
        importance=s.importance,
        relevance=s.relevance,
        novelty=s.novelty,
        adjacency=s.adjacency,
        beat=beat,
        origin=item.origin,
        features=frozenset(feats),
        update_of=item.update_of,
        dive_likelihood=s.dive_likelihood,
        entities=frozenset(e.lower().strip() for e in s.entities if e.strip()),
    )


def importance_only_scores(item: PoolItem, cfg: CosConfig) -> CandidateScores:
    mid = (cfg.packs.deep_threshold + cfg.packs.light_threshold) / 2  # standard depth for every story
    return CandidateScores(
        story_ref=item.ref,
        relevance=0.0,
        adjacency="core",
        novelty=1.0,
        importance=item.digest_importance or 0,
        importance_evidence=item.importance_evidence,
        dive_likelihood=mid,
        subtopics=item.subtopics,
        entities=item.entities,
    )


def brief_id(user_ctx: UserContext) -> str:
    return "b_" + short_hash(f"{user_ctx.user_id}|{user_ctx.local_date}|{user_ctx.run_id}|{user_ctx.arm}", 16)


def _renumber(sents: list[BriefSentence]) -> list[BriefSentence]:
    return [s.model_copy(update={"sid": f"s{n:03d}"}) for n, s in enumerate(sents)]


async def run_cos_daily(
    user_ctx: UserContext,
    digests: list[Digest],
    memory: MemorySnapshot,
    history: list[ShownStory],
    open_questions: list[OpenQuestion],
    flags: ExperimentCfg | ExperimentFlags | str | None,
    model_client: ModelClient,
    tools: dict[str, Tool],
    *,
    agent_cfg: dict | None = None,
    note_store: NoteStore | None = None,
) -> tuple[BriefScript, list[SourcePack], RunTrace]:
    cfg = cos_config(flags, agent_cfg)
    arm = user_ctx.arm if cfg.arm == "custom" else cfg.arm
    user_ctx = user_ctx.model_copy(update={"arm": arm})
    trace = RunTrace(run_id=user_ctx.run_id, user_id=user_ctx.user_id, job="cos_daily", arm=arm)
    budget = TokenBudget(input_tokens=cfg.budget.input_tokens, searches=cfg.budget.searches)
    cc = CallCtx(
        client=model_client,
        budget=budget,
        trace=trace,
        run_id=user_ctx.run_id,
        user_id=user_ctx.user_id,
        job_id=user_ctx.job_id,
        cache_namespace=user_ctx.run_id,
    )
    prefs = {p.key: p.value for p in memory.delivery}
    length_s = prefs.get("length_s")
    length_s = float(length_s) if isinstance(length_s, int | float) or str(length_s).isdigit() else None
    k = k_from_length(length_s, cfg.selection)

    if cfg.flags.pipeline == "naive":
        script, packs = await run_naive(
            cc, user_ctx, memory, tools, max_searches=cfg.budget.searches, k_target=k
        )
        script = script.model_copy(update={"brief_id": brief_id(user_ctx)})
        # The naive arm has no pool or ranking: its stored set is just the brief.
        trace.story_set = build_story_set(
            user_id=user_ctx.user_id,
            brief_id=script.brief_id,
            local_date=user_ctx.local_date.isoformat(),
            created_at=user_ctx.now,
            brief_stories=listening_order(script),
            selected=[],
            extra=[],
            pool={},
            scores={},
            size=cfg.stored_set_size,
        )
        _trace_story_set(trace, [])
        _finish_trace(trace, [budget], cfg.budget.input_tokens)
        return script, packs, trace

    # Two phases share the run's input-token budget: research (C1–C6) may use at most
    # (1 − write_reserve) of it, so writing and claim checking (C7–C8) always have tokens left.
    research = TokenBudget(
        input_tokens=int(cfg.budget.input_tokens * (1 - cfg.write_reserve)), searches=cfg.budget.searches
    )
    cc.budget = research

    beats = subtopic_beats()
    followed = list(user_ctx.followed_beats)
    if not cfg.flags.personalization:
        pool, notes = build_pool(
            digests,
            [],
            [h.model_copy(update={"saved_for_later": False}) for h in history],
            followed_beats=followed,
            update_requires_new_facts=cfg.selection.update_requires_new_facts,
            top_followed=cfg.digest_top_followed,
            top_other=cfg.digest_top_other,
            pool_max=cfg.pool_max,
        )
        scores = {it.ref: importance_only_scores(it, cfg) for it in pool}
        scored = [to_scored(it, scores[it.ref], beats) for it in pool]
        result = select_importance_only(scored, cfg.selection, k=k)
    else:
        plan = await plan_searches(cc, memory, open_questions, history, followed)
        trace.add("C1", "code", queries=[q.model_dump() for q in plan.queries])
        finds, sstate = await run_search_loop(
            cc,
            plan,
            tools,
            mode=user_ctx.mode,
            now=user_ctx.now,
            max_searches=cfg.budget.searches,
            lookback_days=cfg.search_lookback_days,
            max_rounds=cfg.max_refine_rounds,
            concurrency=cfg.concurrency.cos_search_queries,
        )
        trace.add("C2", "code", searches_used=sstate.used, finds=len(finds))
        pool, notes = build_pool(
            digests,
            finds,
            history,
            followed_beats=followed,
            update_requires_new_facts=cfg.selection.update_requires_new_facts,
            top_followed=cfg.digest_top_followed,
            top_other=cfg.digest_top_other,
            pool_max=cfg.pool_max,
        )
        scores = await score_pool(
            cc,
            pool,
            memory,
            history,
            batch_size=cfg.score_batch_size,
            newsroom_separation=cfg.flags.newsroom_separation,
        )
        scored = [to_scored(it, scores[it.ref], beats) for it in pool]
        result = select(scored, cfg.selection, k=k, followed_beats=followed)
    trace.add(
        "C3",
        "code",
        pool_size=len(pool),
        notes=notes[:50],
        origins={o: sum(1 for p in pool if p.origin == o) for o in sorted({p.origin for p in pool})},
    )
    trace.add(
        "C5",
        "code",
        k=k,
        slot_targets=result.slot_targets,
        notes=result.notes,
        selected=[s.model_dump() for s in result.selected],
        scores={ref: s.model_dump() for ref, s in scores.items()},
    )

    # The stored set's ranking beyond the brief (same C5 ranking; see stored_set.py).
    extra = rank_beyond(
        scored,
        result.refs,
        # Ranked well past the set size, so the shared/per-user balance (stored_set.min_shared_share)
        # can reach further down either list.
        3 * max(0, cfg.stored_set_size - len(result.selected)),
        importance_only=not cfg.flags.personalization,
        lam=cfg.selection.mmr_lambda,
    )
    # Optional light packs for the top non-brief per-user finds (no shared note exists for them).
    extra_pack_refs = [c.story_ref for c, _ in extra if c.story_ref.startswith("u:")][
        : max(0, cfg.stored_set_extra_packs)
    ]

    by_ref = {it.ref: it for it in pool}
    # Reserves: the next best stories beyond the brief also get packs, so a brief story whose sources
    # turn out thin can be swapped for one with material and the brief keeps its K stories (Kate,
    # 2026-11-28: the story count is a requirement).
    reserves = [
        SelectedStory(
            story_ref=c.story_ref,
            slot="for_you",
            rank=len(result.selected) + i + 1,
            why_tag="for you",
            mmr_score=float(sc),
        )
        for i, (c, sc) in enumerate(
            [(c, sc) for c, sc in extra if not c.story_ref.startswith("followup:")][: cfg.selection.reserves]
        )
    ]
    # Packs are built concurrently, each with its own trace, merged back in selection order.
    # Brief stories get packs at their scored depth; stored-set extras get light packs (scores=None).
    pack_jobs = [(s.story_ref, scores.get(s.story_ref)) for s in [*result.selected, *reserves]]
    pack_jobs += [(ref, None) for ref in extra_pack_refs if ref not in {r.story_ref for r in reserves}]
    subs = [cc.child() for _ in pack_jobs]
    packs: list[SourcePack] = await gather_bounded(
        [
            lambda ref=ref, sc=sc, sub=sub: build_pack(
                sub,
                by_ref[ref],
                sc,
                tools,
                mode=user_ctx.mode,
                now=user_ctx.now,
                cfg=cfg,
                history=history,
            )
            for (ref, sc), sub in zip(pack_jobs, subs, strict=True)
        ],
        cfg.concurrency.cos_packs,
    )  # type: ignore[assignment]
    for sub in subs:
        cc.trace.merge(sub.trace)
    pack_by_ref = {p.story_ref: p for p in packs}
    # Shared story notes as extra citable passages (facts and background) for the brief's stories.
    brief_refs = {s.story_ref for s in [*result.selected, *reserves]}
    n_noted = await add_notes_to_packs(note_store, [p for p in packs if p.story_ref in brief_refs])
    result.selected, swaps = swap_thin_stories(
        result.selected,
        reserves,
        pack_by_ref,
        cfg.selection.min_passages,
        subjects={c.story_ref: subjects(c) for c in scored},
        max_per_entity=cfg.selection.max_per_entity,
    )
    if swaps:
        trace.add("C6", "code", swapped_for_reserves=swaps)
    heard = listener_history(
        [s.story_ref for s in [*result.selected, *reserves]],
        {ref: it.update_of for ref, it in by_ref.items()},
        {ref: it.origin for ref, it in by_ref.items()},
        history,
    )

    answered = [
        q for q in open_questions if q.status == "answered" and q.answer and q.attached_to_brief is None
    ]
    for q in answered:
        fp = SourcePack(
            story_ref=f"followup:{q.id}",
            headline=q.question,
            facts=[],
            passages=list(q.answer.passages),
            depth="light",
        )
        packs.append(fp)
        pack_by_ref[fp.story_ref] = fp
    headlines = {it.ref: it.candidate.headline for it in pool}
    entities = {ref: list(s.entities) for ref, s in scores.items()}

    writing = TokenBudget(input_tokens=cfg.budget.input_tokens - research.used_input_tokens)
    cc.budget = writing
    draft = await write_brief(
        cc,
        result.selected,
        headlines,
        pack_by_ref,
        memory.delivery,
        answered,
        int(length_s) if length_s else None,
        listener=listener_interests(scores, memory.interests),
        heard=heard,
        style=cfg.writer_style,
    )
    sentences, stories, wnotes = assemble(
        draft, result.selected, headlines, pack_by_ref, followup_sentences(answered), entities
    )
    rundown = teasers(draft, result.selected, pack_by_ref)
    trace.add(
        "C7",
        "code",
        notes=wnotes,
        n_sentences=len(sentences),
        teasers=sorted(rundown),
        notes_added=n_noted,
        listener_history=heard,
    )

    # C8 per story (ARCH-1): check each story whole, repair it once (or lengthen it), drop it whole if it
    # still fails and put a reserve in its place. A single sentence is never removed.
    passages = {p.passage_id: p for pk in packs for p in pk.passages}
    note_ids = {
        pk.story_ref: [p.passage_id for p in pk.passages if p.kind in ("note_fact", "note_context")]
        for pk in packs
    }
    chosen_refs = {s.story_ref for s in result.selected}
    by_sel = {s.story_ref: s for s in [*result.selected, *reserves]}
    listener = listener_interests(scores, memory.interests)
    _, per_story = word_budget(int(length_s) if length_s else None, len(result.selected))
    ctx = StoryContext(
        block=lambda ref: story_block(ref, by_sel[ref].why_tag, headlines, pack_by_ref, listener, heard),
        words_per_story=per_story,
        packs=pack_by_ref,
        passages=passages,
        note_ids=note_ids,
        check=cfg.flags.claim_check,
        length_check=bool(draft.stories),
        style=cfg.writer_style,
    )
    subj = {c.story_ref: subjects(c) for c in scored}
    cap = cfg.selection.max_per_entity

    def reserve_ok(ref: str, chosen: list[str]) -> bool:
        return cap <= 0 or all(
            sum(1 for c in chosen if e in subj.get(c, frozenset())) < cap for e in subj.get(ref, frozenset())
        )

    order = [s.story_ref for s in result.selected]
    settled = await settle_stories(
        cc,
        order,
        split_units(sentences, order, rundown),
        [r.story_ref for r in reserves if r.story_ref not in chosen_refs and r.story_ref in pack_by_ref],
        ctx,
        concurrency=cfg.concurrency.cos_packs,
        reserve_ok=reserve_ok,
    )
    sentences = rebuild(sentences, settled.slots)
    rundown = settled.teasers
    if settled.replaced:
        result.selected = [
            by_sel[settled.replaced[s.story_ref]].model_copy(update={"rank": s.rank})
            if s.story_ref in settled.replaced
            else s
            for s in result.selected
        ]
        old = {st.story_ref: st for st in stories}
        stories = []
        for s in result.selected:
            if s.story_ref in old:
                stories.append(old[s.story_ref])
            elif s.story_ref in settled.order:
                stories.append(
                    BriefStory(
                        story_ref=s.story_ref,
                        slot=s.slot,
                        headline=headlines.get(s.story_ref, ""),
                        why_tag=s.why_tag,
                        aliases=entities.get(s.story_ref, [])[:10],
                    )
                )

    fin = finish_script(
        sentences, stories, rundown, await writer_rundown(cc, draft, order, settled, passages)
    )
    sentences, stories = fin.sentences, fin.stories
    trace.add("C8", "code", spoken=fin.notes)

    sentences = _renumber(sentences)
    script = BriefScript(
        brief_id=brief_id(user_ctx),
        user_id=user_ctx.user_id,
        local_date=user_ctx.local_date,
        arm=arm,
        stories=stories,
        sentences=sentences,
        est_duration_s=est_duration_s(sentences),
    )
    trace.story_set = build_story_set(
        user_id=user_ctx.user_id,
        brief_id=script.brief_id,
        local_date=user_ctx.local_date.isoformat(),
        created_at=user_ctx.now,
        brief_stories=listening_order(script),
        selected=result.selected,
        extra=extra,
        pool=by_ref,
        scores=scores,
        size=cfg.stored_set_size,
        beats={c.story_ref: c.beat for c in scored},
        extra_why="big news" if not cfg.flags.personalization else "for you",
        min_shared_share=cfg.stored_set_min_shared,
    )
    _trace_story_set(trace, extra_pack_refs)
    _finish_trace(trace, [research, writing], cfg.budget.input_tokens)
    # Reserves that weren't swapped in keep no pack (they were only standing by).
    unused = {r.story_ref for r in reserves} - {s.story_ref for s in result.selected} - set(extra_pack_refs)
    return script, [p for p in packs if p.story_ref not in unused], trace


async def writer_rundown(
    cc: CallCtx, draft: BriefDraft, order: list[str], settled: Settled, passages: dict[str, Passage]
) -> BriefSentence | None:
    """The narrative writer's own opening line, if it still describes the brief: every story survived C8 in
    its place with a checked teaser, and the line passes the claim check against those teasers' passages.
    Otherwise None (code builds the rundown from the teasers)."""
    line = draft.rundown_line.strip()
    if not line or settled.replaced or settled.order != order or set(settled.teasers) != set(order):
        return None
    cites = list(dict.fromkeys(c for ref in order for c in settled.teasers[ref].cites))
    # The story count and order are facts of the brief, not of the news: give the checker the brief's own
    # outline as a passage (live 2026-12-02: five of five lines judged "partial" for "six stories").
    n = len(order)
    outline = Passage(
        passage_id="brief:outline",
        doc_id="brief",
        url="",
        source="this brief",
        text=f"This brief has {n} {'story' if n == 1 else 'stories'}, in this order: "
        + "; ".join(settled.teasers[ref].text for ref in order)
        + ".",
        char_start=0,
        char_end=0,
    )
    try:
        got = await judge_claims(
            cc,
            [ToCheck("r:rundown", line, ["brief:outline", *cites])],
            {**passages, outline.passage_id: outline},
            "C8",
        )
    except (BudgetExceeded, StructuredOutputFailure):
        got = {}
    # One item checked: take its verdict whatever id the model copied (live: it answered under
    # "r:rundown-0" and "brief:outline").
    verdicts = list(got.values())
    ok = len(verdicts) == 1 and verdicts[0].verdict == "supported"
    cc.trace.add("C8", "code", writer_rundown=line, used=ok)
    return BriefSentence(sid="rundown", text=line, kind="intro", cites=cites) if ok else None


def _trace_story_set(trace: RunTrace, extra_pack_refs: list[str]) -> None:
    ss = trace.story_set
    if ss is None:
        return
    trace.add(
        "stored_set",
        "code",
        size=len(ss.stories),
        in_brief=[s.story_ref for s in ss.stories if s.in_brief],
        rest=[s.story_ref for s in ss.stories if not s.in_brief],
        per_user=[s.story_ref for s in ss.stories if s.note_status == "per_user"],
        extra_packs=extra_pack_refs,
    )


def _finish_trace(trace: RunTrace, budgets: list[TokenBudget], total_input: int) -> None:
    trace.add(
        "end",
        "code",
        used_input_tokens=sum(b.used_input_tokens for b in budgets),
        used_output_tokens=sum(b.used_output_tokens for b in budgets),
        used_searches=sum(b.used_searches for b in budgets),
        budget_input_tokens=total_input,
    )
