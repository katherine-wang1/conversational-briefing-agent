"""C8 for the brief, per story (ARCH-1, `docs/design/dropped-sentences.md`).

A story is checked, repaired and, if it can't be fixed, dropped **as a whole**; a lone sentence is never
removed (removing one left the next sentence's "she" or "the deal" dangling).

Per brief story, concurrently:

1. **Check** (`cos.check_story`, the claim-check model): the story's whole paragraph and its rundown teaser
   in one call, with the passages the story cites and its note passages. One verdict per sentence, with a
   short reason; earlier sentences resolve references. Skipped when every sentence (and the teaser)
   restates a cited passage (`restates_passage`).
2. **Repair** (`cos.write_story`, the writer model), only when a sentence isn't supported or the story is
   well under its word budget: one rewrite of the paragraph with the flagged claims and reasons (or the
   length shortfall). One rewrite mechanism for both: the old whole-brief "too short" pass is gone.
3. **Re-check** the rewrite once. Supported → it replaces the story. Otherwise a story that had unsupported
   claims is **dropped whole**, and a story that was only short keeps its checked original.
4. A dropped story is replaced by the next reserve (packs are already built): written with the same
   `cos.write_story` call and checked the same way. If no reserve passes, the brief has one story fewer
   and the trace says why.

When the token budget runs out, stories already written are kept unchecked (they passed the code-level
citation rules), as before, and the trace records it. Every removal is in the trace with its reason.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel

from app.agents.cos.claim_check import restates_passage
from app.agents.cos.llm import CallCtx, StructuredOutputFailure, call_structured
from app.agents.cos.prompts import load_prompt
from app.agents.cos.text import word_count
from app.agents.cos.untrusted import sanitize, wrap
from app.agents.cos.write import EXPAND_BELOW, WRITER_PROMPTS, Teaser
from app.common.concurrency import gather_bounded
from app.contracts.brief import BriefSentence, ClaimCheck, Passage, SourcePack
from app.contracts.common import BudgetExceeded
from app.speech.sentence_splitter import split_sentences, strip_citations

MAX_RESERVE_TRIES = 2  # reserves written and checked per dropped story
MAX_REPAIRS = 2  # rewrites per story before it is dropped (live 2026-12-01: a fix can add a new loose claim)


class StoryVerdict(BaseModel):
    """The reason comes before the verdict so the model decides after reasoning (live 2026-12-01: verdicts
    of "partial" whose own reason ended "marking as supported on reread")."""

    sid: str
    reason: str | None = ""
    verdict: Literal["supported", "partial", "unsupported"]


class StoryChecks(BaseModel):
    checks: list[StoryVerdict]


class StoryRewrite(BaseModel):
    """`cos.write_story` output: one story's spoken paragraph with [p:ID] markers, its handoff and teaser."""

    bridge: str = ""
    text: str
    teaser: str = ""
    teaser_cites: list[str] = []


@dataclass
class StoryUnit:
    """One story of the brief: its handoff(s), its story sentences and its rundown teaser."""

    ref: str
    before: list[BriefSentence]  # transitions before the first story sentence (the handoff)
    body: list[BriefSentence]  # story sentences, in order
    after: list[BriefSentence] = field(default_factory=list)  # transitions after them (v2 hooks)
    teaser: Teaser | None = None

    @property
    def sentences(self) -> list[BriefSentence]:
        return [*self.before, *self.body, *self.after]

    def words(self) -> int:
        return sum(word_count(s.text) for s in [*self.before, *self.body])

    def marked_text(self) -> str:
        """The paragraph as the writer wrote it, [p:ID] markers included."""
        return " ".join(f"{s.text} " + " ".join(f"[p:{c}]" for c in s.cites) for s in self.body).strip()


@dataclass
class StoryOutcome:
    ref: str
    unit: StoryUnit | None  # None: dropped
    status: str  # kept | kept_unchecked | repaired | lengthened | dropped
    flagged: list[dict] = field(default_factory=list)
    teaser_ok: bool = True
    notes: list[str] = field(default_factory=list)


