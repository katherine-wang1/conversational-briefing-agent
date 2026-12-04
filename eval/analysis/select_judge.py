"""Choose the T2/T3 judge model from Kate's labels (docs/eval-plan.md T2, F-4 / F-9).

Runs each candidate judge model (OpenRouter; never the agent's Anthropic family) on the items Kate
labelled, compares it with her labels, and recommends the cheapest candidate whose Cohen's kappa is
within `--margin` (0.05) of the best one's.

    python -m eval.analysis.select_judge --dry-run       # n labelled items and estimated cost, no calls
    python -m eval.analysis.select_judge --out eval/labels/final/judge_selection.md

Defaults: items `eval/labels/final/items_story.jsonl` / `items_answer.jsonl`, labels
`eval/labels/final/labels_kate.jsonl`, candidates `openai/gpt-6.2-sol openai/gpt-6.1-terra`.

## Inputs

**Items**: exactly the files `eval/labels/final/build_items.py` writes (schema in
`eval/labels/final/README.md`). Story items: `item_id`, `display_order`, `sentences` `[{sid, text}]`,
`passages` `[{passage_id, source, kind, text}]`. Answer items: `item_id`, `display_order`, `context`
`[{role, text}]`, `question`, `answer`, `passages` `[{passage_id, source, kind, text, cited}]`.

**Labels** (`labels_kate.jsonl`): one JSON object per line, each a record of the labelling page's
artifact database (collection `labels`) exactly as the page stores it:

    {"item_id": "story:...", "kind": "story",
     "sentences": {"s002": "supported" | "partial" | "unsupported" | "no_claim", ...}, "note": "", ...}
    {"item_id": "answer:...", "kind": "answer",
     "label": "correct_supported" | "incorrect" | "unsupported" | "abstained",
     "answered": "answered" | "deflected", "sources_answer": "yes" | "no", "note": "", ...}

Rows are joined on `item_id` (if a row has no `item_id`, its db key `s01`…`s30` / `a01`…`a15` is
mapped through the items' `display_order`). A row wrapped by the export (`{"key": .., "value"/"data":
{...}}`) or the page's backup download (`{"exported_at", "labels": [...]}`) is unwrapped. A later row
for the same item wins. Items with no label, and sentences Kate left blank, are skipped; every table
reports its n.

## What is compared (README § Mapping to judge output)

- **Story** (`faithfulness_story`): per sentence, the judge's label is the worst label (unsupported >
  partial > supported) of the claims whose `sids` include it, and `no_claim` when no claim covers it.
  Compared with Kate's per-sentence label: accuracy and kappa over the four labels, and collapsed to
  supported (supported, no_claim) vs not supported (partial, unsupported). Claims with no sids are
  dropped and counted.
- **Answer** (`qa`): the judge's label against Kate's `label` directly (same four labels), accuracy
  and kappa; also correct_supported vs the rest. Judge input as in T3 (`eval/voice_eval/t3.py`): the
  question with the exchange before it, the answer, the item's passages, and `answerability` from
  Kate's `sources_answer` (yes -> answerable, no -> unanswerable; item default when she gave none).
- **Cost**: measured from this run's judge ledger (no call cache, so every candidate pays in full).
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
CANDIDATES = ["openai/gpt-6.2-sol", "openai/gpt-6.1-terra"]
STORY_LABELS = ["no_claim", "supported", "partial", "unsupported"]  # in order of severity
ANSWER_LABELS = ["correct_supported", "incorrect", "unsupported", "abstained"]
_RANK = {lab: i for i, lab in enumerate(STORY_LABELS)}
NOT_SUPPORTED = {"partial", "unsupported"}

# USD per million tokens (input, output), for --dry-run only. gpt-6.2-sol: exact fit of the 2026-12-04
# ledgers (docs/smoke/2026-12-04). gpt-6.1-terra: approximate, from that day's probe (~0.55x sol a story).
PRICES = {"openai/gpt-6.2-sol": (2.5, 10.0), "openai/gpt-6.1-terra": (1.4, 5.5)}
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


async def evaluate(
    client: Any,
    model: str,
    stories: Mapping[str, StoryItem],
    answers: Mapping[str, AnswerItem],
    labels: Labels,
    *,
    concurrency: int = 6,
) -> CandidateResult:
    res = CandidateResult(model=model)
    s_ids, a_ids = labelled(stories, answers, labels)
    ns = f"select-judge:{model}"
    if s_ids:
        out = await _judge_all(
            client,
            jspecs.FAITHFULNESS_STORY,
            [(i, stories[i].input) for i in s_ids],
            ns,
            concurrency,
            res.errors,
        )
        human, judge = {}, {}
        for r in out:
            jl, dropped = sentence_labels(stories[r.item_id].input, r.output)
            res.unattributed_claims += dropped
            for sid, hl in labels.sentences[r.item_id].items():
                if sid in jl:
                    human[f"{r.item_id}|{sid}"] = hl
                    judge[f"{r.item_id}|{sid}"] = jl[sid]
                    res.per_item.append({"item_id": r.item_id, "sid": sid, "kate": hl, "judge": jl[sid]})
        res.story_items = len(out)
        res.story4 = agree(human, judge, STORY_LABELS)
        res.story2 = agree(
            {k: collapse(v) for k, v in human.items()},
            {k: collapse(v) for k, v in judge.items()},
            ["supported", "not_supported"],
        )
        res.confusion_story = _count((human[k], judge[k]) for k in human)
    if a_ids:
        pairs = [(i, answers[i].qa_input(labels.sources_answer.get(i))) for i in a_ids]
        out = await _judge_all(client, jspecs.QA, pairs, ns, concurrency, res.errors)
        human = {r.item_id: labels.answer[r.item_id] for r in out}
        judge = {r.item_id: r.output.label for r in out}
        for r in out:
            res.per_item.append({"item_id": r.item_id, "kate": human[r.item_id], "judge": judge[r.item_id]})
        res.answer_items = len(out)
        res.answer4 = agree(human, judge, ANSWER_LABELS)
        pos = "correct_supported"
        res.answer2 = agree(
            {k: v if v == pos else "other" for k, v in human.items()},
            {k: v if v == pos else "other" for k, v in judge.items()},
            [pos, "other"],
        )
        res.confusion_answer = _count((human[k], judge[k]) for k in human)
    return res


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
    labels: Labels,
    candidates: list[str],
) -> dict[str, Any]:
    """n of labelled items/sentences and estimated cost per candidate (~4 characters a token)."""
    s_ids, a_ids = labelled(stories, answers, labels)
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
        pi, po = PRICES.get(m, PRICES[CANDIDATES[0]])
        cost[m] = round(sum(tin.values()) * pi / 1e6 + sum(tout.values()) * po / 1e6, 4)
    n_sent = sum(len(v) for k, v in labels.sentences.items() if k in stories)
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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.analysis.select_judge")
    ap.add_argument("--labels", type=Path, default=FINAL / "labels_kate.jsonl")
    ap.add_argument("--items-story", type=Path, default=FINAL / "items_story.jsonl")
    ap.add_argument("--items-answer", type=Path, default=FINAL / "items_answer.jsonl")
    ap.add_argument("--candidates", nargs="+", default=CANDIDATES)
    ap.add_argument("--margin", type=float, default=0.05)
    ap.add_argument("--concurrency", type=int, default=6)
    ap.add_argument("--ledger-dir", type=Path, default=Path("eval/runs/select_judge"))
    ap.add_argument("--out", type=Path, help="markdown report (per-item rows go next to it as .jsonl)")
    ap.add_argument("--dry-run", action="store_true", help="print n and estimated cost; no model calls")
    a = ap.parse_args(argv)
    if not a.labels.exists():
        raise SystemExit(f"no labels file {a.labels} (export the page's db rows, one JSON object a line)")
    stories = story_items(read_jsonl([a.items_story])) if a.items_story.exists() else {}
    answers = answer_items(read_jsonl([a.items_answer])) if a.items_answer.exists() else {}
    labels = load_labels(read_jsonl([a.labels]), stories, answers)
    for p in labels.problems:
        print(f"warning: {p}")
    if a.dry_run:
        est = estimate(stories, answers, labels, a.candidates)
        print(json.dumps(est, indent=1))
        print(
            f"n: {est['story_items']} stories ({est['story_sentences']} sentences), "
            f"{est['answer_items']} answers; "
            f"estimated cost ${est['total_usd']:.2f} for {len(a.candidates)} candidates"
        )
        return 0 if est["story_items"] + est["answer_items"] else 1

    from app.config.env_file import load_env_file
    from eval.analysis.judge_runs import assert_not_agent_family, judge_client

    load_env_file()
    results = []
    for model in a.candidates:
        assert_not_agent_family(model)
        ledger_dir = a.ledger_dir / model.replace("/", "_")
        ledger = ledger_dir / "judge_ledger.jsonl"
        before = ledger.read_text().count("\n") if ledger.exists() else 0
        client = judge_client(model, ledger_dir=ledger_dir, cache=False)  # measured cost, no cache hits
        try:
            r = asyncio.run(evaluate(client, model, stories, answers, labels, concurrency=a.concurrency))
        except Exception as e:  # noqa: BLE001 - report the candidate as failed, keep the others
            r = CandidateResult(model=model, errors=[f"{type(e).__name__}: {e}"])
        if ledger.exists():
            rows = [json.loads(x) for x in ledger.read_text().splitlines()[before:] if x]
            r.cost_usd = sum(float(x.get("cost_usd") or 0) for x in rows)
        results.append(r)
    md = report(results, a.margin)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(md + "\n")
        rows = [{"model": r.model, **x} for r in results for x in r.per_item]
        a.out.with_suffix(".jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
    print(md)
    return 0 if any(r.items for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
