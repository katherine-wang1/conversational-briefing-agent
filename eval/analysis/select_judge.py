"""Validate the T2/T3 grounding judges by two independent judges (docs/eval-plan.md T2, F-9).

Kate does not hand-label grounding. Two judges from different model families, both different from the
agent's (Anthropic), grade the same batch: the 30 brief stories (`items_story.jsonl`, per sentence) and
the 15 voice answers (`items_answer.jsonl`) built by `eval/labels/final/build_items.py`. The script
reports their agreement and each judge's rates, writes every disagreement with both rationales to
`eval/labels/final/judge_disagreements.md` (Kate may adjudicate a handful), and recommends:

- inter-judge κ (collapsed: supported vs not for sentences; correct_supported vs the rest for answers)
  ≥ 0.6: grade everything with the cheaper judge and report κ;
- otherwise: grade with both judges and report both.

    python -m eval.analysis.select_judge --dry-run       # n and estimated cost, no calls
    python -m eval.analysis.select_judge --out eval/labels/final/judge_calibration.md

Defaults: judges `openai/gpt-6.2-sol google/gemini-4-hydrogen` (OpenRouter, both with structured
output). Anthropic and Tinker judges are refused.

**Optional human path.** If a labels file exists (`eval/labels/final/labels_kate.jsonl`, the labelling
page's db rows), each judge is also compared with Kate's labels and the older selection rule is
reported too: the cheapest judge whose κ is within `--margin` of the best.

## Inputs

**Items**: exactly the files `eval/labels/final/build_items.py` writes (schema in
`eval/labels/final/README.md`). Story items: `item_id`, `display_order`, `sentences` `[{sid, text}]`,
`passages` `[{passage_id, source, kind, text}]`. Answer items: `item_id`, `display_order`, `context`
`[{role, text}]`, `question`, `answer`, `passages` `[{passage_id, source, kind, text, cited}]`.

**Labels** (optional, `labels_kate.jsonl`): one JSON object per line, each a record of the labelling
page's artifact database (collection `labels`) exactly as the page stores it:

    {"item_id": "story:...", "kind": "story",
     "sentences": {"s002": "supported" | "partial" | "unsupported" | "no_claim", ...}, "note": "", ...}
    {"item_id": "answer:...", "kind": "answer",
     "label": "correct_supported" | "incorrect" | "unsupported" | "abstained",
     "answered": "answered" | "deflected", "sources_answer": "yes" | "no", "note": "", ...}

Rows are joined on `item_id` (else the db key `s01`…`s30` / `a01`…`a15` through `display_order`);
wrapped exports and the page's backup download are unwrapped.

## What is compared (README § Mapping to judge output)

- **Story** (`faithfulness_story`): per sentence, a judge's label is the worst label (unsupported >
  partial > supported) of the claims whose `sids` include it, and `no_claim` when no claim covers it.
  Agreement over the four labels and collapsed to supported (supported, no_claim) vs not supported
  (partial, unsupported). Claims with no sids are dropped and counted.
- **Answer** (`qa`): the judge's label (four labels), and correct_supported vs the rest. Judge input as
  in T3 (`eval/voice_eval/t3.py`): the question with the exchange before it, the answer, the item's
  passages, `answerability` = the item's (answerable), or Kate's `sources_answer` when labels exist.
- **Cost**: measured from this run's judge ledger (no call cache, so every judge pays in full).
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from eval.graders.judges import specs as jspecs
from eval.graders.judges.base import JudgeResult, run_judge
from eval.labeling.store import cohen_kappa

FINAL = Path("eval/labels/final")
# Two judges from different families, both different from the agent's (Anthropic). gemini-4-hydrogen:
# on OpenRouter's catalog with structured outputs (checked 2026-12-04), the cheaper of the two.
JUDGES = ["openai/gpt-6.2-sol", "google/gemini-4-hydrogen"]
CANDIDATES = JUDGES  # older name
KAPPA_OK = 0.6  # inter-judge κ (collapsed) at or above which one (the cheaper) judge grades everything
STORY_LABELS = ["no_claim", "supported", "partial", "unsupported"]  # in order of severity
ANSWER_LABELS = ["correct_supported", "incorrect", "unsupported", "abstained"]
_RANK = {lab: i for i, lab in enumerate(STORY_LABELS)}
NOT_SUPPORTED = {"partial", "unsupported"}

# USD per million tokens (input, output), for --dry-run only. gpt-6.2-sol: exact fit of the 2026-12-04
# ledgers (docs/smoke/2026-12-04). gpt-6.1-terra: approximate, from that day's probe (~0.55x sol a story).
# gemini-4-hydrogen: OpenRouter list price, 2026-12-04.
PRICES = {
    "openai/gpt-6.2-sol": (2.5, 10.0),
    "openai/gpt-6.1-terra": (1.4, 5.5),
    "google/gemini-4-hydrogen": (1.5, 7.5),
}
# USD per (story, answer) measured on this batch, 2026-12-04. Stories: prompt faithfulness_story v2
# (judge_calibration_v2.md; gemini at medium effort, judge_calibration_v2b.md). Answers: the first run
# (judge_calibration.md, gemini at default effort: it reasoned at length, some calls hit the cap and were
# retried). The token estimate below misses reasoning, so measured figures are used where known.
MEASURED = {"openai/gpt-6.2-sol": (0.0173, 0.0042), "google/gemini-4-hydrogen": (0.0308, 0.0103)}
# Typical output tokens a call (story: the claim list plus reasoning, 1000-1600 measured; qa: ~70).
OUT_TOKENS = {"story": 1300, "answer": 120}


# ---- loading -------------------------------------------------------------------------------------


def read_jsonl(paths: Iterable[Path]) -> list[dict[str, Any]]:
    out = []
    for p in paths:
        out += [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
    return out


def _pairs(xs: Any, id_key: str) -> list[tuple[str, str]]:
    return [(x[id_key], x["text"]) if isinstance(x, dict) else (x[0], x[1]) for x in xs or []]


@dataclass
class StoryItem:
    item_id: str
    display_order: int | None
    input: jspecs.StoryFaithfulnessInput


@dataclass
class AnswerItem:
    item_id: str
    display_order: int | None
    question: str  # as the judge sees it (with the exchange before it)
    answer: str
    passages: list[tuple[str, str]]
    answerability: str = "answerable"

    def qa_input(self, sources_answer: str | None = None) -> jspecs.QAInput:
        ans = {"yes": "answerable", "no": "unanswerable"}.get(
            (sources_answer or "").lower(), self.answerability
        )
        return jspecs.QAInput(
            question=self.question, answer=self.answer, supporting_passages=self.passages, answerability=ans
        )


def story_items(rows: Iterable[dict]) -> dict[str, StoryItem]:
    out = {}
    for r in rows:
        ps = [
            jspecs.StoryPassage(
                passage_id=p["passage_id"],
                source=p.get("source") or "",
                kind=p.get("kind") or "",
                text=p["text"],
            )
            if isinstance(p, dict)
            else jspecs.StoryPassage(passage_id=p[0], text=p[1])
            for p in r.get("passages", [])
        ]
        x = jspecs.StoryFaithfulnessInput(sentences=_pairs(r["sentences"], "sid"), passages=ps)
        out[r["item_id"]] = StoryItem(r["item_id"], r.get("display_order"), x)
    return out


def judge_question(question: str, context: list[dict[str, Any]] | None) -> str:
    """Same rendering as T3's `judge_question`: the last exchange before the question, then it."""
    hist = [(c.get("role"), c.get("text") or "") for c in (context or [])][-2:]
    if not hist:
        return question
    prior = "\n".join(f"{'Listener' if r == 'user' else 'Assistant'}: {t[:500]}" for r, t in hist)
    return f"(Earlier in the conversation)\n{prior}\n\n(The question)\n{question}"