@dataclass
class StoryContext:
    """What the writer needs to (re)write one story: its payload block and word budget."""

    block: Callable[[str], str]  # story_ref -> the story's block of the writer payload
    words_per_story: int
    packs: dict[str, SourcePack]
    passages: dict[str, Passage]
    note_ids: dict[str, list[str]]
    check: bool = True  # claim_check flag
    length_check: bool = True  # only for paragraph (v4) drafts
    style: str = "facts"  # writer.style: which cos.write_story prompt, and whether to show [p:] markers


# ---- grouping ---------------------------------------------------------------------------------------


def split_units(
    sentences: list[BriefSentence], refs: list[str], teasers: dict[str, Teaser]
) -> dict[str, StoryUnit]:
    units: dict[str, StoryUnit] = {}
    for ref in refs:
        mine = [s for s in sentences if s.story_ref == ref]
        body = [s for s in mine if s.kind == "story"]
        if not body:
            continue
        first, last = mine.index(body[0]), mine.index(body[-1])
        units[ref] = StoryUnit(
            ref=ref,
            before=[s for s in mine[:first] if s.kind == "transition"],
            body=body,
            after=[s for s in mine[last + 1 :] if s.kind == "transition"]
            + [s for s in mine[first:last] if s.kind == "transition"],
            teaser=teasers.get(ref),
        )
    return units


def rebuild(sentences: list[BriefSentence], slots: dict[str, StoryUnit | None]) -> list[BriefSentence]:
    """The brief with each story's sentences replaced by what now fills its slot (its checked or repaired
    self, the reserve that replaced it, or nothing). Sentences of no story stay where they were."""
    out: list[BriefSentence] = []
    placed: set[str] = set()
    for s in sentences:
        ref = s.story_ref
        if ref is None or ref not in slots:
            out.append(s)
            continue
        if ref in placed:
            continue
        placed.add(ref)
        u = slots[ref]
        if u is not None:
            out.extend(u.sentences)
    return out


# ---- model calls ------------------------------------------------------------------------------------


def _check_passages(unit: StoryUnit, ctx: StoryContext) -> list[str]:
    ids: list[str] = []
    for s in unit.body:
        ids += s.cites
    if unit.teaser:
        ids += unit.teaser.cites
    ids += ctx.note_ids.get(unit.ref, [])
    return [i for i in dict.fromkeys(ids) if i in ctx.passages]


def _check_payload(unit: StoryUnit, ctx: StoryContext) -> str:
    parts = [
        f"## story {unit.ref}",
        "### whole paragraph (for context)",
        sanitize(" ".join(s.text for s in unit.body)),
        "",
    ]
    for s in unit.body:
        parts.append(f"### sentence {s.sid} (cites: {', '.join(s.cites) or 'none'})\n{sanitize(s.text)}")
    if unit.teaser:
        parts.append(
            f"### sentence r:{unit.ref} (rundown teaser; cites: {', '.join(unit.teaser.cites)})\n"
            f"{sanitize(unit.teaser.text)}"
        )
    parts.append("\n## passages")
    for pid in _check_passages(unit, ctx):
        p = ctx.passages[pid]
        parts.append(wrap(p.text, id=pid, source=p.source, kind=p.kind))
    return "\n".join(parts)


def _restated(unit: StoryUnit, ctx: StoryContext) -> bool:
    items = [(s.text, s.cites) for s in unit.body]
    if unit.teaser:
        items.append((unit.teaser.text, unit.teaser.cites))
    for text, cites in items:
        cited = [ctx.passages[c] for c in [*cites, *ctx.note_ids.get(unit.ref, [])] if c in ctx.passages]
        if not restates_passage(text, cited):
            return False
    return True


