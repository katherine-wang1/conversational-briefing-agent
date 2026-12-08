"""T2 grounding judge over evaluation runs (docs/eval-plan.md T2).

Story-level `faithfulness_story` judge (the narrative brief's sentences can't be judged alone), each
story against its own source pack, on a **stratified random sample** of stories per arm instead of every
story:

- `full` final: the spoken stories of the `full` run;
- `full` pre-C8: the same run's drafts as they entered the claim check (`cos["c8_pre"]`, recorded by
  the harness, `eval/runner/real.py`), so the claim check's effect is measured paired, same passages;
- `b5_naive` final.

Sampling (`--per-arm`, default 60; `--seed`): the unit is a story *slot* of a (persona, day) brief.
Cells (persona, day) are visited round-robin in a seeded order, one random slot each per round, until
the sample is full, so every persona and day gets an equal share (± 1). For a run with pre-C8 records
the slots are the stories that entered C8; the sampled slots are judged twice, pre-C8 and final, where
"final" is what fills that slot in the spoken brief (the same story, repaired or kept, or the reserve
that replaced a dropped one; nothing if it was dropped without replacement). Runs without pre-C8
records (b5, or a run from before the capture) sample their final stories.

    python -m eval.analysis.judge_runs --runs final-full final-b5 [--per-arm 60] [--models M [M2]]

Writes, per run, `<run>/judged/faithfulness_story.json` (final sample) and, when the run has pre-C8
records, `<run>/judged/faithfulness_story_pre_c8.json` and `<run>/judged/c8_effect.json` (paired pre vs
final per slot, by C8 status). Each judged file is the pooled `FaithfulnessGrade` plus `owners`
(brief_id -> [profile, day]), the judge model, and `sample` (n, pool size, seed, slots).
`eval/analysis/compare_arms.py` reads them (`<run>:pre_c8` names the pre-C8 variant). With two
`--models`, the first writes the files above and the second writes `*.<model slug>.json` next to them.
Judge calls are cached by model, prompt and input, so a re-run pays only for what is missing. A pre-C8
draft identical to its final story (C8 kept it unchanged) is not judged again: its final grade is reused
(`sample.reused_from_final` in the pre-C8 file). A smaller --per-arm sample is a subset of a larger one
(same seed), so a pilot's judge calls are reused by the full run through the cache. The judge
model must not be Anthropic (the agent's family) or a Tinker model.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from app.contracts.brief import BriefSentence, SourcePack
from eval.graders import brief as gbrief
from eval.graders.judges import specs as jspecs
from eval.graders.judges.base import JudgeResult, run_many
from eval.runner.traces import RUNS_DIR, DayRecord, load_day_records

JUDGED = "judged/faithfulness_story.json"
JUDGED_PRE = "judged/faithfulness_story_pre_c8.json"
C8_EFFECT = "judged/c8_effect.json"
PER_ARM = 60
SEED = 20261205
# USD per judged story with prompt faithfulness_story v2, measured 2026-12-04
# (eval/labels/final/judge_calibration_v2.md, 30 stories, sol; judge_calibration_v2b.md, 23 stories,
# gemini-4-hydrogen at reasoning effort medium, JUDGE_PARAMS). With v1 and gemini's default effort the
# figures were sol 0.0196 and gemini 0.0416 (~4.9k output tokens a story, 5 of 30 calls hit the cap).
COST_PER_STORY = {"openai/gpt-6.2-sol": 0.0173, "google/gemini-4-hydrogen": 0.0308}
# The T2 judging plan: `full` (final + pre-C8, paired) and `b5_naive` (final): 3 samples per judge.
T2_SAMPLES = 3


def estimate_judging(models: list[str], per_arm: int = PER_ARM, samples: int = T2_SAMPLES) -> float:
    """Projected T2 judge spend (USD) for `samples` story samples of `per_arm` per judge model."""
    return sum(COST_PER_STORY.get(m, max(COST_PER_STORY.values())) * per_arm * samples for m in models)


# Extra request fields per judge model bound by name (OpenRouter `reasoning`). gemini-4-hydrogen at its
# default effort wrote ~4.9k output tokens a story and 5 of 30 story calls (and 5 of 15 answer calls, 2
# of them failed) hit the output cap in the first calibration (2026-12-04). At medium effort: no call
# near the cap (max 4.4k of 6k) and it agrees 0.98 with low effort, but catches two rule-covered errors
# low missed (eval/labels/final/judge_disagreement_analysis.md). Judge-only setting: changing it means
# regrading.
JUDGE_PARAMS: dict[str, dict[str, Any]] = {"google/gemini-4-hydrogen": {"reasoning": {"effort": "medium"}}}


def judge_client(
    model: str | None = None,
    ledger_dir: Path | None = None,
    *,
    cache: bool = True,
    params: dict[str, Any] | None = None,
) -> Any:
    """The judge's ModelClient: the router (role from config/models.yaml), or bound to `model` on
    OpenRouter (with `params`, default `JUDGE_PARAMS[model]`). Calls go to `<ledger_dir>/judge_ledger.jsonl`
    and an on-disk call cache."""
    from app.config.loader import ModelRole
    from app.llm.cache import CallCache
    from app.llm.factory import get_client
    from app.llm.router import BoundModelClient

    ledger_dir = Path(ledger_dir or os.environ.get("EVAL_LEDGER_DIR") or RUNS_DIR)
    ledger_dir.mkdir(parents=True, exist_ok=True)
    router = get_client(ledger_path=str(ledger_dir / "judge_ledger.jsonl"))
    if router is None:
        raise SystemExit("OPENROUTER_API_KEY not set")
    router.cache = CallCache(str(RUNS_DIR / "judge_cache.sqlite")) if cache else None
    if model:
        return BoundModelClient(
            router,
            ModelRole(
                provider="openrouter",
                model=model,
                params=JUDGE_PARAMS.get(model, {}) if params is None else params,
            ),
        )
    return router


def assert_not_agent_family(model: str) -> None:
    """Judges must not share the agent's model family (writer/repair Sonnet, claim check Haiku), and
    must not be a Tinker (self-trained) model."""
    low = model.lower()
    if low.startswith("anthropic/") or "claude" in low:
        raise SystemExit(f"judge model {model!r} is Anthropic, like the agent (no self-grading)")
    if low.startswith("tinker") or "tinker:" in low or "inkling" in low:
        raise SystemExit(f"judge model {model!r} is a Tinker model; judges are third-party models")


def resolved_judge_model(model: str | None) -> str:
    from app.config import loader

    if model:
        return model
    r = loader.models().for_role("judge.faithfulness_story")
    if r.provider != "openrouter":
        raise SystemExit(f"judge.faithfulness_story is on {r.provider}; the evaluation judges on OpenRouter")
    return r.model


# ---- story slots and sampling ---------------------------------------------------------------------


@dataclass
class Slot:
    profile: str
    day: date
    ref: str  # the story that entered C8 (pre-C8 runs) or the final story
    brief_id: str
    final_ref: str | None  # what fills the slot in the spoken brief (None: dropped, no replacement)
    c8_status: str | None = None

    @property
    def key(self) -> str:
        return f"{self.profile}|{self.day.isoformat()}|{self.ref}"


def _pack_index(packs: list[SourcePack]) -> dict[str, SourcePack]:
    out: dict[str, SourcePack] = {}
    for pk in packs:
        if pk.story_ref in out:  # merge duplicates as story_faithfulness_inputs does
            seen = {p.passage_id for p in out[pk.story_ref].passages}
            extra = [p for p in pk.passages if p.passage_id not in seen]
            out[pk.story_ref] = out[pk.story_ref].model_copy(
                update={"passages": [*out[pk.story_ref].passages, *extra]}
            )
        else:
            out[pk.story_ref] = pk
    return out


def has_pre_c8(rec: DayRecord) -> bool:
    pre = (rec.cos or {}).get("c8_pre") or {}
    return bool(pre.get("stories"))


def slots_for(rec: DayRecord, use_pre: bool) -> list[Slot]:
    final_refs = list(jspecs.story_sentences(rec.brief))
    bid = rec.brief.brief_id
    if not use_pre:
        return [Slot(rec.profile_id, rec.day, r, bid, r) for r in final_refs]
    pre = rec.cos["c8_pre"]
    c8 = (rec.cos or {}).get("c8") or {}
    status = {r: (v or {}).get("status") for r, v in (c8.get("stories") or {}).items()}
    replaced = c8.get("replaced") or {}
    out = []
    for r in pre.get("order") or list(pre["stories"]):
        if not (pre["stories"].get(r) or {}).get("sentences"):
            continue
        fin = r if r in final_refs else replaced.get(r) if replaced.get(r) in final_refs else None
        out.append(Slot(rec.profile_id, rec.day, r, bid, fin, status.get(r)))
    return out


def sample_slots(slots: list[Slot], n: int, seed: int = SEED) -> list[Slot]:
    """Stratified by (persona, day): seeded round-robin over cells, one random slot per cell per round."""
    cells: dict[tuple[str, date], list[Slot]] = defaultdict(list)
    for s in slots:
        cells[(s.profile, s.day)].append(s)
    rng = random.Random(seed)
    order = sorted(cells)
    rng.shuffle(order)
    pools = {c: rng.sample(sorted(cells[c], key=lambda s: s.ref), len(cells[c])) for c in order}
    out: list[Slot] = []
    while len(out) < n and any(pools.values()):
        for c in order:
            if pools[c] and len(out) < n:
                out.append(pools[c].pop())
    return sorted(out, key=lambda s: (s.profile, s.day, s.ref))


def final_input(rec: DayRecord, ref: str) -> jspecs.StoryFaithfulnessInput:
    ss = jspecs.story_sentences(rec.brief)[ref]
    return jspecs.story_faithfulness_input(ss, _pack_index(rec.packs).get(ref))


def pre_input(rec: DayRecord, ref: str) -> jspecs.StoryFaithfulnessInput:
    st = rec.cos["c8_pre"]["stories"][ref]
    ss = [BriefSentence(sid=x["sid"], text=x["text"], story_ref=ref, kind="story") for x in st["sentences"]]
    pack = SourcePack.model_validate(st["pack"]) if st.get("pack") else None
    return jspecs.story_faithfulness_input(ss, pack)


def plan(
    recs: dict[tuple[str, date], DayRecord], per_arm: int, seed: int = SEED
) -> tuple[list[Slot], bool, int]:
    """(sampled slots, whether the run is judged pre- and post-C8, pool size)."""
    use_pre = bool(recs) and all(has_pre_c8(r) for r in recs.values())
    pool = [s for _, rec in sorted(recs.items()) for s in slots_for(rec, use_pre)]
    return sample_slots(pool, per_arm, seed), use_pre, len(pool)


# ---- judging ----------------------------------------------------------------------------------------


async def _grade(
    client: Any,
    items: list[tuple[str, Any]],
    owners: dict[str, tuple[str, str]],
    concurrency: int,
    reused: list[JudgeResult[Any]] | None = None,
) -> tuple[gbrief.FaithfulnessGrade, list[JudgeResult[Any]]]:
    """Judge `items` and aggregate them with `reused` (results already in hand, not judged again)."""
    results = await run_many(
        client, jspecs.FAITHFULNESS_STORY, items, concurrency=concurrency, cache_namespace="judge-v1"
    )
    results = [*(reused or []), *results]
    brief_ids = sorted({b for b, _ in owners.values()})
    return gbrief._aggregate("story", brief_ids, owners, results), results


def same_story(a: jspecs.StoryFaithfulnessInput, b: jspecs.StoryFaithfulnessInput) -> bool:
    """The judge would see the same story: same sentence texts in order and the same passages. Sentence
    ids are ignored (they only label the sentences)."""
    return [t for _, t in a.sentences] == [t for _, t in b.sentences] and a.passages == b.passages


def reuse_result(
    res: JudgeResult[Any],
    item_id: str,
    src: jspecs.StoryFaithfulnessInput,
    dst: jspecs.StoryFaithfulnessInput,
) -> JudgeResult[Any]:
    """`res` (judged on `src`) as the result for the identical story `dst`; sentence ids mapped by
    position."""
    sid_map = {a: b for (a, _), (b, _) in zip(src.sentences, dst.sentences, strict=True)}
    claims = [c.model_copy(update={"sids": [sid_map.get(x, x) for x in c.sids]}) for c in res.output.claims]
    return res.model_copy(
        update={"item_id": item_id, "output": res.output.model_copy(update={"claims": claims})}
    )


def _story_values(per_story: dict[str, dict[str, Any]], key: str) -> dict[str, float] | None:
    v = per_story.get(key)
    if v is None:
        return None
    return {
        "unsupported": float(v.get("unsupported", 0)),
        "partial": float(v.get("partial", 0)),
        "any_unsupported": float(v.get("unsupported", 0) > 0),
        "any_not_supported": float(v.get("unsupported", 0) + v.get("partial", 0) > 0),
        **({"supported_rate": v["supported_rate"]} if v.get("supported_rate") is not None else {}),
    }


def bootstrap_mean(values: list[float], n: int = 5000, seed: int = 0) -> dict[str, float | int | None]:
    """Mean with a percentile bootstrap 95% CI over stories (sampled units)."""
    if not values:
        return {"mean": None, "lo": None, "hi": None, "n": 0}
    rng = random.Random(seed)
    k = len(values)
    stats = sorted(sum(values[rng.randrange(k)] for _ in range(k)) / k for _ in range(n))
    return {"mean": sum(values) / k, "lo": stats[int(0.025 * n)], "hi": stats[int(0.975 * n) - 1], "n": k}


def rates(per_story: dict[str, dict[str, Any]], keys: list[str]) -> dict[str, Any]:
    vals = [v for k in keys if (v := _story_values(per_story, k))]
    out = {}
    for m in ("unsupported", "partial", "any_unsupported", "any_not_supported", "supported_rate"):
        out[m] = bootstrap_mean([v[m] for v in vals if m in v])
    return out


async def judge_run(
    client: Any,
    run_id: str,
    *,
    runs_dir: Path = RUNS_DIR,
    concurrency: int = 8,
    model: str = "",
    per_arm: int = PER_ARM,
    seed: int = SEED,
    suffix: str = "",
) -> dict[str, Any]:
    recs = load_day_records(runs_dir, run_id)
    if not recs:
        raise FileNotFoundError(f"no traces for {run_id} in {runs_dir}")
    sample, use_pre, pool = plan(recs, per_arm, seed)
    sample_info = {
        "n": len(sample),
        "pool": pool,
        "per_arm": per_arm,
        "seed": seed,
        "unit": "story slot entering C8" if use_pre else "final story",
        "stratified_by": ["persona", "day"],
        "cells": len({(s.profile, s.day) for s in sample}),
        "slots": [s.key for s in sample],
    }
    owners = {rec.brief.brief_id: [pid, d.isoformat()] for (pid, d), rec in sorted(recs.items())}

    def name(rel: str) -> Path:
        p = runs_dir / run_id / rel
        return p.with_name(p.stem + suffix + p.suffix) if suffix else p

    # final stories (what fills each sampled slot)
    fin_items, fin_owner = [], {}
    for s in sample:
        if s.final_ref is None:
            continue
        iid = f"{s.brief_id}:{s.final_ref}"
        fin_items.append((iid, final_input(recs[(s.profile, s.day)], s.final_ref)))
        fin_owner[iid] = (s.brief_id, s.final_ref)
    fin, fin_results = await _grade(client, fin_items, fin_owner, concurrency)
    out = fin.model_dump(mode="json")
    out |= {"run_id": run_id, "variant": "final", "judge_model": model, "owners": owners}
    out["sample"] = sample_info
    out["rates"] = rates(out["per_story"], list(fin_owner))
    p = name(JUDGED)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, indent=1))
    result = {"final": out}
    if not use_pre:
        return result

    # A story C8 left unchanged is the same story before and after: its final grade is reused, so the
    # paired C8 effect compares only stories C8 changed (no judge noise on identical text) and costs less.
    fin_by_id = {r.item_id: r for r in fin_results}
    fin_inputs = dict(fin_items)
    pre_items, pre_owner, reused = [], {}, []
    for s in sample:
        iid = f"{s.brief_id}:{s.ref}"
        x = pre_input(recs[(s.profile, s.day)], s.ref)
        pre_owner[iid] = (s.brief_id, s.ref)
        fid = f"{s.brief_id}:{s.final_ref}" if s.final_ref == s.ref else None
        if fid in fin_by_id and same_story(x, fin_inputs[fid]):
            reused.append(reuse_result(fin_by_id[fid], iid, fin_inputs[fid], x))
        else:
            pre_items.append((iid, x))
    pre, _ = await _grade(client, pre_items, pre_owner, concurrency, reused)
    pout = pre.model_dump(mode="json")
    pout |= {"run_id": run_id, "variant": "pre_c8", "judge_model": model, "owners": owners}
    pout["sample"] = sample_info | {"reused_from_final": len(reused), "judged": len(pre_items)}
    pout["rates"] = rates(pout["per_story"], list(pre_owner))
    name(JUDGED_PRE).write_text(json.dumps(pout, indent=1))
    result["pre_c8"] = pout
    effect = c8_effect(sample, pout["per_story"], out["per_story"])
    effect |= {"run_id": run_id, "judge_model": model}
    name(C8_EFFECT).write_text(json.dumps(effect, indent=1))
    result["c8_effect"] = effect
    return result


def c8_effect(
    sample: list[Slot], pre_story: dict[str, dict[str, Any]], fin_story: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """Paired pre-C8 vs final per sampled slot. Slots dropped without replacement have no final story:
    counted, and left out of the paired differences (their pre-C8 draft was never spoken)."""
    pairs, by_status = [], defaultdict(list)
    for s in sample:
        pv = _story_values(pre_story, f"{s.brief_id}:{s.ref}")
        fv = _story_values(fin_story, f"{s.brief_id}:{s.final_ref}") if s.final_ref else None
        row = {"slot": s.key, "c8_status": s.c8_status, "final_ref": s.final_ref, "pre": pv, "final": fv}
        pairs.append(row)
        by_status[s.c8_status or "unknown"].append(row)
    diff: dict[str, Any] = {}
    for m in ("unsupported", "any_unsupported", "any_not_supported"):
        d = [r["final"][m] - r["pre"][m] for r in pairs if r["pre"] and r["final"]]
        diff[m] = bootstrap_mean(d)
    status = {}
    for st, rows in sorted(by_status.items()):
        status[st] = {
            "n": len(rows),
            "pre_any_unsupported": bootstrap_mean([r["pre"]["any_unsupported"] for r in rows if r["pre"]])[
                "mean"
            ],
            "final_any_unsupported": bootstrap_mean(
                [r["final"]["any_unsupported"] for r in rows if r["final"]]
            )["mean"],
        }
    return {
        "n_slots": len(sample),
        "dropped_without_replacement": sum(1 for s in sample if s.final_ref is None),
        "replaced_by_reserve": sum(1 for s in sample if s.final_ref and s.final_ref != s.ref),
        "final_minus_pre": diff,
        "by_status": status,
        "pairs": pairs,
    }


def ledger_spend(path: Path, offset: int = 0) -> dict[str, dict[str, float]]:
    """{model: {"usd", "calls"}} from the judge ledger's lines after byte `offset` (cache hits cost 0)."""
    out: dict[str, dict[str, float]] = defaultdict(lambda: {"usd": 0.0, "calls": 0.0})
    if not path.exists():
        return {}
    with path.open("rb") as f:
        f.seek(offset)
        for line in f.read().decode("utf-8", "replace").splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            m = out[str(r.get("model") or "?")]
            m["usd"] += float(r.get("cost_usd") or 0)
            m["calls"] += r.get("kind") != "cache_hit"
    return dict(out)