def answer_items(rows: Iterable[dict]) -> dict[str, AnswerItem]:
    return {
        r["item_id"]: AnswerItem(
            item_id=r["item_id"],
            display_order=r.get("display_order"),
            question=judge_question(r["question"], r.get("context")),
            answer=r["answer"],
            passages=_pairs(r.get("passages", r.get("supporting_passages")), "passage_id"),
            answerability=r.get("answerability") or "answerable",
        )
        for r in rows
    }


@dataclass
class Labels:
    sentences: dict[str, dict[str, str]] = field(default_factory=dict)  # story item -> sid -> label
    answer: dict[str, str] = field(default_factory=dict)  # answer item -> qa label
    answered: dict[str, str] = field(default_factory=dict)  # answer item -> answered | deflected
    sources_answer: dict[str, str] = field(default_factory=dict)  # answer item -> yes | no
    problems: list[str] = field(default_factory=list)


def _unwrap(rows: Iterable[dict]) -> Iterable[tuple[str | None, dict]]:
    """(db key, record) for each label record, whatever wrapper the export used."""
    for r in rows:
        if isinstance(r.get("labels"), list):  # the page's "Download labels (JSON)" backup
            yield from _unwrap(r["labels"])
            continue
        key = r.get("key") or r.get("id") or r.get("_id")
        for k in ("value", "data", "doc", "document"):
            if isinstance(r.get(k), dict) and "item_id" not in r:
                yield key, r[k]
                break
        else:
            yield key, r


def load_labels(
    rows: Iterable[dict],
    stories: Mapping[str, StoryItem] | None = None,
    answers: Mapping[str, AnswerItem] | None = None,
) -> Labels:
    by_key: dict[str, str] = {}
    for prefix, items in (("s", stories or {}), ("a", answers or {})):
        for it in items.values():
            if it.display_order is not None:
                by_key[f"{prefix}{int(it.display_order):02d}"] = it.item_id
    lab = Labels()
    for key, r in _unwrap(rows):
        key = str(key).rsplit("/", 1)[-1] if key else None
        iid = r.get("item_id") or by_key.get(key or "")
        if not iid:
            lab.problems.append(f"row without item_id (key {key!r}) skipped")
            continue
        kind = r.get("kind") or ("story" if isinstance(r.get("sentences"), dict) else "answer")
        if kind == "story":
            sents = {}
            for sid, v in (r.get("sentences") or {}).items():
                if not v:
                    continue
                v = str(v).lower()
                if v not in _RANK:
                    lab.problems.append(f"{iid} {sid}: unknown label {v!r} skipped")
                    continue
                sents[sid] = v
            if sents:
                lab.sentences[iid] = sents
            else:
                lab.sentences.pop(iid, None)
            continue
        v = str(r.get("label") or "").lower()
        if v in ANSWER_LABELS:
            lab.answer[iid] = v
        elif v:
            lab.problems.append(f"{iid}: unknown answer label {v!r} skipped")
        if r.get("answered"):
            lab.answered[iid] = str(r["answered"]).lower()
        if r.get("sources_answer"):
            lab.sources_answer[iid] = str(r["sources_answer"]).lower()
    return lab