async def check_story(cc: CallCtx, unit: StoryUnit, ctx: StoryContext) -> dict[str, ClaimCheck] | None:
    """Verdicts by sid (teaser under "r:<ref>"); None when the check couldn't run (budget, bad output)."""
    if _restated(unit, ctx):
        cc.trace.add("C8", "code", story=unit.ref, restated=True)
        return {s.sid: ClaimCheck(sid=s.sid, verdict="supported") for s in unit.body} | (
            {f"r:{unit.ref}": ClaimCheck(sid=f"r:{unit.ref}", verdict="supported")} if unit.teaser else {}
        )
    try:
        res = await call_structured(
            cc,
            load_prompt("cos.check_story"),
            _check_payload(unit, ctx),
            StoryChecks,
            step="C8",
            max_output_tokens=2048,
        )
    except (BudgetExceeded, StructuredOutputFailure) as e:
        cc.trace.degraded("C8", f"{type(e).__name__}: story {unit.ref} kept unchecked")
        return None
    got = {
        c.sid: ClaimCheck(sid=c.sid, verdict=c.verdict, reason=c.reason if c.verdict != "supported" else None)
        for c in res.checks
    }
    # A sentence the checker left out counts as unsupported.
    out = {
        s.sid: got.get(s.sid) or ClaimCheck(sid=s.sid, verdict="unsupported", reason="no verdict")
        for s in unit.body
    }
    if unit.teaser:
        t = f"r:{unit.ref}"
        out[t] = got.get(t) or ClaimCheck(sid=t, verdict="unsupported", reason="no verdict")
    return out


def _write_payload(
    unit: StoryUnit | None, ref: str, ctx: StoryContext, issues: list[str], *, bridge: bool
) -> str:
    lines = [
        ctx.block(ref),
        "",
        f"Word budget for this story's text: about {ctx.words_per_story} words.",
        "Bridge: " + ("write one short plain handoff into this story." if bridge else "leave it empty."),
    ]
    if unit is not None:
        current = unit.marked_text() if ctx.style == "facts" else " ".join(s.text for s in unit.body)
        lines += ["", "## Current paragraph", current, "", "## Fix these problems"]
        lines += [f"- {i}" for i in issues]
    else:
        lines += ["", "## Write this story (it replaces a story that was dropped)"]
    return "\n".join(lines)


async def write_story(
    cc: CallCtx, ref: str, ctx: StoryContext, unit: StoryUnit | None, issues: list[str], *, bridge: bool
) -> StoryRewrite | None:
    try:
        return await call_structured(
            cc,
            load_prompt(WRITER_PROMPTS[ctx.style][1]),
            _write_payload(unit, ref, ctx, issues, bridge=bridge),
            StoryRewrite,
            step="C8",
            max_output_tokens=3000,
        )
    except (BudgetExceeded, StructuredOutputFailure) as e:
        cc.trace.degraded("C8", f"{type(e).__name__}: story {ref} not rewritten")
        return None


def to_unit(
    rw: StoryRewrite, ref: str, ctx: StoryContext, keep: StoryUnit | None, tag: str
) -> StoryUnit | None:
    """Turn a rewrite into sentences. Markers become cites (only this story's passages); a sentence without
    a marker is cited to all of the story's passages, so the check judges it against the whole story."""
    own = [p.passage_id for p in ctx.packs[ref].passages] if ref in ctx.packs else []
    owned = set(own)
    body: list[BriefSentence] = []
    for raw in split_sentences(rw.text):
        text, ids = strip_citations(raw)
        text = text.strip()
        if not text:
            continue
        cites = [i.strip() for i in ids if i.strip() in owned] or own
        body.append(
            BriefSentence(sid=f"{ref}~{tag}{len(body)}", text=text, story_ref=ref, cites=cites, kind="story")
        )
    if not body:
        return None
    if keep is not None:
        before, after = keep.before, keep.after
    else:
        b = rw.bridge.strip()
        before = [BriefSentence(sid=f"{ref}~{tag}b", text=b, story_ref=ref, kind="transition")] if b else []
        after = []
    teaser = None
    t = rw.teaser.strip().rstrip(".!?;,: ").strip()
    tc = [c for c in dict.fromkeys(rw.teaser_cites) if c in owned]
    if t and tc:
        teaser = Teaser(ref, t, tc)
    elif keep is not None:
        teaser = keep.teaser
    return StoryUnit(ref=ref, before=before, body=body, after=after, teaser=teaser)


# ---- per story --------------------------------------------------------------------------------------