def projection(spend: dict[str, dict[str, float]], pilot: int, targets: list[int]) -> str:
    """Measured pilot spend and its linear projection to larger --per-arm samples (a pilot is a subset of
    them, stratified the same way, so its stories are representative and its calls are reused)."""
    usd = sum(v["usd"] for v in spend.values())
    lines = [f"T2 pilot: {pilot} stories per arm, measured ${usd:.2f}"]
    lines += [f"   {m}: ${v['usd']:.2f} over {int(v['calls'])} calls" for m, v in sorted(spend.items())]
    for n in targets:
        lines.append(
            f"   projected at --per-arm {n}: ${usd * n / pilot:.2f} in all "
            f"(${usd * (n - pilot) / pilot:.2f} still to spend)"
        )
    if usd == 0:
        lines.append(
            "   (nothing spent: the pilot's calls were cached already; the projection is not meaningful)"
        )
    return "\n".join(lines)


def _fmt(r: dict[str, Any]) -> str:
    if r.get("mean") is None:
        return "—"
    return f"{r['mean']:.3f} [{r['lo']:.3f}, {r['hi']:.3f}]"


def main(argv: list[str] | None = None) -> int:
    from app.config.env_file import load_env_file

    load_env_file()
    ap = argparse.ArgumentParser(prog="python -m eval.analysis.judge_runs")
    ap.add_argument("--runs", nargs="+", required=True)
    ap.add_argument("--runs-dir", type=Path, default=RUNS_DIR)
    ap.add_argument(
        "--models",
        "--model",
        nargs="+",
        default=None,
        help="judge model(s) on OpenRouter (default: the judge.faithfulness_story role); a second model "
        "writes *.<slug>.json next to the first's files",
    )
    ap.add_argument("--per-arm", type=int, default=PER_ARM, help="stories sampled per arm (slots)")
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--dry-run", action="store_true", help="print the sample sizes; no model calls")
    ap.add_argument(
        "--project-to",
        type=int,
        nargs="+",
        default=None,
        help="pilot mode: after judging, print the measured spend and project it to these --per-arm sizes",
    )
    a = ap.parse_args(argv)
    if a.dry_run:
        models = a.models or [resolved_judge_model(None)]
        print(
            f"T2 plan: {T2_SAMPLES} samples x {a.per_arm} stories x {len(models)} judge(s) "
            f"≈ ${estimate_judging(models, a.per_arm):.2f} ({', '.join(models)})"
        )
        for r in a.runs:
            if not (a.runs_dir / r / "traces").exists():
                print(f"{r}: not run yet")
                continue
            recs = load_day_records(a.runs_dir, r)
            sample, use_pre, pool = plan(recs, a.per_arm, a.seed)
            calls = len(sample) * (2 if use_pre else 1)
            print(
                f"{r}: pool {pool}, sample {len(sample)}, pre-C8 {'yes' if use_pre else 'no'}, {calls} calls"
            )
        return 0
    models = a.models or [resolved_judge_model(None)]
    ledger = Path(os.environ.get("EVAL_LEDGER_DIR") or RUNS_DIR) / "judge_ledger.jsonl"
    offset = ledger.stat().st_size if ledger.exists() else 0
    failed = 0
    for i, model in enumerate(models):
        assert_not_agent_family(model)
        suffix = "" if i == 0 else "." + model.replace("/", "_")
        for r in a.runs:
            # A fresh client per asyncio.run: an httpx pool from a closed loop crashes on reuse
            # ("Event loop is closed" on the second run, 2026-12-08).
            client = judge_client(model if a.models else None)
            res = asyncio.run(
                judge_run(
                    client,
                    r,
                    runs_dir=a.runs_dir,
                    concurrency=a.concurrency,
                    model=model,
                    per_arm=a.per_arm,
                    seed=a.seed,
                    suffix=suffix,
                )
            )
            for variant, out in res.items():
                if variant == "c8_effect":
                    d = out["final_minus_pre"]
                    print(
                        f"{r} C8 effect ({model}): final − pre, unsupported claims/story "
                        f"{_fmt(d['unsupported'])}, stories with any unsupported {_fmt(d['any_unsupported'])}"
                        f"; {out['dropped_without_replacement']} dropped, "
                        f"{out['replaced_by_reserve']} replaced"
                    )
                    continue
                rt = out["rates"]
                print(
                    f"{r} [{variant}] {out['sample']['n']} of {out['sample']['pool']} slots "
                    f"judged by {model}: "
                    f"unsupported/story {_fmt(rt['unsupported'])}, any unsupported "
                    f"{_fmt(rt['any_unsupported'])}, supported rate {_fmt(rt['supported_rate'])}"
                )
                failed += len(out["per_story"]) == 0
    if a.project_to:
        print(projection(ledger_spend(ledger, offset), a.per_arm, a.project_to))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
