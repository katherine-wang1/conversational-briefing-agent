"""Compare evaluation arms on the same users and days (PR-10, docs/eval-plan.md; TDD §18.4).

For each run (arm) it builds per-unit values from the run's traces with the code graders, then reports
each metric with a cluster-bootstrap CI over users and a paired comparison against a reference arm
(same user and day; user-level sign-flip test). No model calls: LLM-judge metrics are added by
`--judged` files once the judges have run.

    python -m eval.analysis.compare_arms --runs test-full-s1 test-b1-s1 test-b5-s1 --ref test-full-s1 \
        --labels eval/labels/coverage_ai_2026-11-16_2026-11-29.jsonl --out report/tables/arms.md

Units: relevance, length and cost are per (user, day); importance recall, topic entropy and latent
discovery are per user; pre-fetch hit rate and abstention are per question (clustered by user).
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from collections.abc import Mapping
from datetime import date, datetime
from pathlib import Path
from statistics import mean
from typing import Any

from eval.analysis.stats import cluster_bootstrap, paired_comparison
from eval.graders import selection as gsel
from eval.graders.from_run import question_turns, shown_stories
from eval.runner.traces import RUNS_DIR, load_day_records, load_digest
from eval.sim.profile import SimProfile, load_panel
from eval.tasks.hindsight import label_map_from_urls

Units = dict[tuple[str, Any], float]

METRICS: list[tuple[str, str]] = [
    ("relevance", "Relevance to hidden interests (code; 0–1)"),
    ("importance_recall", "Importance recall, d=2 (share of hindsight-important stories briefed)"),
    ("topic_entropy", "Topic entropy per 7-day window (bits)"),
    ("latent_discovery", "Latent interests surfaced (share)"),
    ("length_ok", "Brief length within ±20% of preferred"),
    ("prefetch_hit", "Questions answered without search or bookmark (pre-fetch hit)"),
    ("cost_usd", "Cost per user-day (USD, agent calls)"),
]


def _ledger_costs(ledger: Path, run_id: str) -> dict[str, float]:
    """Agent spend per user for a run (ledger rows whose run_id is the run's, with a user)."""
    out: dict[str, float] = defaultdict(float)
    if not ledger.exists():
        return out
    for line in ledger.read_text().splitlines():
        r = json.loads(line)
        if r.get("run_id") == run_id and r.get("user_id"):
            out[str(r["user_id"])] += float(r.get("cost_usd") or 0)
    return out


def run_units(
    run_id: str,
    profiles: Mapping[str, SimProfile],
    *,
    runs_dir: Path = RUNS_DIR,
    labels: list[dict] | None = None,
    beat: str = "ai",
    ledger: Path | None = None,
) -> dict[str, Units]:
    recs = load_day_records(runs_dir, run_id)
    if not recs:
        raise FileNotFoundError(f"no traces for {run_id} in {runs_dir}")
    man = json.loads((runs_dir / run_id / "manifest.json").read_text())
    dg_run = (man.get("reuse") or {}).get("digests_from") or f"{man['run_id']}-digests"
    imp_first: dict[str, date] = {}
    label_rows = []
    if labels:
        from eval.tasks.hindsight import LabelRow

        label_rows = [LabelRow.model_validate(x) for x in labels]
        imp_first = {r.story_id: r.first_seen.date() for r in label_rows if r.important_cov}
    u: dict[str, Units] = defaultdict(dict)
    shown_all = []
    days_by_user: dict[str, int] = defaultdict(int)
    for (pid, d), rec in sorted(recs.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        dg = load_digest(runs_dir, dg_run, d, beat)
        entries = {e.story_id: e for e in dg.entries} if dg else {}
        urls = {c.story_ref: c.urls for c in rec.candidates}
        urls.update({e.story_id: e.urls for e in entries.values()})
        lmap = label_map_from_urls(urls, label_rows) if label_rows else None
        shown = shown_stories(rec, entries, lmap)
        shown_all += shown
        days_by_user[pid] += 1
        p = profiles[pid]
        if shown:
            u["relevance"][(pid, d)] = mean(gsel.relevance(s, p.interests_at(s.day_index)) for s in shown)
        pref = p.delivery.length_s
        if pref and rec.brief.est_duration_s:
            u["length_ok"][(pid, d)] = float(abs(rec.brief.est_duration_s - pref) / pref <= 0.2)
        for q in question_turns(rec, use_sim_intent=True):
            if q.answerability != "unanswerable":
                hit = q.outcome == "answered" and not ({"search", "quick_search"} & set(q.tools))
                u["prefetch_hit"][(pid, q.qid)] = float(hit)
    users = sorted(days_by_user)
    if imp_first:
        days = sorted({d for _, d in recs})
        rr = gsel.importance_recall(imp_first, shown_all, users, window=(days[0], days[-1]))
        for pid, v in rr.per_user.items():
            u["importance_recall"][(pid, "all")] = v
    start = min(d for _, d in recs)
    cov = gsel.topic_coverage(shown_all, start)
    ent: dict[str, list[float]] = defaultdict(list)
    for w in cov.windows:
        ent[w["user"]].append(w["entropy"])
    for pid, v in ent.items():
        u["topic_entropy"][(pid, "all")] = mean(v)
    lat = gsel.latent_discovery(shown_all, profiles)
    for pid, v in lat.per_user_surfaced_share.items():
        if v is not None:
            u["latent_discovery"][(pid, "all")] = v
    if ledger is not None:
        costs = _ledger_costs(ledger, run_id)
        for (pid, _d), rec in recs.items():
            if rec.user_id in costs and days_by_user[pid]:
                u["cost_usd"][(pid, "all")] = costs[rec.user_id] / days_by_user[pid]
    return u


def _by_user(units: Units) -> dict[str, list[float]]:
    out: dict[str, list[float]] = defaultdict(list)
    for (user, _), v in units.items():
        out[user].append(v)
    return out


def _fmt(x: float | None, d: int = 3) -> str:
    return "—" if x is None else f"{x:.{d}f}"


def compare(runs: list[str], ref: str, units: dict[str, dict[str, Units]], n_resamples: int = 10_000) -> str:
    lines = [
        f"Generated {datetime.now():%Y-%m-%d %H:%M} by `eval/analysis/compare_arms.py`. 95% CIs: cluster "
        f"bootstrap over users ({n_resamples} resamples). Δ vs `{ref}`: paired on the same (user, unit); "
        "p: user-level sign-flip test.",
        "",
    ]
    for key, title in METRICS:
        if not any(units[r].get(key) for r in runs):
            continue
        lines += [
            f"### {title}",
            "",
            "| Arm | Estimate [95% CI] | Users | Units | Δ vs ref [95% CI] | p |",
            "|---|---|---|---|---|---|",
        ]
        for r in runs:
            vals = units[r].get(key, {})
            ci = cluster_bootstrap(_by_user(vals), n_resamples=n_resamples)
            if r == ref or not vals:
                delta, p = "—", "—"
            else:
                pr = paired_comparison(
                    vals, units[ref].get(key, {}), n_resamples=n_resamples, n_permutations=n_resamples
                )
                delta = f"{_fmt(pr.diff.estimate)} [{_fmt(pr.diff.lo)}, {_fmt(pr.diff.hi)}]"
                p = _fmt(pr.p_value, 3)
            est = f"{_fmt(ci.estimate)} [{_fmt(ci.lo)}, {_fmt(ci.hi)}]"
            lines.append(f"| `{r}` | {est} | {ci.n_clusters} | {ci.n_units} | {delta} | {p} |")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.analysis.compare_arms")
    ap.add_argument("--runs", nargs="+", required=True)
    ap.add_argument("--ref", required=True)
    ap.add_argument("--labels", type=Path)
    ap.add_argument("--runs-dir", type=Path, default=RUNS_DIR)
    ap.add_argument("--ledger", type=Path, default=RUNS_DIR / "agent_ledger.jsonl")
    ap.add_argument("--resamples", type=int, default=10_000)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    profiles = {p.id: p for p in load_panel()}
    labels = [json.loads(x) for x in a.labels.read_text().splitlines() if x] if a.labels else None
    units = {r: run_units(r, profiles, runs_dir=a.runs_dir, labels=labels, ledger=a.ledger) for r in a.runs}
    md = compare(a.runs, a.ref, units, a.resamples)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(md + "\n")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
