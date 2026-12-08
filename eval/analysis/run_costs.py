"""Spend per evaluation run from the JSONL ledgers (agent, simulator, judge).

    python -m eval.analysis.run_costs --ledger-dir eval/runs --runs final-full final-b1 \
        --out report/tables/cost.md

Rows are attributed by `run_id`: a run's own calls (onboarding, chief of staff, voice turns, memory,
simulator) carry its run id; the shared newsroom and story notes carry `<run>-digests[-<beat>]`; judge
calls carry `judge` and are reported as one line (they are shared across runs).
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

LEDGERS = ("agent_ledger.jsonl", "sim_ledger.jsonl", "judge_ledger.jsonl")


def costs(ledger_dir: Path, runs: list[str]) -> dict[str, dict[str, float]]:
    """{row label: {ledger: USD}} for each run, its digests, and the judge."""
    out: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for name in LEDGERS:
        p = ledger_dir / name
        if not p.exists():
            continue
        for line in p.read_text().splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            rid = str(r.get("run_id") or "")
            usd = float(r.get("cost_usd") or 0)
            if rid == "judge" or name == "judge_ledger.jsonl":
                out["judges"][name] += usd
                continue
            for run in runs:
                if rid == run:
                    out[run][name] += usd
                    break
                if rid.startswith(f"{run}-digests"):
                    out[f"{run}-digests (newsroom + notes)"][name] += usd
                    break
    return out


def table(c: dict[str, dict[str, float]]) -> str:
    lines = ["| Run | Agent | Simulator | Judge | Total (USD) |", "|---|---|---|---|---|"]
    total = 0.0
    for label, by in c.items():
        t = sum(by.values())
        total += t
        lines.append(
            f"| `{label}` | {by.get('agent_ledger.jsonl', 0):.3f} | {by.get('sim_ledger.jsonl', 0):.3f} "
            f"| {by.get('judge_ledger.jsonl', 0):.3f} | {t:.3f} |"
        )
    lines.append(f"| **all** | | | | **{total:.3f}** |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.analysis.run_costs")
    ap.add_argument("--ledger-dir", type=Path, default=Path("eval/runs"))
    ap.add_argument("--runs", nargs="+", required=True)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    md = table(costs(a.ledger_dir, a.runs))
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(md + "\n")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