def _flags(unit: StoryUnit, verdicts: dict[str, ClaimCheck]) -> list[dict]:
    return [
        {
            "sid": s.sid,
            "text": s.text,
            "verdict": verdicts[s.sid].verdict,
            "reason": verdicts[s.sid].reason or "",
        }
        for s in unit.body
        if verdicts[s.sid].verdict != "supported"
    ]


def _teaser_ok(unit: StoryUnit, verdicts: dict[str, ClaimCheck] | None) -> bool:
    if unit.teaser is None or verdicts is None:
        return unit.teaser is not None
    v = verdicts.get(f"r:{unit.ref}")
    return v is not None and v.verdict == "supported"


def _issues(flagged: list[dict], short_by: tuple[int, int] | None) -> list[str]:
    out = [
        f'"{f["text"]}" is {f["verdict"]}: {f["reason"] or "not stated in the passages"}. Say only what '
        "the passages support, or leave the claim out; keep the paragraph whole (no sentence may depend on "
        "one you cut)."
        for f in flagged
    ]
    if short_by:
        have, want = short_by
        out.append(
            f"The paragraph is {have} words; the budget is about {want}. Tell the story fully from its "
            "passages (more of what happened, the numbers and quotes, why, what came before, what "
            "happens next)."
        )
    return out


async def settle_story(cc: CallCtx, unit: StoryUnit, ctx: StoryContext, *, first: bool) -> StoryOutcome:
    verdicts = await check_story(cc, unit, ctx) if ctx.check else None
    if ctx.check and verdicts is None:
        return StoryOutcome(unit.ref, unit, "kept_unchecked", teaser_ok=unit.teaser is not None)
    flagged = _flags(unit, verdicts) if verdicts is not None else []
    have = sum(word_count(s.text) for s in unit.body)
    short = ctx.length_check and have < EXPAND_BELOW * ctx.words_per_story
    if not flagged and not short:
        return StoryOutcome(unit.ref, unit, "kept", teaser_ok=_teaser_ok(unit, verdicts))

    current, issues_flagged = unit, flagged
    short_by = (have, ctx.words_per_story) if short else None
    why = "rewrite failed"
    for attempt in range(MAX_REPAIRS):
        rw = await write_story(
            cc, unit.ref, ctx, current, _issues(issues_flagged, short_by), bridge=not first
        )
        new = to_unit(rw, unit.ref, ctx, unit, f"r{attempt}") if rw is not None else None
        if new is None:
            why = "rewrite failed"
            break
        if not ctx.check:
            longer = sum(word_count(s.text) for s in new.body) > have
            status = "lengthened" if longer else "kept"
            return StoryOutcome(unit.ref, new if longer else unit, status, flagged)
        v2 = await check_story(cc, new, ctx)
        if v2 is None:
            why = "re-check didn't run"
            break
        again = _flags(new, v2)
        if not again:
            status = "repaired" if flagged else "lengthened"
            return StoryOutcome(unit.ref, new, status, flagged, _teaser_ok(new, v2))
        flagged = flagged + [dict(f, after_repair=attempt + 1) for f in again]
        # The next rewrite starts from this one, with what is still wrong (length is no longer the issue).
        current, issues_flagged, short_by = new, again, None
        why = f"still unsupported after {attempt + 1} repairs"
    if any(not f.get("after_repair") for f in flagged):
        note = f"story {unit.ref} dropped whole: {why}"
        return StoryOutcome(unit.ref, None, "dropped", flagged, False, [note])
    note = f"story {unit.ref}: longer rewrite not used ({why})"
    return StoryOutcome(unit.ref, unit, "kept", flagged, _teaser_ok(unit, verdicts), [note])


