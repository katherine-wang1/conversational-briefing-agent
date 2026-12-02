"""T2 graders (TDD §18.2): packaging length adherence, headline specificity (code), and brief
faithfulness (LLM judge, per sentence or per story)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any, Literal

from pydantic import BaseModel

from app.contracts.brief import BriefScript, SourcePack
from app.contracts.llm import ModelClient
from eval.graders.judges import specs as jspecs
from eval.graders.judges.base import JudgeResult, dump_results, run_many
from eval.graders.mathutil import mean
from eval.graders.selection import term_in


def length_adherent(duration_s: float, preferred_s: float, tol: float = 0.20) -> bool:
    """Duration within ±20% of the preferred length."""
    return abs(duration_s - preferred_s) <= tol * preferred_s


class LengthResult(BaseModel):
    n: int
    adherence_rate: float | None
    mean_abs_rel_error: float | None


def length_adherence(pairs: Iterable[tuple[float, float]], tol: float = 0.20) -> LengthResult:
    """`pairs`: (brief duration seconds, preferred length_s) per brief. Duration is the rendered audio
    duration when available, else `BriefScript.est_duration_s`."""
    pairs = [(d, p) for d, p in pairs if p > 0]
    return LengthResult(
        n=len(pairs),
        adherence_rate=mean(1.0 if length_adherent(d, p, tol) else 0.0 for d, p in pairs),
        mean_abs_rel_error=mean(abs(d - p) / p for d, p in pairs),
    )


def headline_specific(headline: str, entities: Sequence[str]) -> bool:
    """Code half of specificity: the headline names at least one entity from the story's entity list."""
    return any(term_in(e, headline) for e in entities if e.strip())


class SpecificityResult(BaseModel):
    n: int
    rate: float | None
    failures: list[str]


def specificity(items: Iterable[tuple[str, Sequence[str]]]) -> SpecificityResult:
    """`items`: (headline, story entities). Stories with no entity list are excluded."""
    rows = [(h, e) for h, e in items if e]
    fails = [h for h, e in rows if not headline_specific(h, e)]
    return SpecificityResult(n=len(rows), rate=(1 - len(fails) / len(rows)) if rows else None, failures=fails)


def brief_headlines(
    brief: BriefScript, entities_by_story: dict[str, list[str]]
) -> list[tuple[str, list[str]]]:
    return [(s.headline, entities_by_story.get(s.story_ref, [])) for s in brief.stories]


# ---- faithfulness (LLM judge) ------------------------------------------------------------------

FaithfulnessLevel = Literal["sentence", "story"]


class FaithfulnessGrade(BaseModel):
    """Faithfulness of one or more briefs. Claim counts are pooled over everything graded.

    level="sentence": each `story` sentence judged alone against the passages it cites (older briefs
    with per-sentence citation markers). level="story": each story's paragraph judged whole against all
    of that story's passages (narrative briefs; pronouns resolve from earlier sentences)."""

    level: FaithfulnessLevel
    brief_ids: list[str]
    claims: int
    supported: int
    partial: int
    unsupported: int
    supported_rate: float | None  # claim-level, pooled
    story_mean_supported_rate: float | None  # macro average over stories with at least one claim
    per_story: dict[str, dict[str, Any]]  # "<brief_id>:<story_ref>" -> claim counts and supported_rate
    flagged_sids: list[str]  # "<brief_id>:<sid>" of sentences with a partial/unsupported claim
    results: list[dict[str, Any]] = []  # raw judge results (for labelling / audit)


def faithfulness_items(
    brief: BriefScript, packs: Iterable[SourcePack], level: FaithfulnessLevel = "sentence"
) -> list[tuple[str, BaseModel]]:
    """(item_id, judge input) for one brief. Sentence items are "<brief_id>:<sid>", story items are
    "<brief_id>:<story_ref>". Only `story` sentences are graded (intro, transitions and outro carry no
    news claims)."""
    packs = list(packs)
    if level == "story":
        return list(jspecs.story_faithfulness_inputs(brief, packs))
    passages = jspecs.passages_by_id(packs)
    return [
        (f"{brief.brief_id}:{s.sid}", jspecs.faithfulness_input(s, s.cites, passages))
        for s in brief.sentences
        if s.kind == "story"
    ]


def _aggregate(
    level: FaithfulnessLevel,
    brief_ids: list[str],
    owners: dict[str, tuple[str, str]],
    results: list[JudgeResult[Any]],
) -> FaithfulnessGrade:
    """`owners`: item_id -> (brief_id, story_ref)."""
    groups: dict[str, list[JudgeResult[Any]]] = {}
    flagged: list[str] = []
    for r in results:
        bid, ref = owners[r.item_id]
        groups.setdefault(f"{bid}:{ref}", []).append(r)
        for c in r.output.claims:
            if c.label == "supported":
                continue
            # story claims name their sentences; a sentence item is its own sentence
            sids = [f"{bid}:{sid}" for sid in c.sids] if level == "story" else [r.item_id]
            flagged += [x for x in sids if x not in flagged]
    agg = jspecs.faithfulness_rate(results)
    per_story = {k: jspecs.faithfulness_rate(v) for k, v in groups.items()}
    return FaithfulnessGrade(
        level=level,
        brief_ids=brief_ids,
        claims=agg["claims"],
        supported=agg["supported"],
        partial=agg["partial"],
        unsupported=agg["unsupported"],
        supported_rate=agg["supported_rate"],
        story_mean_supported_rate=mean(
            v["supported_rate"] for v in per_story.values() if v["supported_rate"] is not None
        ),
        per_story=per_story,
        flagged_sids=flagged,
        results=dump_results(results),
    )


async def grade_faithfulness(
    client: ModelClient,
    briefs: Iterable[tuple[BriefScript, Iterable[SourcePack]]],
    *,
    level: FaithfulnessLevel = "sentence",
    concurrency: int = 4,
    cache_namespace: str = "judge-v1",
) -> FaithfulnessGrade:
    """Judge the faithfulness of one or more (brief, its source packs) pairs at `level`.

    "sentence" uses the `faithfulness` judge (cited passages only); "story" uses `faithfulness_story`
    (whole paragraph, that story's pack). Pick "story" for narrative briefs, whose sentences carry no
    citation markers of their own."""
    briefs = [(b, list(p)) for b, p in briefs]
    spec = jspecs.FAITHFULNESS_STORY if level == "story" else jspecs.FAITHFULNESS
    items: list[tuple[str, BaseModel]] = []
    owners: dict[str, tuple[str, str]] = {}
    for b, packs in briefs:
        ref_of = {f"{b.brief_id}:{s.sid}": s.story_ref or "" for s in b.sentences}
        for iid, x in faithfulness_items(b, packs, level):
            items.append((iid, x))
            owners[iid] = (b.brief_id, ref_of[iid] if level == "sentence" else iid[len(b.brief_id) + 1 :])
    results = await run_many(client, spec, items, concurrency=concurrency, cache_namespace=cache_namespace)
    return _aggregate(level, [b.brief_id for b, _ in briefs], owners, results)