# ---- judge outputs -> label space ----------------------------------------------------------------


def sentence_labels(
    x: jspecs.StoryFaithfulnessInput, out: jspecs.StoryFaithfulnessOutput
) -> tuple[dict[str, str], int]:
    """Worst claim label per sentence (`no_claim` when no claim covers it), and the number of claims
    with no sids (dropped)."""
    lab = {sid: "no_claim" for sid, _ in x.sentences}
    for c in out.claims:
        for sid in c.sids:
            if sid in lab and _RANK[c.label] > _RANK[lab[sid]]:
                lab[sid] = c.label
    return lab, sum(1 for c in out.claims if not c.sids)


def collapse(label: str) -> str:
    return "not_supported" if label in NOT_SUPPORTED else "supported"


# ---- agreement -----------------------------------------------------------------------------------


def agree(human: Mapping[str, str], judge: Mapping[str, str], cats: list[str] | None = None) -> dict:
    keys = sorted(set(human) & set(judge))
    a, b = [human[k] for k in keys], [judge[k] for k in keys]
    return {
        "n": len(keys),
        "accuracy": sum(x == y for x, y in zip(a, b, strict=True)) / len(keys) if keys else None,
        "kappa": cohen_kappa(a, b, categories=cats) if keys else None,
    }


@dataclass
class CandidateResult:
    model: str
    cost_usd: float = 0.0
    story_items: int = 0
    answer_items: int = 0
    story4: dict = field(default_factory=dict)
    story2: dict = field(default_factory=dict)
    answer4: dict = field(default_factory=dict)
    answer2: dict = field(default_factory=dict)
    unattributed_claims: int = 0
    confusion_story: dict = field(default_factory=dict)  # (kate, judge) -> count
    confusion_answer: dict = field(default_factory=dict)
    per_item: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def items(self) -> int:
        return self.story_items + self.answer_items


def labelled(
    stories: Mapping[str, StoryItem], answers: Mapping[str, AnswerItem], labels: Labels
) -> tuple[list[str], list[str]]:
    return [i for i in stories if i in labels.sentences], [i for i in answers if i in labels.answer]


async def _judge_all(
    client: Any, spec: Any, pairs: list[tuple[str, Any]], ns: str, concurrency: int, errors: list
):
    sem = asyncio.Semaphore(concurrency)

    async def one(iid: str, x: Any) -> JudgeResult | None:
        async with sem:
            try:
                return await run_judge(client, spec, x, item_id=iid, cache_namespace=ns)
            except Exception as e:  # noqa: BLE001 - one bad item must not sink the candidate
                errors.append(f"{iid}: {type(e).__name__}: {e}"[:300])
                return None

    return [r for r in await asyncio.gather(*(one(i, x) for i, x in pairs)) if r is not None]