async def write_reserve(cc: CallCtx, ref: str, ctx: StoryContext, *, first: bool) -> StoryOutcome:
    rw = await write_story(cc, ref, ctx, None, [], bridge=not first)
    unit = to_unit(rw, ref, ctx, None, "n") if rw is not None else None
    if unit is None:
        return StoryOutcome(ref, None, "dropped", notes=[f"reserve {ref}: not written"])
    if not ctx.check:
        return StoryOutcome(ref, unit, "kept", teaser_ok=unit.teaser is not None)
    v = await check_story(cc, unit, ctx)
    if v is None:
        return StoryOutcome(ref, None, "dropped", notes=[f"reserve {ref}: check didn't run"])
    flagged = _flags(unit, v)
    if flagged:
        return StoryOutcome(ref, None, "dropped", flagged, notes=[f"reserve {ref}: unsupported claims"])
    return StoryOutcome(ref, unit, "kept", teaser_ok=_teaser_ok(unit, v))


@dataclass
class Settled:
    order: list[str]  # final story order (reserves in the place of the stories they replace)
    slots: dict[str, StoryUnit | None]  # original story_ref -> what fills its place (None: nothing)
    teasers: dict[str, Teaser]
    replaced: dict[str, str]  # dropped ref -> reserve ref
    record: dict


async def settle_stories(
    cc: CallCtx,
    order: list[str],
    units: dict[str, StoryUnit],
    reserves: list[str],
    ctx: StoryContext,
    *,
    concurrency: int = 4,
    reserve_ok: Callable[[str, list[str]], bool] = lambda ref, chosen: True,
) -> Settled:
    refs = [r for r in order if r in units]
    subs = [cc.child() for _ in refs]
    outcomes: list[StoryOutcome] = await gather_bounded(
        [
            lambda u=units[r], sub=sub, i=i: settle_story(sub, u, ctx, first=i == 0)
            for i, (r, sub) in enumerate(zip(refs, subs, strict=True))
        ],
        concurrency,
    )  # type: ignore[assignment]
    for sub in subs:
        cc.trace.merge(sub.trace)
    by_ref = {o.ref: o for o in outcomes}
    final_order = list(refs)
    result: dict[str, StoryUnit | None] = {o.ref: o.unit for o in outcomes}
    replaced: dict[str, str] = {}
    notes = [n for o in outcomes for n in o.notes]
    left = [r for r in reserves if r not in units]
    for i, ref in enumerate(list(final_order)):
        if result.get(ref) is not None:
            continue
        tries = 0
        while left and tries < MAX_RESERVE_TRIES:
            cand = left.pop(0)
            chosen = [r for r in final_order if result.get(r) is not None]
            if not reserve_ok(cand, chosen):
                continue
            tries += 1
            o = await write_reserve(cc, cand, ctx, first=i == 0)
            by_ref[cand] = o
            notes += o.notes
            if o.unit is not None:
                result[cand] = o.unit
                final_order[i] = cand
                replaced[ref] = cand
                notes.append(f"story {ref} replaced by reserve {cand}")
                break
        else:
            if ref not in replaced:
                notes.append(f"story {ref} dropped; no reserve passed: the brief has one story fewer")
    teasers = {
        r: u.teaser
        for r in final_order
        if (u := result.get(r)) is not None and u.teaser is not None and by_ref[r].teaser_ok
    }
    record = {
        "checked": len(refs),
        "stories": {
            r: {"status": o.status, "flagged": o.flagged, "teaser_ok": o.teaser_ok} for r, o in by_ref.items()
        },
        "repaired": [r for r, o in by_ref.items() if o.status == "repaired"],
        "lengthened": [r for r, o in by_ref.items() if o.status == "lengthened"],
        "dropped_stories": [r for r, o in by_ref.items() if o.status == "dropped"],
        "unchecked": [r for r, o in by_ref.items() if o.status == "kept_unchecked"],
        "replaced": replaced,
        "notes": notes,
        "dropped_text": {
            r: " ".join(s.text for s in units[r].body)
            for r, o in by_ref.items()
            if o.status == "dropped" and r in units
        },
    }
    cc.trace.add("C8", "code", **record)
    slots = {ref: result.get(final_order[i]) for i, ref in enumerate(refs)}
    return Settled([r for r in final_order if result.get(r) is not None], slots, teasers, replaced, record)


__all__ = [
    "Settled",
    "StoryContext",
    "StoryRewrite",
    "StoryUnit",
    "check_story",
    "rebuild",
    "settle_stories",
    "split_units",
]
