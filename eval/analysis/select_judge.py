"""Choose the T2/T3 judge model from Kate's labels (docs/eval-plan.md T2, F-4 / F-9).

Runs each candidate judge model (OpenRouter; never the agent's Anthropic family) on the labelled items,
compares it with Kate's labels, and recommends the cheapest candidate whose Cohen's kappa is within
`--margin` (0.05) of the best one's.

    python -m eval.analysis.select_judge \
        --labels 'eval/labels/final/labels_*.jsonl' \
        --items-story eval/labels/final/items_story.jsonl \
        --items-answer eval/labels/final/items_answer.jsonl \
        --candidates openai/gpt-6.2-sol openai/gpt-6.1-terra \
        --out eval/labels/final/judge_selection.md

Either batch may be left out (`--items-answer` / `--items-story`). Exit 1 if no labelled item matched.

## Inputs (JSONL, one object per line; extra fields are ignored)

**L-story items** (`items_story.jsonl`): one brief story with the passages it had (the
`faithfulness_story` judge's input)::

    {"item_id": "...", "sentences": [["s1", "text"], ...]  # or [{"sid": "s1", "text": "..."}]
     "passages": [{"passage_id": "p1", "source": "reuters.com", "kind": "", "text": "..."}]}

**L-answer items** (`items_answer.jsonl`): one spoken answer with the sources it had (the `qa` judge's
input)::

    {"item_id": "...", "question": "...", "answer": "...",
     "passages": [["p1", "text"], ...]  # or [{"passage_id": "p1", "text": "..."}]
     "answerability": "answerable"}     # optional: answerable | needs_search | unanswerable

**Labels** (`labels_*.jsonl`, glob; a later row for the same item wins)::

    {"item_id": "...", "sentences": {"s1": "supported", "s2": "partial", "s3": "unsupported"}}
    {"item_id": "...", "grounded": "grounded|partly|not", "answered": "answered|deflected"}

Accepted aliases: `sentence_labels` / `labels` for `sentences`; `label` for `grounded`; a `batch`
field ("story" / "answer") is optional. Sentence ids must match the item's sentence ids. Adapt
`load_labels` if the labelling page writes another shape.

## What is compared

- Story: per sentence, the judge's label is the worst label of any claim it attributes to that sentence
  (a sentence with no claim is "supported"). Accuracy and kappa on the three labels, and kappa on
  supported vs not (partial + unsupported).
- Answer: the `qa` judge's label mapped to grounded (correct_supported) / not (incorrect, unsupported)
  and answered / deflected (abstained). Kate's "partly" counts as not grounded. Accuracy and kappa for
  grounded (answered items only) and for answered vs deflected.
- Cost: measured from this run's judge ledger (USD per candidate, and per item).
"""

from __future__ import annotations

import argparse
import asyncio
import glob
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from eval.graders.judges import specs as jspecs
from eval.graders.judges.base import JudgeResult, run_many
from eval.labeling.store import cohen_kappa

CANDIDATES = ["openai/gpt-6.2-sol", "openai/gpt-6.1-terra"]
STORY_LABELS = ["supported", "partial", "unsupported"]
_RANK = {lab: i for i, lab in enumerate(STORY_LABELS)}


# ---- loading -------------------------------------------------------------------------------------


