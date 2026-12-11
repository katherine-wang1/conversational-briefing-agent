"""Compare evaluation arms on the same users and days (PR-10, docs/eval-plan.md; TDD §18.4).

For each run (arm) it builds per-unit values from the run's traces with the code graders, then reports
each metric with a cluster-bootstrap CI over users and a paired comparison against a reference arm
(same user and day; user-level sign-flip test). No model calls: LLM-judge metrics are added by
`--judged` files once the judges have run.

    python -m eval.analysis.compare_arms --runs test-full-s1 test-b1-s1 test-b5-s1 --ref test-full-s1 \
        --labels eval/labels/coverage_ai_2026-11-16_2026-12-01_v2.jsonl \
        --kate-labels eval/labels/final/labels_importance_kate.jsonl --out report/tables/arms.md

Importance recall uses the coverage labels (`--labels`; v2 = independent publishers, k as built, 2).
The human check (`--kate-labels`, with `--kate-items`): recall of Kate's Top and of her Top + Worth
stories (118 tiered stories, Nov 24-29) among the stories each user's briefs carried within 2 days of
the day she ranked them on. A brief story is the same story as a tiered one if they share a source URL,
else if both map to the same coverage-label story (the one holding the URL she was shown), else if the
headlines match (token-set ratio ≥ 80 and ≥ 2 shared distinctive words; `gsel.headline_match`).

`<run>:pre_c8` names the pre-claim-check variant of a run (T2: the same run's sampled story slots as
drafted before C8, judged by `eval/analysis/judge_runs.py`); it has only the T2 judge metrics.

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
    ("kate_top_recall", "Human check: recall of Kate's Top stories, d=2 (share briefed)"),
    ("kate_top_worth_recall", "Human check: recall of Kate's Top + Worth stories, d=2 (share briefed)"),
    ("topic_entropy", "Topic entropy per 7-day window (bits)"),
    ("latent_discovery", "Latent interests surfaced (share)"),
    ("length_ok", "Brief length within ±20% of preferred"),
    ("prefetch_hit", "Questions answered without search or bookmark (pre-fetch hit)"),
    ("cost_usd", "Cost per user-day (USD, agent calls)"),
    # T2 grounding: story-level judge (eval/analysis/judge_runs.py), units = brief stories
    ("story_supported_rate", "Supported claims per story (judge `faithfulness_story`; share)"),
    ("story_unsupported", "Unsupported claims per story (judge)"),
    ("story_partial", "Partly supported claims per story (judge)"),
    ("story_any_unsupported", "Stories with at least one unsupported claim (judge; share)"),
    # T2: what the agent's own story-level claim check (C8) did, units = checked stories
    ("c8_repaired", "Stories repaired by the claim check, C8 (share of checked stories)"),
    ("c8_dropped", "Stories dropped by the claim check, C8 (share of checked stories)"),
]

# Metric groups for the report tables (scripts/eval_suite.sh writes one file per group).
GROUPS: dict[str, list[str]] = {
    "t1": [
        "relevance",
        "importance_recall",
        "kate_top_recall",
        "kate_top_worth_recall",
        "topic_entropy",
        "latent_discovery",
        "length_ok",
        "cost_usd",
    ],
    "t2": [
        "story_supported_rate",
        "story_unsupported",
        "story_partial",
        "story_any_unsupported",
        "c8_repaired",
        "c8_dropped",
    ],
}
GROUPS["all"] = [k for k, _ in METRICS]


def run_units(
    run_id: str,
    profiles: Mapping[str, SimProfile],
    *,
    runs_dir: Path = RUNS_DIR,
    labels: list[dict] | None = None,
    beat: str = "ai",
    ledger: Path | None = None,
    judge_suffix: str = "",
    kate_items: list[gsel.TierItem] | None = None,
) -> dict[str, Units]:
    """`judge_suffix`: read the T2 judge files of a second judge (`faithfulness_story<suffix>.json`,
    as `judge_runs.py --models A B` writes them for B, e.g. ".google_gemini-4-hydrogen")."""
    base, _, variant = run_id.partition(":")
    if variant:  # e.g. "final-full:pre_c8": the judged pre-C8 sample of that run, T2 judge metrics only
        recs = load_day_records(runs_dir, base)
        if not recs:
            raise FileNotFoundError(f"no traces for {base} in {runs_dir}")
        uv: dict[str, Units] = defaultdict(dict)
        _grounding_units(
            uv,
            runs_dir,
            base,
            recs,
            judged=f"judged/faithfulness_story_{variant}{judge_suffix}.json",
            c8=False,
        )
        return uv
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
    urls_of: dict[tuple[str, date, str], list[str]] = {}
    days_by_user: dict[str, int] = defaultdict(int)
    for (pid, d), rec in sorted(recs.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        dg = load_digest(runs_dir, dg_run, d, beat)
        entries = {e.story_id: e for e in dg.entries} if dg else {}
        urls = {c.story_ref: c.urls for c in rec.candidates}
        urls.update({e.story_id: e.urls for e in entries.values()})
        lmap = label_map_from_urls(urls, label_rows) if label_rows else None
        shown = shown_stories(rec, entries, lmap)
        shown_all += shown
        for s in shown:
            urls_of[(s.user_id, s.day, s.story_ref)] = list(urls.get(s.story_ref) or [])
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
    if kate_items:
        days = sorted({d for _, d in recs})
        for key, tiers in (("kate_top_recall", {"top"}), ("kate_top_worth_recall", {"top", "worth"})):
            tr = gsel.tier_recall(
                kate_items, shown_all, users, tiers=tiers, urls_of=urls_of, window=(days[0], days[-1])
            )
            if tr.mean is not None:
                for pid, v in tr.per_user.items():
                    u[key][(pid, "all")] = v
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
    _grounding_units(u, runs_dir, run_id, recs, judged=f"judged/faithfulness_story{judge_suffix}.json")
    if ledger is not None and ledger.exists():
        # Synthetic users have no UUID, so ledger rows carry the run id but no user: per user-day cost
        # is the run's per-user spend (run_id == this run; shared newsroom rows excluded) / user-days.
        total = sum(
            float(r.get("cost_usd") or 0)
            for r in map(_row, ledger.read_text().splitlines())
            if r.get("run_id") == run_id
        )
        n = sum(days_by_user.values())
        for pid in days_by_user:
            u["cost_usd"][(pid, "all")] = total / n if n else 0.0
    return u


def load_kate_items(
    items_path: Path, labels_path: Path, coverage: list[dict] | None = None
) -> list[gsel.TierItem]:
    """Kate's tiered stories (`items_importance_days.jsonl` + her exported labels), each with the
    coverage-label story holding the URL she was shown (when `coverage` rows are given)."""
    from eval.analysis.importance_agreement import load_kate, read_rows

    items = {it["item_id"]: it for it in map(json.loads, items_path.read_text().splitlines()) if it}
    tiers, _, _ = load_kate(read_rows(labels_path), items)
    by_url = {x: r["story_id"] for r in coverage or [] for x in r["urls"]}
    return [
        gsel.TierItem(
            item_id=iid,
            day=date.fromisoformat(it["date"]),
            headline=it["headline"],
            urls=sorted(set(it["_hidden"].get("urls") or []) | {it["url"]}),
            tier=tiers[iid],
            label_story_id=by_url.get(it["url"]),
        )
        for iid, it in items.items()
        if iid in tiers
    ]


def _row(line: str) -> dict:
    """One ledger row; {} for a blank or torn line (arms run in parallel processes)."""
    try:
        return json.loads(line) if line.strip() else {}
    except json.JSONDecodeError:
        return {}


def _grounding_units(
    u: dict[str, Units],
    runs_dir: Path,
    run_id: str,
    recs: Mapping,
    *,
    judged: str = "judged/faithfulness_story.json",
    c8: bool = True,
) -> None:
    """T2 units: the story-level judge's verdicts on the run's sampled stories (if judged) and the
    agent's own C8 record (every checked story). Per-story values are averaged per (user, day) so arms
    pair on the same user-day (different arms brief different stories); the bootstrap clusters by user."""
    per: dict[str, dict[tuple[str, str], list[float]]] = defaultdict(lambda: defaultdict(list))
    jp = runs_dir / run_id / judged
    if jp.exists():
        j = json.loads(jp.read_text())
        owners = j.get("owners", {})
        for key, v in j.get("per_story", {}).items():
            bid = next((b for b in owners if key.startswith(b + ":")), None)
            if bid is None:
                continue
            unit = (owners[bid][0], owners[bid][1])  # (profile, day)
            if v.get("claims"):
                per["story_supported_rate"][unit].append(v["supported_rate"])
            per["story_unsupported"][unit].append(float(v.get("unsupported", 0)))
            per["story_partial"][unit].append(float(v.get("partial", 0)))
            per["story_any_unsupported"][unit].append(float(v.get("unsupported", 0) > 0))
    for (pid, d), rec in recs.items() if c8 else []:
        rec_c8 = (rec.cos or {}).get("c8") or {}
        for st in (rec_c8.get("stories") or {}).values():
            status = st.get("status")
            if status == "kept_unchecked":  # claim check off
                continue
            per["c8_repaired"][(pid, d.isoformat())].append(float(status == "repaired"))
            per["c8_dropped"][(pid, d.isoformat())].append(float(status == "dropped"))
    for metric, by_unit in per.items():
        for unit, vals in by_unit.items():
            if vals:
                u[metric][unit] = mean(vals)


def _by_user(units: Units) -> dict[str, list[float]]:
    out: dict[str, list[float]] = defaultdict(list)
    for (user, _), v in units.items():
        out[user].append(v)
    return out


def _fmt(x: float | None, d: int = 3) -> str:
    return "—" if x is None else f"{x:.{d}f}"


def compare(
    runs: list[str],
    ref: str,
    units: dict[str, dict[str, Units]],
    n_resamples: int = 10_000,
    metrics: list[str] | None = None,
    exclude: dict[str, set[str]] | None = None,
    exclude_note: str = "",
) -> str:
    exclude = exclude or {}
    lines = [
        f"Generated {datetime.now():%Y-%m-%d %H:%M} by `eval/analysis/compare_arms.py`. 95% CIs: cluster "
        f"bootstrap over users ({n_resamples} resamples). Δ vs `{ref}`: paired on the same (user, unit); "
        "p: user-level sign-flip test.",
        "",
    ]
    if exclude:
        what = "; ".join(f"`{r}`: {', '.join(sorted(ms))}" for r, ms in sorted(exclude.items()))
        lines += [f"Not measurable, shown as such: {what}. {exclude_note}".rstrip(), ""]
    for key, title in METRICS:
        if metrics is not None and key not in metrics:
            continue
        if not any(units[r].get(key) for r in runs):
            continue
        lines += [
            f"### {title}",
            "",
            "| Arm | Estimate [95% CI] | Users | Units | Δ vs ref [95% CI] | p |",
            "|---|---|---|---|---|---|",
        ]
        for r in runs:
            if key in exclude.get(r, set()):
                lines.append(f"| `{r}` | not measurable | — | — | — | — |")
                continue
            vals = units[r].get(key, {})
            ci = cluster_bootstrap(_by_user(vals), n_resamples=n_resamples)
            if r == ref or not vals or not units[ref].get(key):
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
    ap.add_argument("--kate-labels", type=Path, help="Kate's importance tiers (human check on T1)")
    ap.add_argument("--kate-items", type=Path, default=Path("eval/labels/final/items_importance_days.jsonl"))
    ap.add_argument("--runs-dir", type=Path, default=RUNS_DIR)
    ap.add_argument("--ledger", type=Path, default=RUNS_DIR / "agent_ledger.jsonl")
    ap.add_argument("--resamples", type=int, default=10_000)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--group", choices=sorted(GROUPS), default="all", help="which metrics (t1, t2, all)")
    ap.add_argument(
        "--judge-suffix", default="", help="T2: a second judge's files, e.g. .google_gemini-4-hydrogen"
    )
    ap.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="RUN=METRIC[,METRIC]",
        help="show these metrics as not measurable for RUN (e.g. a run whose stories have no subtopics)",
    )
    ap.add_argument("--exclude-note", default="", help="why, printed under the table header")
    a = ap.parse_args(argv)
    exclude: dict[str, set[str]] = {}
    for x in a.exclude:
        r, _, ms = x.partition("=")
        exclude.setdefault(r, set()).update(m for m in ms.split(",") if m)
    profiles = {p.id: p for p in load_panel()}
    labels = [json.loads(x) for x in a.labels.read_text().splitlines() if x] if a.labels else None
    kate = load_kate_items(a.kate_items, a.kate_labels, labels) if a.kate_labels else None
    units = {
        r: run_units(
            r,
            profiles,
            runs_dir=a.runs_dir,
            labels=labels,
            ledger=a.ledger,
            judge_suffix=a.judge_suffix,
            kate_items=kate,
        )
        for r in a.runs
    }
    md = compare(a.runs, a.ref, units, a.resamples, GROUPS[a.group], exclude, a.exclude_note)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(md + "\n")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
