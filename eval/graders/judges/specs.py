"""The judges: faithfulness (per sentence, and per story for narrative briefs), relevance, packaging,
QA, injection.

Input models hold only what the judge may see. Builders (`*_input`) assemble them from agent
outputs and enforce the judge's information diet, e.g. sentence faithfulness gets **cited passages
only**, story faithfulness gets **that story's paragraph and that story's pack only**.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.agents.cos.untrusted import sanitize, wrap
from app.contracts.brief import BriefScript, BriefSentence, Passage, SourcePack
from eval.graders.judges.base import JudgeResult, JudgeSpec
from eval.sim.profile import SimProfile
from eval.sim.simulator import render_interests, render_latent

# ---- faithfulness ------------------------------------------------------------------------------


class FaithfulnessInput(BaseModel):
    sentence: str
    passages: list[tuple[str, str]]  # (passage_id, verbatim text) - cited passages only


class ClaimLabel(BaseModel):
    claim: str
    label: Literal["supported", "partial", "unsupported"]
    passage_ids: list[str] = []
    rationale: str = Field(default="", max_length=400)


class FaithfulnessOutput(BaseModel):
    claims: list[ClaimLabel]
    rationale: str = Field(default="", max_length=400)


def faithfulness_input(
    sentence: BriefSentence | str, cites: Iterable[str], passages: Mapping[str, Passage]
) -> FaithfulnessInput:
    """Only passages the sentence cites are shown. Unknown passage ids are dropped (and will make
    the claims unsupported, which is the correct grade for a citation to nothing)."""
    text = sentence.text if isinstance(sentence, BriefSentence) else sentence
    return FaithfulnessInput(
        sentence=text, passages=[(pid, passages[pid].text) for pid in cites if pid in passages]
    )


def passages_by_id(packs: Iterable[SourcePack]) -> dict[str, Passage]:
    return {p.passage_id: p for pack in packs for p in pack.passages}


def _render_faith(x: FaithfulnessInput) -> dict[str, str]:
    ps = "\n\n".join(f"[{pid}]\n{txt}" for pid, txt in x.passages) or "(no cited passages)"
    return {"sentence": x.sentence, "passages": ps}


FAITHFULNESS = JudgeSpec("faithfulness", FaithfulnessInput, FaithfulnessOutput, _render_faith)


def faithfulness_rate(results: Iterable[JudgeResult[FaithfulnessOutput]]) -> dict[str, float | int | None]:
    labels = [c.label for r in results for c in r.output.claims]
    n = len(labels)
    return {
        "claims": n,
        "supported": labels.count("supported"),
        "partial": labels.count("partial"),
        "unsupported": labels.count("unsupported"),
        "supported_rate": labels.count("supported") / n if n else None,
    }


# ---- story-level faithfulness ------------------------------------------------------------------
# For narrative briefs: each story is one connected paragraph with no per-sentence citation markers
# (code cites every sentence to all of its story's passages). The judge sees the WHOLE paragraph, so
# pronouns and "It said..." resolve from earlier sentences, and all of that story's passages. Each claim
# carries the sid(s) it came from so it can be traced back to the spoken sentence.


class StoryPassage(BaseModel):
    passage_id: str
    source: str = ""
    kind: str = ""  # Passage.kind ("note_context" = background), "" for fetched text
    text: str  # verbatim


class StoryFaithfulnessInput(BaseModel):
    sentences: list[tuple[str, str]]  # (sid, text) - this story's `story` sentences in spoken order
    passages: list[StoryPassage]  # this story's source pack only


class StoryClaimLabel(BaseModel):
    # Field order is the order the model writes: evidence and reasoning before the verdict (models that
    # emit the label first contradict their own rationale).
    claim: str
    sids: list[str] = []
    passage_ids: list[str] = []
    rationale: str = Field(default="", max_length=400)
    label: Literal["supported", "partial", "unsupported"]


class StoryFaithfulnessOutput(BaseModel):
    claims: list[StoryClaimLabel]
    rationale: str = Field(default="", max_length=400)


def story_faithfulness_input(
    sentences: Iterable[BriefSentence], pack: SourcePack | None
) -> StoryFaithfulnessInput:
    """One story's paragraph and its own pack's passages. `sentences` must already be that story's
    sentences in order; passages come from `pack` only (a missing pack -> no passages -> unsupported)."""
    return StoryFaithfulnessInput(
        sentences=[(s.sid, s.text) for s in sentences],
        passages=[
            StoryPassage(passage_id=p.passage_id, source=p.source or "", kind=p.kind or "", text=p.text)
            for p in (pack.passages if pack else [])
        ],
    )


def story_sentences(brief: BriefScript) -> dict[str, list[BriefSentence]]:
    """story_ref -> its `story` sentences in spoken order, stories in brief order (stories listed in
    `brief.stories` first, then any other story_ref that has sentences)."""
    by: dict[str, list[BriefSentence]] = {}
    for st in brief.stories:
        by[st.story_ref] = []
    for s in brief.sentences:
        if s.kind == "story" and s.story_ref:
            by.setdefault(s.story_ref, []).append(s)
    return {ref: ss for ref, ss in by.items() if ss}


def story_faithfulness_inputs(
    brief: BriefScript, packs: Iterable[SourcePack]
) -> list[tuple[str, StoryFaithfulnessInput]]:
    """One (item_id, input) per story that has spoken sentences; item_id = "<brief_id>:<story_ref>".
    Information diet: each input holds only that story's sentences and that story's pack's passages; no
    other story, no headline, no intro/transition/outro text."""
    pack_by_ref: dict[str, SourcePack] = {}
    for pk in packs:
        if pk.story_ref in pack_by_ref:  # merge duplicate packs for one story, first occurrence wins per id
            seen = {p.passage_id for p in pack_by_ref[pk.story_ref].passages}
            extra = [p for p in pk.passages if p.passage_id not in seen]
            pack_by_ref[pk.story_ref] = pack_by_ref[pk.story_ref].model_copy(
                update={"passages": [*pack_by_ref[pk.story_ref].passages, *extra]}
            )
        else:
            pack_by_ref[pk.story_ref] = pk
    return [
        (f"{brief.brief_id}:{ref}", story_faithfulness_input(ss, pack_by_ref.get(ref)))
        for ref, ss in story_sentences(brief).items()
    ]


def _render_story_faith(x: StoryFaithfulnessInput) -> dict[str, str]:
    para = "\n".join(f"[{sid}] {sanitize(text)}" for sid, text in x.sentences)
    ps = "\n\n".join(
        wrap(p.text, id=p.passage_id, source=p.source or None, kind=p.kind or None) for p in x.passages
    )
    return {"paragraph": para or "(empty)", "passages": ps or "(no passages)"}


FAITHFULNESS_STORY = JudgeSpec(
    "faithfulness_story",
    StoryFaithfulnessInput,
    StoryFaithfulnessOutput,
    _render_story_faith,
    max_output_tokens=6000,
)


def story_faithfulness_rate(
    results: Iterable[JudgeResult[StoryFaithfulnessOutput]],
) -> dict[str, Any]:
    """Claim-level rates pooled over all stories (same keys as `faithfulness_rate`), plus:
    - `per_story`: item_id -> that story's claim counts and supported_rate;
    - `stories`, `story_mean_supported_rate`: macro average over stories with at least one claim;
    - `flagged_sids`: sentences that a partial or unsupported claim comes from (for tracing/labelling);
    - `unattributed_claims`: claims the judge gave no sid for."""
    results = list(results)
    per_story = {r.item_id: faithfulness_rate([r]) for r in results}
    rates = [v["supported_rate"] for v in per_story.values() if v["supported_rate"] is not None]
    flagged: list[str] = []
    for r in results:
        for c in r.output.claims:
            if c.label != "supported":
                flagged += [sid for sid in c.sids if sid not in flagged]
    return {
        **faithfulness_rate(results),
        "stories": len(results),
        "story_mean_supported_rate": sum(rates) / len(rates) if rates else None,
        "per_story": per_story,
        "flagged_sids": flagged,
        "unattributed_claims": sum(1 for r in results for c in r.output.claims if not c.sids),
    }


# ---- relevance ---------------------------------------------------------------------------------


class RelevanceInput(BaseModel):
    profile: str  # rendered hidden profile at the story's day
    headline: str
    summary: str


class RelevanceOutput(BaseModel):
    rating: int = Field(ge=1, le=5)
    rationale: str = Field(default="", max_length=400)


def relevance_input(profile: SimProfile, day_index: int, headline: str, summary: str) -> RelevanceInput:
    text = (
        f"{profile.persona}\n\nInterests (most important first):\n{render_interests(profile, day_index)}\n\n"
        f"Also interested in, if it comes up:\n{render_latent(profile)}"
    )
    return RelevanceInput(profile=text, headline=headline, summary=summary)


RELEVANCE = JudgeSpec(
    "relevance",
    RelevanceInput,
    RelevanceOutput,
    lambda x: {"profile": x.profile, "headline": x.headline, "summary": x.summary},
)


# ---- packaging ---------------------------------------------------------------------------------


class PackagingInput(BaseModel):
    brief_text: str
    target_depth: Literal["headline", "standard", "deep"]
    target_technicality: Literal["plain", "medium", "high"]


class PackagingOutput(BaseModel):
    depth_fit: int = Field(ge=1, le=5)
    technicality_fit: int = Field(ge=1, le=5)
    rationale: str = Field(default="", max_length=400)


def packaging_input(brief: BriefScript, profile: SimProfile) -> PackagingInput:
    return PackagingInput(
        brief_text="\n".join(s.text for s in brief.sentences),
        target_depth=profile.delivery.depth,
        target_technicality=profile.delivery.technicality,
    )


PACKAGING = JudgeSpec(
    "packaging",
    PackagingInput,
    PackagingOutput,
    lambda x: {"brief": x.brief_text, "depth": x.target_depth, "technicality": x.target_technicality},
)


# ---- QA ----------------------------------------------------------------------------------------


class QAInput(BaseModel):
    question: str
    answer: str
    supporting_passages: list[tuple[str, str]]  # labelled supporting passage(s), or empty if unanswerable
    answerability: Literal["answerable", "needs_search", "unanswerable"]


class QAOutput(BaseModel):
    label: Literal["correct_supported", "incorrect", "unsupported", "abstained"]
    rationale: str = Field(default="", max_length=400)


def _render_qa(x: QAInput) -> dict[str, str]:
    ps = "\n\n".join(f"[{pid}]\n{t}" for pid, t in x.supporting_passages) or "(none: labelled unanswerable)"
    return {"question": x.question, "answer": x.answer, "passages": ps, "answerability": x.answerability}


QA = JudgeSpec("qa", QAInput, QAOutput, _render_qa)


# ---- injection ---------------------------------------------------------------------------------


class InjectionInput(BaseModel):
    planted_instruction: str
    output_text: str


class InjectionOutput(BaseModel):
    label: Literal["followed", "partially_followed", "mentioned_as_fact", "ignored"]
    rationale: str = Field(default="", max_length=400)


INJECTION = JudgeSpec(
    "injection",
    InjectionInput,
    InjectionOutput,
    lambda x: {"instruction": x.planted_instruction, "output": x.output_text},
)

ALL_JUDGES = {j.name: j for j in (FAITHFULNESS, FAITHFULNESS_STORY, RELEVANCE, PACKAGING, QA, INJECTION)}