def _count(pairs: Iterable[tuple[str, str]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for a, b in pairs:
        out[f"{a} -> {b}"] = out.get(f"{a} -> {b}", 0) + 1
    return dict(sorted(out.items()))


@dataclass
class JudgeRun:
    """One judge model's verdicts on the batch: per story sentence (label, rationale of the worst claim
    covering it) and per answer (label, rationale)."""

    model: str
    cost_usd: float = 0.0
    sentences: dict[str, dict[str, tuple[str, str]]] = field(default_factory=dict)  # item -> sid -> v
    answers: dict[str, tuple[str, str]] = field(default_factory=dict)
    unattributed_claims: int = 0
    errors: list[str] = field(default_factory=list)
    claims: dict[str, list[dict]] = field(default_factory=dict)  # story item -> the judge's raw claims


def sentence_verdicts(
    x: jspecs.StoryFaithfulnessInput, out: jspecs.StoryFaithfulnessOutput
) -> dict[str, tuple[str, str]]:
    """sid -> (worst label, that claim's rationale); `no_claim` when no claim covers the sentence."""
    lab, _ = sentence_labels(x, out)
    why = {sid: "" for sid in lab}
    for c in out.claims:
        for sid in c.sids:
            if sid in lab and c.label == lab[sid] and not why[sid]:
                span = f" [sids {', '.join(c.sids)}]" if len(c.sids) > 1 else ""
                why[sid] = f"{c.claim}{span} — {c.rationale}".strip(" —")
    return {sid: (lab[sid], why[sid]) for sid in lab}


async def run_judge_model(
    client: Any,
    model: str,
    stories: Mapping[str, StoryItem],
    answers: Mapping[str, AnswerItem],
    *,
    story_ids: Iterable[str] | None = None,
    answer_ids: Iterable[str] | None = None,
    sources_answer: Mapping[str, str] | None = None,
    concurrency: int = 6,
) -> JudgeRun:
    """Judge the given story and answer items (default: all of them) with one model."""
    run = JudgeRun(model=model)
    ns = f"select-judge:{model}"
    s_ids = list(stories if story_ids is None else story_ids)
    a_ids = list(answers if answer_ids is None else answer_ids)
    if s_ids:
        pairs = [(i, stories[i].input) for i in s_ids]
        for r in await _judge_all(client, jspecs.FAITHFULNESS_STORY, pairs, ns, concurrency, run.errors):
            run.sentences[r.item_id] = sentence_verdicts(stories[r.item_id].input, r.output)
            run.claims[r.item_id] = [c.model_dump() for c in r.output.claims]
            run.unattributed_claims += sum(1 for c in r.output.claims if not c.sids)
    if a_ids:
        sa = sources_answer or {}
        pairs = [(i, answers[i].qa_input(sa.get(i))) for i in a_ids]
        for r in await _judge_all(client, jspecs.QA, pairs, ns, concurrency, run.errors):
            run.answers[r.item_id] = (r.output.label, r.output.rationale)
    return run


def compare_with_labels(run: JudgeRun, labels: Labels) -> CandidateResult:
    """One judge's verdicts against Kate's labels (the optional human path)."""
    res = CandidateResult(model=run.model, cost_usd=run.cost_usd, errors=list(run.errors))
    res.unattributed_claims = run.unattributed_claims
    human, judge = {}, {}
    for iid, verdicts in run.sentences.items():
        if iid not in labels.sentences:
            continue
        res.story_items += 1
        for sid, hl in labels.sentences[iid].items():
            if sid in verdicts:
                human[f"{iid}|{sid}"] = hl
                judge[f"{iid}|{sid}"] = verdicts[sid][0]
                res.per_item.append({"item_id": iid, "sid": sid, "kate": hl, "judge": verdicts[sid][0]})
    if res.story_items:
        res.story4 = agree(human, judge, STORY_LABELS)
        res.story2 = agree(
            {k: collapse(v) for k, v in human.items()},
            {k: collapse(v) for k, v in judge.items()},
            ["supported", "not_supported"],
        )
        res.confusion_story = _count((human[k], judge[k]) for k in human)
    ha = {i: labels.answer[i] for i in run.answers if i in labels.answer}
    ja = {i: run.answers[i][0] for i in ha}
    for i in ha:
        res.per_item.append({"item_id": i, "kate": ha[i], "judge": ja[i]})
    res.answer_items = len(ha)
    if ha:
        res.answer4 = agree(ha, ja, ANSWER_LABELS)
        pos = "correct_supported"
        res.answer2 = agree(
            {k: v if v == pos else "other" for k, v in ha.items()},
            {k: v if v == pos else "other" for k, v in ja.items()},
            [pos, "other"],
        )
        res.confusion_answer = _count((ha[k], ja[k]) for k in ha)
    return res


async def evaluate(
    client: Any,
    model: str,
    stories: Mapping[str, StoryItem],
    answers: Mapping[str, AnswerItem],
    labels: Labels,
    *,
    concurrency: int = 6,
) -> CandidateResult:
    """Judge only the items Kate labelled and compare with her labels."""
    s_ids, a_ids = labelled(stories, answers, labels)
    run = await run_judge_model(
        client,
        model,
        stories,
        answers,
        story_ids=s_ids,
        answer_ids=a_ids,
        sources_answer=labels.sources_answer,
        concurrency=concurrency,
    )
    return compare_with_labels(run, labels)


# ---- two-judge calibration -----------------------------------------------------------------------


def _answer2(v: str) -> str:
    return v if v == "correct_supported" else "other"


def inter_judge(a: JudgeRun, b: JudgeRun) -> dict[str, Any]:
    """Agreement between two judges on the items both judged: per story sentence (four labels and
    supported vs not) and per answer (four labels and correct_supported vs the rest)."""
    sa, sb = {}, {}
    for iid in sorted(set(a.sentences) & set(b.sentences)):
        for sid in sorted(set(a.sentences[iid]) & set(b.sentences[iid])):
            sa[f"{iid}|{sid}"], sb[f"{iid}|{sid}"] = a.sentences[iid][sid][0], b.sentences[iid][sid][0]
    aa = {i: a.answers[i][0] for i in sorted(set(a.answers) & set(b.answers))}
    ab = {i: b.answers[i][0] for i in aa}
    return {
        "judges": [a.model, b.model],
        "story_items": len(set(a.sentences) & set(b.sentences)),
        "story4": agree(sa, sb, STORY_LABELS),
        "story2": agree(
            {k: collapse(v) for k, v in sa.items()},
            {k: collapse(v) for k, v in sb.items()},
            ["supported", "not_supported"],
        ),
        "answer4": agree(aa, ab, ANSWER_LABELS),
        "answer2": agree(
            {k: _answer2(v) for k, v in aa.items()},
            {k: _answer2(v) for k, v in ab.items()},
            ["correct_supported", "other"],
        ),
        "confusion_story": _count((sa[k], sb[k]) for k in sa),
        "confusion_answer": _count((aa[k], ab[k]) for k in aa),
    }


def judge_rates(r: JudgeRun) -> dict[str, Any]:
    """Each judge's own rates: sentence label shares, stories with any not-supported / unsupported
    sentence, answer label shares."""
    labs = [v[0] for sents in r.sentences.values() for v in sents.values()]
    n = len(labs)
    stories = list(r.sentences.values())
    ans = [v[0] for v in r.answers.values()]
    return {
        "sentences": n,
        "sentence_share": {k: labs.count(k) / n for k in STORY_LABELS} if n else {},
        "stories": len(stories),
        "story_any_not_supported": (
            sum(any(collapse(v[0]) == "not_supported" for v in s.values()) for s in stories) / len(stories)
            if stories
            else None
        ),
        "story_any_unsupported": (
            sum(any(v[0] == "unsupported" for v in s.values()) for s in stories) / len(stories)
            if stories
            else None
        ),
        "answers": len(ans),
        "answer_share": {k: ans.count(k) / len(ans) for k in ANSWER_LABELS} if ans else {},
    }


def recommend_calibration(
    cal: dict[str, Any], runs: list[JudgeRun], threshold: float = KAPPA_OK
) -> dict[str, Any]:
    """Inter-judge κ (collapsed) ≥ threshold: grade everything with the cheaper judge and report κ;
    otherwise grade with both and report both."""
    cheaper = min(runs, key=lambda r: r.cost_usd).model
    out = {}
    for task, key in (("story", "story2"), ("answer", "answer2")):
        k = cal[key].get("kappa")
        ok = k is not None and k >= threshold
        out[task] = {"kappa": k, "ok": ok, "use": [cheaper] if ok else [r.model for r in runs]}
    return out


def disagreements_md(
    a: JudgeRun, b: JudgeRun, story_rows: Mapping[str, dict], answer_rows: Mapping[str, dict]
) -> str:
    """Every sentence and answer where the two judges differ (collapsed first, then the rest), with both
    rationales, for optional adjudication by Kate."""
    lines = [
        "# Judge disagreements (generated by `eval/analysis/select_judge.py`)",
        "",
        f"Judges: A = `{a.model}`, B = `{b.model}`. Story sentences first (those where one judge says"
        " supported and the other not come first), then answers. To adjudicate, write your verdict after"
        " **Kate:** on any row; a handful is enough.",
        "",
    ]
    rows = []
    for iid in sorted(set(a.sentences) & set(b.sentences)):
        sents = {x["sid"]: x["text"] for x in story_rows.get(iid, {}).get("sentences", [])}
        for sid in sorted(set(a.sentences[iid]) & set(b.sentences[iid])):
            va, vb = a.sentences[iid][sid], b.sentences[iid][sid]
            if va[0] != vb[0]:
                rows.append((collapse(va[0]) == collapse(vb[0]), iid, sid, sents.get(sid, ""), va, vb))
    rows.sort(key=lambda r: (r[0], r[1], r[2]))
    lines += [f"## Story sentences ({len(rows)}; {sum(1 for r in rows if not r[0])} cross supported/not)", ""]
    for n, (same, iid, sid, text, va, vb) in enumerate(rows, 1):
        head = story_rows.get(iid, {}).get("headline", "")
        lines += [
            f"### S{n}. `{iid}` {sid}{'' if same else ' (supported vs not)'}",
            f"*{head}*" if head else "",
            f"> {text}",
            f"- **A: {va[0]}** — {va[1] or '(no rationale)'}",
            f"- **B: {vb[0]}** — {vb[1] or '(no rationale)'}",
            "- **Kate:** ",
            "",
        ]
    arows = [i for i in sorted(set(a.answers) & set(b.answers)) if a.answers[i][0] != b.answers[i][0]]
    lines += [f"## Answers ({len(arows)})", ""]
    for n, i in enumerate(arows, 1):
        r = answer_rows.get(i, {})
        lines += [
            f"### A{n}. `{i}`",
            f"> **Q:** {r.get('question', '')}",
            f"> **Answer:** {r.get('answer', '')}",
            f"- **A: {a.answers[i][0]}** — {a.answers[i][1] or '(no rationale)'}",
            f"- **B: {b.answers[i][0]}** — {b.answers[i][1] or '(no rationale)'}",
            "- **Kate:** ",
            "",
        ]
    return "\n".join(x for x in lines) + "\n"


def recommend(
    results: list[CandidateResult], key: Callable[[CandidateResult], float | None], margin: float
) -> str | None:
    """The cheapest candidate whose kappa is within `margin` of the best."""
    scored = [(key(r), r) for r in results if key(r) is not None]
    if not scored:
        return None
    best = max(k for k, _ in scored)
    ok = [r for k, r in scored if k >= best - margin]
    return min(ok, key=lambda r: r.cost_usd).model


# ---- dry run -------------------------------------------------------------------------------------


def estimate(
    stories: Mapping[str, StoryItem],
    answers: Mapping[str, AnswerItem],
    labels: Labels | None,
    candidates: list[str],
) -> dict[str, Any]:
    """n of items/sentences (labelled ones, or all items when `labels` is None) and estimated cost per
    judge (~4 characters a token)."""
    if labels is None:
        s_ids, a_ids, labels = list(stories), list(answers), Labels()
        n_sent = sum(len(stories[i].input.sentences) for i in s_ids)
    else:
        s_ids, a_ids = labelled(stories, answers, labels)
        n_sent = sum(len(v) for k, v in labels.sentences.items() if k in stories)
    tin = {"story": 0, "answer": 0}
    for i in s_ids:
        sys_, user = jspecs.FAITHFULNESS_STORY.build(stories[i].input)
        tin["story"] += (len(sys_) + len(user)) // 4
    for i in a_ids:
        sys_, user = jspecs.QA.build(answers[i].qa_input(labels.sources_answer.get(i)))
        tin["answer"] += (len(sys_) + len(user)) // 4
    tout = {"story": OUT_TOKENS["story"] * len(s_ids), "answer": OUT_TOKENS["answer"] * len(a_ids)}
    cost = {}
    for m in candidates:
        if m in MEASURED:  # per-item cost seen on this batch (reasoning tokens, retries included)
            ms, ma = MEASURED[m]
            cost[m] = round(len(s_ids) * ms + len(a_ids) * ma, 4)
            continue
        pi, po = PRICES.get(m, PRICES[CANDIDATES[0]])
        cost[m] = round(sum(tin.values()) * pi / 1e6 + sum(tout.values()) * po / 1e6, 4)
    return {
        "story_items": len(s_ids),
        "story_sentences": n_sent,
        "answer_items": len(a_ids),
        "answers_with_sources_answer": sum(1 for i in a_ids if i in labels.sources_answer),
        "input_tokens": tin,
        "output_tokens": tout,
        "cost_usd": cost,
        "total_usd": round(sum(cost.values()), 4),
        "unpriced": [m for m in candidates if m not in PRICES],
    }


# ---- report --------------------------------------------------------------------------------------


def _f(x: float | None, d: int = 3) -> str:
    return "—" if x is None else f"{x:.{d}f}"


def report(results: list[CandidateResult], margin: float) -> str:
    lines = [
        "# Judge selection (generated by `eval/analysis/select_judge.py`)",
        "",
        "Story judge (`faithfulness_story`), per sentence Kate labelled:",
        "",
        "| Candidate | stories | n sentences | acc (4 labels) | κ (4 labels) | acc supported vs not | "
        "κ supported vs not | claims without sids |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| `{r.model}` | {r.story_items} | {r.story4.get('n', 0)} | {_f(r.story4.get('accuracy'))} | "
            f"{_f(r.story4.get('kappa'))} | {_f(r.story2.get('accuracy'))} | {_f(r.story2.get('kappa'))} | "
            f"{r.unattributed_claims} |"
        )
    lines += [
        "",
        "Answer judge (`qa`), per answer Kate labelled:",
        "",
        "| Candidate | n answers | acc (4 labels) | κ (4 labels) | acc correct_supported vs not | "
        "κ correct_supported vs not |",
        "|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| `{r.model}` | {r.answer4.get('n', 0)} | {_f(r.answer4.get('accuracy'))} | "
            f"{_f(r.answer4.get('kappa'))} | {_f(r.answer2.get('accuracy'))} | {_f(r.answer2.get('kappa'))} |"
        )
    lines += ["", "| Candidate | items judged | cost (USD) | USD / item |", "|---|---|---|---|"]
    for r in results:
        per_item = _f(r.cost_usd / r.items if r.items else None, 5)
        lines.append(f"| `{r.model}` | {r.items} | {r.cost_usd:.4f} | {per_item} |")
    story = recommend(results, lambda r: r.story4.get("kappa"), margin)
    answer = recommend(results, lambda r: r.answer4.get("kappa"), margin)
    lines += [
        "",
        f"Rule: the cheapest candidate whose κ (4 labels) is within {margin} of the best candidate's.",
        f"- **T2 story judge (`judge.faithfulness_story`): {story or '— (no story labels)'}**",
        f"- **T3 answer judge (`judge.qa`): {answer or '— (no answer labels)'}**",
        "",
        "Set the chosen models on these roles in `config/models.yaml` (a judge change means regrading,"
        " never rerunning the agent).",
        "",
        "Confusion (Kate -> judge):",
    ]
    for r in results:
        lines.append(f"- `{r.model}` stories: {r.confusion_story or '—'}")
        lines.append(f"- `{r.model}` answers: {r.confusion_answer or '—'}")
    for r in results:
        if r.errors:
            lines.append(f"- `{r.model}` errors ({len(r.errors)}): {'; '.join(r.errors)[:500]}")
    return "\n".join(lines)


def load_run(
    path: Path, model: str, story_rows: Mapping[str, dict], answer_rows: Mapping[str, dict]
) -> JudgeRun:
    """One judge's verdicts from an earlier run's `.jsonl` (and `_claims.jsonl`, `.json` cost when present),
    limited to the given items; the cost is prorated to them."""
    run = JudgeRun(model=model)
    for r in read_jsonl([path]):
        if r.get("model") != model:
            continue
        if "sid" in r and r["item_id"] in story_rows:
            run.sentences.setdefault(r["item_id"], {})[r["sid"]] = (r["label"], r.get("rationale", ""))
        elif "sid" not in r and r["item_id"] in answer_rows:
            run.answers[r["item_id"]] = (r["label"], r.get("rationale", ""))
    claims = path.with_name(path.stem + "_claims.jsonl")
    if claims.exists():
        run.claims = {
            r["item_id"]: r["claims"]
            for r in read_jsonl([claims])
            if r.get("model") == model and r["item_id"] in story_rows
        }
    meta = path.with_suffix(".json")
    if meta.exists():
        m = json.loads(meta.read_text())
        rates = m.get("rates", {}).get(model, {})
        n = (rates.get("stories") or 0) + (rates.get("answers") or 0)
        if n:
            run.cost_usd = m.get("cost_usd", {}).get(model, 0.0) * (len(run.sentences) + len(run.answers)) / n
    return run


def report_calibration(
    runs: list[JudgeRun],
    cal: dict[str, Any],
    rec: dict[str, Any],
    disagreements: str = "eval/labels/final/judge_disagreements.md",
) -> str:
    a, b = cal["judges"]
    n_ans = cal["answer4"].get("n", 0)
    sent = sum(len(v) for v in runs[0].sentences.values())
    lines = [
        "# Grounding judges: two-judge calibration (generated by `eval/analysis/select_judge.py`)",
        "",
        f"Judges: `{a}` and `{b}` (different families from each other and from the agent's Anthropic "
        f"models). Prompt `faithfulness_story` v{jspecs.FAITHFULNESS_STORY.prompt.version}. Batch: "
        f"{cal['story_items']} brief stories ({sent} sentences) and {n_ans} voice answers of "
        "`eval/labels/final/items_*.jsonl`.",
        "",
        "## Inter-judge agreement",
        "",
        "| Unit | n | agreement (4 labels) | κ (4 labels) | agreement (collapsed) | κ (collapsed) |",
        "|---|---|---|---|---|---|",
        f"| Story sentences ({cal['story_items']} stories) | {cal['story4'].get('n', 0)} | "
        f"{_f(cal['story4'].get('accuracy'))} | {_f(cal['story4'].get('kappa'))} | "
        f"{_f(cal['story2'].get('accuracy'))} | {_f(cal['story2'].get('kappa'))} |",
        f"| Answers | {cal['answer4'].get('n', 0)} | {_f(cal['answer4'].get('accuracy'))} | "
        f"{_f(cal['answer4'].get('kappa'))} | {_f(cal['answer2'].get('accuracy'))} | "
        f"{_f(cal['answer2'].get('kappa'))} |",
        "",
        "Collapsed: sentences supported (supported, no_claim) vs not (partial, unsupported); answers "
        "correct_supported vs the rest.",
        "",
        "## Each judge's rates",
        "",
        "| Judge | sentences | supported | no claim | partial | unsupported | stories with any not "
        "supported | stories with any unsupported | answers correct_supported | cost (USD) |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in runs:
        jr = judge_rates(r)
        sh, ah = jr["sentence_share"], jr["answer_share"]
        lines.append(
            f"| `{r.model}` | {jr['sentences']} | {_f(sh.get('supported'))} | {_f(sh.get('no_claim'))} | "
            f"{_f(sh.get('partial'))} | {_f(sh.get('unsupported'))} | {_f(jr['story_any_not_supported'])} | "
            f"{_f(jr['story_any_unsupported'])} | {_f(ah.get('correct_supported'))} | {r.cost_usd:.4f} |"
        )
    lines += ["", "Confusion (A -> B):", f"- stories: {cal['confusion_story'] or '—'}"]
    lines += [f"- answers: {cal['confusion_answer'] or '—'}", ""]
    lines += [
        "## Recommendation",
        "",
        f"Rule: inter-judge κ (collapsed) ≥ {KAPPA_OK} → grade with the "
        "cheaper judge and report κ; otherwise grade with both and report both.",
        "",
    ]
    for task, role in (
        ("story", "T2 story judge (`judge.faithfulness_story`)"),
        ("answer", "T3 answer judge (`judge.qa`)"),
    ):
        x = rec[task]
        if x["kappa"] is None:
            lines.append(f"- {role}: not judged in this run")
            continue
        verdict = "κ acceptable" if x["ok"] else "κ below threshold"
        lines.append(
            f"- **{role}: {' + '.join(f'`{m}`' for m in x['use'])}** ({verdict}, κ = {_f(x['kappa'])})"
        )
    lines += ["", f"Disagreements with both rationales: `{disagreements}`."]
    for r in runs:
        if r.errors:
            lines.append(f"- `{r.model}` errors ({len(r.errors)}): {'; '.join(r.errors)[:500]}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.analysis.select_judge")
    ap.add_argument("--labels", type=Path, default=FINAL / "labels_kate.jsonl", help="optional")
    ap.add_argument("--items-story", type=Path, default=FINAL / "items_story.jsonl")
    ap.add_argument("--items-answer", type=Path, default=FINAL / "items_answer.jsonl")
    ap.add_argument("--judges", "--candidates", nargs="+", default=JUDGES)
    ap.add_argument("--margin", type=float, default=0.05, help="human path: κ margin")
    ap.add_argument("--concurrency", type=int, default=6)
    ap.add_argument("--ledger-dir", type=Path, default=Path("eval/runs/select_judge"))
    ap.add_argument("--out", type=Path, help="markdown report (per-item rows go next to it as .jsonl)")
    ap.add_argument("--disagreements", type=Path, default=FINAL / "judge_disagreements.md")
    ap.add_argument("--dry-run", action="store_true", help="print n and estimated cost; no model calls")
    ap.add_argument("--only", choices=["story", "answer"], help="judge only story or only answer items")
    ap.add_argument("--story-ids", type=Path, help="file with one story item_id per line (a subset)")
    ap.add_argument(
        "--reuse",
        action="append",
        default=[],
        metavar="MODEL=JSONL",
        help="take MODEL's verdicts from an earlier calibration .jsonl instead of calling it (no spend)",
    )
    ap.add_argument(
        "--reasoning-effort",
        action="append",
        default=[],
        metavar="MODEL=EFFORT",
        help="OpenRouter reasoning effort for MODEL (default: judge_runs.JUDGE_PARAMS)",
    )
    a = ap.parse_args(argv)
    story_rows = {r["item_id"]: r for r in read_jsonl([a.items_story])} if a.items_story.exists() else {}
    answer_rows = {r["item_id"]: r for r in read_jsonl([a.items_answer])} if a.items_answer.exists() else {}
    if a.story_ids:
        keep = {x.strip() for x in a.story_ids.read_text().splitlines() if x.strip()}
        story_rows = {k: v for k, v in story_rows.items() if k in keep}
    if a.only == "story":
        answer_rows = {}
    elif a.only == "answer":
        story_rows = {}
    stories, answers = story_items(story_rows.values()), answer_items(answer_rows.values())
    labels = load_labels(read_jsonl([a.labels]), stories, answers) if a.labels.exists() else None
    for p in labels.problems if labels else []:
        print(f"warning: {p}")
    if a.dry_run:
        est = estimate(stories, answers, None, a.judges)
        print(json.dumps(est, indent=1))
        print(
            f"n: {est['story_items']} stories ({est['story_sentences']} sentences), "
            f"{est['answer_items']} answers; "
            f"estimated cost ${est['total_usd']:.2f} for {len(a.judges)} judges"
        )
        if labels:
            hl = estimate(stories, answers, labels, a.judges)
            print(
                f"labels: {hl['story_items']} stories ({hl['story_sentences']} sentences), "
                f"{hl['answer_items']} answers labelled"
            )
        return 0 if est["story_items"] + est["answer_items"] else 1

    from app.config.env_file import load_env_file
    from eval.analysis.judge_runs import assert_not_agent_family, judge_client

    load_env_file()
    for model in a.judges:
        assert_not_agent_family(model)
    reuse = dict(x.split("=", 1) for x in a.reuse)
    effort = dict(x.split("=", 1) for x in a.reasoning_effort)
    runs = []
    for model in a.judges:
        if model in reuse:
            runs.append(load_run(Path(reuse[model]), model, story_rows, answer_rows))
            continue
        ledger_dir = a.ledger_dir / model.replace("/", "_")
        ledger = ledger_dir / "judge_ledger.jsonl"
        before = ledger.read_text().count("\n") if ledger.exists() else 0
        params = {"reasoning": {"effort": effort[model]}} if model in effort else None
        # measured cost, no cache hits
        client = judge_client(model, ledger_dir=ledger_dir, cache=False, params=params)
        try:
            r = asyncio.run(
                run_judge_model(
                    client,
                    model,
                    stories,
                    answers,
                    sources_answer=labels.sources_answer if labels else None,
                    concurrency=a.concurrency,
                )
            )
        except Exception as e:  # noqa: BLE001 - report the judge as failed, keep the others
            r = JudgeRun(model=model, errors=[f"{type(e).__name__}: {e}"])
        if ledger.exists():
            rows = [json.loads(x) for x in ledger.read_text().splitlines()[before:] if x]
            r.cost_usd = sum(float(x.get("cost_usd") or 0) for x in rows)
        runs.append(r)
    parts = []
    if len(runs) >= 2:
        cal = inter_judge(runs[0], runs[1])
        rec = recommend_calibration(cal, runs[:2])
        parts.append(report_calibration(runs[:2], cal, rec, str(a.disagreements)))
        a.disagreements.parent.mkdir(parents=True, exist_ok=True)
        a.disagreements.write_text(disagreements_md(runs[0], runs[1], story_rows, answer_rows))
    if labels:
        results = [compare_with_labels(r, labels) for r in runs]
        parts.append("# Agreement with Kate's labels (optional)\n\n" + report(results, a.margin))
    md = "\n\n".join(parts)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(md + "\n")
        rows = [
            {"model": r.model, "item_id": iid, "sid": sid, "label": v[0], "rationale": v[1]}
            for r in runs
            for iid, sents in r.sentences.items()
            for sid, v in sents.items()
        ] + [
            {"model": r.model, "item_id": iid, "label": v[0], "rationale": v[1]}
            for r in runs
            for iid, v in r.answers.items()
        ]
        a.out.with_suffix(".jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
        claims = [
            {"model": r.model, "item_id": iid, "claims": cs} for r in runs for iid, cs in r.claims.items()
        ]
        a.out.with_name(a.out.stem + "_claims.jsonl").write_text(
            "".join(json.dumps(x) + "\n" for x in claims)
        )
        if len(runs) >= 2:
            a.out.with_suffix(".json").write_text(
                json.dumps(
                    {
                        "calibration": cal,
                        "recommendation": rec,
                        "rates": {r.model: judge_rates(r) for r in runs},
                        "cost_usd": {r.model: r.cost_usd for r in runs},
                    },
                    indent=1,
                )
            )
    print(md)
    return 0 if any(r.sentences or r.answers for r in runs) else 1


if __name__ == "__main__":
    raise SystemExit(main())
