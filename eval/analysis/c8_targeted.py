"""C8 effect measured on the stories C8 changed (T2), not on a random sample.

    python -m eval.analysis.c8_targeted --run final-full --models openai/gpt-6.2-sol google/gemini-4-hydrogen

A random story sample is mostly stories C8 left unchanged (identical before and after), so its paired
difference sits near zero by construction. Here every slot that entered C8 is classified:

- unchanged: the final story is the pre-C8 draft (same sentences and passages); its difference is 0
  exactly, no judge call needed;
- changed: C8 repaired, lengthened or replaced it; both versions are judged;
- dropped: no final story (the draft was never spoken); the pre-C8 draft is judged and counted, and it
  is left out of the paired differences.

Reported per judge: the conditional effect (final − pre among changed slots) and the population effect
(the same differences with every unchanged slot contributing 0, over all spoken slots), both with
bootstrap CIs over slots. Writes `<run>/judged/c8_targeted[.<judge slug>].json`. Judge calls share the
T2 cache (eval/runs/judge_cache.sqlite), so stories already judged for T2 cost nothing.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections import Counter
from pathlib import Path
from typing import Any

from eval.analysis import judge_runs as jr
from eval.runner.traces import RUNS_DIR, load_day_records

METRICS = ("unsupported", "any_unsupported", "any_not_supported")


def classify(slot: jr.Slot, rec: Any) -> str:
    if slot.final_ref is None:
        return "dropped"
    if slot.final_ref == slot.ref and jr.same_story(jr.pre_input(rec, slot.ref), jr.final_input(rec, slot.ref)):
        return "unchanged"
    return "changed"


def effects(rows: list[dict[str, Any]], n_unchanged: int) -> dict[str, Any]:
    """rows: changed slots with `pre` and `final` story values. Conditional = mean over changed slots;
    population = the same differences plus n_unchanged zeros."""
    out: dict[str, Any] = {}
    for m in METRICS:
        d = [r["final"][m] - r["pre"][m] for r in rows if r["pre"] and r["final"]]
        out[m] = {
            "conditional": jr.bootstrap_mean(d),
            "population": jr.bootstrap_mean(d + [0.0] * n_unchanged),
        }
    pre_any = [r["pre"]["any_unsupported"] for r in rows if r["pre"]]
    fin_any = [r["final"]["any_unsupported"] for r in rows if r["final"]]
    out["changed_pre_any_unsupported"] = jr.bootstrap_mean(pre_any)["mean"]
    out["changed_final_any_unsupported"] = jr.bootstrap_mean(fin_any)["mean"]
    return out


async def run(run_id: str, model: str, runs_dir: Path, concurrency: int, suffix: str) -> dict[str, Any]:
    recs = load_day_records(runs_dir, run_id)
    slots = [s for _, rec in sorted(recs.items()) for s in jr.slots_for(rec, True)]
    kind = {s.key: classify(s, recs[(s.profile, s.day)]) for s in slots}
    changed = [s for s in slots if kind[s.key] == "changed"]
    dropped = [s for s in slots if kind[s.key] == "dropped"]
    pre_items = [
        (f"{s.brief_id}:{s.ref}", jr.pre_input(recs[(s.profile, s.day)], s.ref)) for s in [*changed, *dropped]
    ]
    fin_items = [(f"{s.brief_id}:{s.final_ref}", jr.final_input(recs[(s.profile, s.day)], s.final_ref)) for s in changed]
    client = jr.judge_client(model)
    pre_owner = {i: (i.split(":")[0], i.split(":", 1)[1]) for i, _ in pre_items}
    fin_owner = {i: (i.split(":")[0], i.split(":", 1)[1]) for i, _ in fin_items}
    pre, _ = await jr._grade(client, pre_items, pre_owner, concurrency)
    fin, _ = await jr._grade(client, fin_items, fin_owner, concurrency)
    pre_ps = pre.model_dump(mode="json")["per_story"]
    fin_ps = fin.model_dump(mode="json")["per_story"]
    rows = [
        {
            "slot": s.key,
            "c8_status": s.c8_status,
            "final_ref": s.final_ref,
            "pre": jr._story_values(pre_ps, f"{s.brief_id}:{s.ref}"),
            "final": jr._story_values(fin_ps, f"{s.brief_id}:{s.final_ref}"),
        }
        for s in changed
    ]
    drop_rows = [
        {"slot": s.key, "c8_status": s.c8_status, "pre": jr._story_values(pre_ps, f"{s.brief_id}:{s.ref}")}
        for s in dropped
    ]
    n_unchanged = sum(v == "unchanged" for v in kind.values())
    out = {
        "run_id": run_id,
        "judge_model": model,
        "slots": len(slots),
        "classes": dict(Counter(kind.values())),
        "c8_status_of_changed": dict(Counter(s.c8_status for s in changed)),
        "effects": effects(rows, n_unchanged),
        "changed": rows,
        "dropped": drop_rows,
    }
    p = runs_dir / run_id / "judged" / f"c8_targeted{suffix}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, indent=1))
    return out


def _f(b: dict[str, Any]) -> str:
    return "—" if b["mean"] is None else f"{b['mean']:+.3f} [{b['lo']:+.3f}, {b['hi']:+.3f}] (n {b['n']})"


def table(results: list[dict[str, Any]]) -> str:
    r0 = results[0]
    lines = [
        f"# C8 effect on the stories it changed (`{r0['run_id']}`)",
        "",
        "Generated by `eval/analysis/c8_targeted.py`. Every story slot that entered the claim check C8: "
        f"{r0['slots']} slots, classes {r0['classes']}; changed by status {r0['c8_status_of_changed']}. "
        "Unchanged slots have identical text before and after (difference 0). Dropped slots were never "
        "spoken and are left out of the differences. CIs: bootstrap over slots.",
        "",
        "| Judge | Changed: any unsupported, pre → final | Conditional Δ any unsupported | "
        "Population Δ any unsupported | Conditional Δ unsupported claims/story | Population Δ unsupported claims/story |",
        "|---|---|---|---|---|---|",
    ]
    for r in results:
        e = r["effects"]
        lines.append(
            f"| `{r['judge_model']}` | {e['changed_pre_any_unsupported']:.3f} → "
            f"{e['changed_final_any_unsupported']:.3f} | {_f(e['any_unsupported']['conditional'])} | "
            f"{_f(e['any_unsupported']['population'])} | {_f(e['unsupported']['conditional'])} | "
            f"{_f(e['unsupported']['population'])} |"
        )
    lines.append("")
    for r in results:
        d = r["dropped"]
        flagged = sum(1 for x in d if x["pre"] and x["pre"]["any_unsupported"])
        lines.append(f"- Dropped by C8 ({r['judge_model']}): {len(d)} drafts, {flagged} with an unsupported claim.")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.analysis.c8_targeted")
    ap.add_argument("--run", default="final-full")
    ap.add_argument("--runs-dir", type=Path, default=RUNS_DIR)
    ap.add_argument("--models", nargs="+", required=True)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--out", type=Path, default=Path("report/tables/t2_c8_targeted.md"))
    a = ap.parse_args(argv)
    results = []
    for i, model in enumerate(a.models):
        jr.assert_not_agent_family(model)
        suffix = "" if i == 0 else "." + model.replace("/", "_")
        results.append(asyncio.run(run(a.run, model, a.runs_dir, a.concurrency, suffix)))
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(table(results))
    print(a.out.read_text())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