def _jsonl(paths: Iterable[Path]) -> list[dict[str, Any]]:
    out = []
    for p in paths:
        out += [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
    return out


def _pairs(xs: Any, id_key: str) -> list[tuple[str, str]]:
    return [(x[id_key], x["text"]) if isinstance(x, dict) else (x[0], x[1]) for x in xs or []]


def story_items(rows: Iterable[dict]) -> dict[str, jspecs.StoryFaithfulnessInput]:
    out = {}
    for r in rows:
        ps = [
            jspecs.StoryPassage(passage_id=p[0], text=p[1])
            if not isinstance(p, dict)
            else jspecs.StoryPassage(
                passage_id=p["passage_id"],
                source=p.get("source") or "",
                kind=p.get("kind") or "",
                text=p["text"],
            )
            for p in r.get("passages", [])
        ]
        out[r["item_id"]] = jspecs.StoryFaithfulnessInput(
            sentences=_pairs(r["sentences"], "sid"), passages=ps
        )
    return out


def answer_items(rows: Iterable[dict]) -> dict[str, jspecs.QAInput]:
    return {
        r["item_id"]: jspecs.QAInput(
            question=r["question"],
            answer=r["answer"],
            supporting_passages=_pairs(r.get("passages", r.get("supporting_passages")), "passage_id"),
            answerability=r.get("answerability") or "answerable",
        )
        for r in rows
    }


@dataclass
class Labels:
    sentences: dict[str, dict[str, str]] = field(default_factory=dict)  # item -> sid -> label
    grounded: dict[str, str] = field(default_factory=dict)  # item -> grounded | partly | not
    answered: dict[str, str] = field(default_factory=dict)  # item -> answered | deflected


def load_labels(rows: Iterable[dict]) -> Labels:
    lab = Labels()
    for r in rows:
        iid = r["item_id"]
        sents = r.get("sentences") or r.get("sentence_labels") or r.get("labels")
        if isinstance(sents, dict) and r.get("batch", "story") == "story":
            lab.sentences[iid] = {sid: str(v).lower() for sid, v in sents.items() if v}
            continue
        g = r.get("grounded") or r.get("label")
        if g:
            lab.grounded[iid] = str(g).lower()
        if r.get("answered"):
            lab.answered[iid] = str(r["answered"]).lower()
    return lab


# ---- judge outputs -> label space ----------------------------------------------------------------


def sentence_labels(x: jspecs.StoryFaithfulnessInput, out: jspecs.StoryFaithfulnessOutput) -> dict[str, str]:
    """Worst claim label per sentence; sentences no claim names are supported."""
    lab = {sid: "supported" for sid, _ in x.sentences}
    for c in out.claims:
        for sid in c.sids:
            if sid in lab and _RANK[c.label] > _RANK[lab[sid]]:
                lab[sid] = c.label
    return lab


def answer_labels(out: jspecs.QAOutput) -> tuple[str | None, str]:
    """(grounded | not | None when it deflected, answered | deflected)."""
    if out.label == "abstained":
        return None, "deflected"
    return ("grounded" if out.label == "correct_supported" else "not"), "answered"


# ---- agreement -----------------------------------------------------------------------------------


def _agree(human: Mapping[str, str], judge: Mapping[str, str], cats: list[str] | None = None) -> dict:
    keys = sorted(set(human) & set(judge))
    a, b = [human[k] for k in keys], [judge[k] for k in keys]
    return {
        "n": len(keys),
        "accuracy": sum(x == y for x, y in zip(a, b, strict=True)) / len(keys) if keys else None,
        "kappa": cohen_kappa(a, b, categories=cats) if keys else None,
    }


def _binary(m: Mapping[str, str], pos: str) -> dict[str, str]:
    return {k: (pos if v == pos else f"not {pos}") for k, v in m.items()}


@dataclass
class CandidateResult:
    model: str
    cost_usd: float = 0.0
    items: int = 0
    story3: dict = field(default_factory=dict)
    story2: dict = field(default_factory=dict)
    grounded: dict = field(default_factory=dict)
    answered: dict = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


async def evaluate(
    client: Any,
    model: str,
    stories: Mapping[str, jspecs.StoryFaithfulnessInput],
    answers: Mapping[str, jspecs.QAInput],
    labels: Labels,
    *,
    concurrency: int = 6,
) -> CandidateResult:
    res = CandidateResult(model=model)
    s_ids = [i for i in stories if i in labels.sentences]
    a_ids = [i for i in answers if i in labels.grounded or i in labels.answered]
    ns = f"select-judge:{model}"
    if s_ids:
        out: list[JudgeResult] = await run_many(
            client,
            jspecs.FAITHFULNESS_STORY,
            [(i, stories[i]) for i in s_ids],
            concurrency=concurrency,
            cache_namespace=ns,
        )
        human, judge = {}, {}
        for r in out:
            jl = sentence_labels(stories[r.item_id], r.output)
            for sid, hl in labels.sentences[r.item_id].items():
                if sid in jl and hl in _RANK:
                    human[f"{r.item_id}:{sid}"] = hl
                    judge[f"{r.item_id}:{sid}"] = jl[sid]
        res.story3 = _agree(human, judge, STORY_LABELS)
        res.story2 = _agree(_binary(human, "supported"), _binary(judge, "supported"))
    if a_ids:
        out = await run_many(
            client, jspecs.QA, [(i, answers[i]) for i in a_ids], concurrency=concurrency, cache_namespace=ns
        )
        jg, ja = {}, {}
        for r in out:
            g, ans = answer_labels(r.output)
            ja[r.item_id] = ans
            if g is not None:
                jg[r.item_id] = g
        hg = {k: ("grounded" if v == "grounded" else "not") for k, v in labels.grounded.items()}
        hg = {k: v for k, v in hg.items() if labels.answered.get(k, "answered") == "answered"}
        res.grounded = _agree(hg, jg, ["grounded", "not"])
        res.answered = _agree(labels.answered, ja, ["answered", "deflected"])
    res.items = len(s_ids) + len(a_ids)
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


def _f(x: float | None, d: int = 3) -> str:
    return "—" if x is None else f"{x:.{d}f}"


def report(results: list[CandidateResult], margin: float) -> str:
    lines = [
        "# Judge selection (generated by `eval/analysis/select_judge.py`)",
        "",
        "| Candidate | Story: n sentences | acc (3 labels) | κ (3 labels) | κ supported vs not | "
        "Answer: n | κ grounded | κ answered vs deflected | Cost (USD) | USD / item |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        per_item = _f(r.cost_usd / r.items if r.items else None, 5)
        cells = [
            f"`{r.model}`",
            str(r.story3.get("n", 0)),
            _f(r.story3.get("accuracy")),
            _f(r.story3.get("kappa")),
            _f(r.story2.get("kappa")),
            str(r.answered.get("n", 0)),
            _f(r.grounded.get("kappa")),
            _f(r.answered.get("kappa")),
            f"{r.cost_usd:.4f}",
            per_item,
        ]
        lines.append("| " + " | ".join(cells) + " |")
    story = recommend(results, lambda r: r.story3.get("kappa"), margin)
    answer = recommend(results, lambda r: r.grounded.get("kappa"), margin)
    lines += [
        "",
        f"Rule: the cheapest candidate whose κ is within {margin} of the best candidate's.",
        f"- **T2 story judge (`judge.faithfulness_story`): {story or '— (no story labels)'}** (by 3-label κ)",
        f"- **T3 answer judge (`judge.qa`): {answer or '— (no answer labels)'}** (by grounded κ)",
        "",
        "Set the chosen model on the judge roles in `config/models.yaml` (a judge change means regrading,"
        " never rerunning the agent).",
    ]
    for r in results:
        if r.errors:
            lines.append(f"- `{r.model}` errors: {'; '.join(r.errors)[:500]}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    from app.config.env_file import load_env_file
    from eval.analysis.judge_runs import assert_not_agent_family, judge_client

    load_env_file()
    ap = argparse.ArgumentParser(prog="python -m eval.analysis.select_judge")
    ap.add_argument("--labels", required=True, help="labels JSONL file or glob")
    ap.add_argument("--items-story", type=Path)
    ap.add_argument("--items-answer", type=Path)
    ap.add_argument("--candidates", nargs="+", default=CANDIDATES)
    ap.add_argument("--margin", type=float, default=0.05)
    ap.add_argument("--concurrency", type=int, default=6)
    ap.add_argument("--ledger-dir", type=Path, default=Path("eval/runs/select_judge"))
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    label_paths = [Path(p) for p in sorted(glob.glob(a.labels))]
    if not label_paths:
        raise SystemExit(f"no label files match {a.labels}")
    labels = load_labels(_jsonl(label_paths))
    stories = story_items(_jsonl([a.items_story])) if a.items_story else {}
    answers = answer_items(_jsonl([a.items_answer])) if a.items_answer else {}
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
    print(md)
    return 0 if any(r.items for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
