"""Candidate failures for the error analysis (docs/failure-taxonomy.md, "How eval failures get sorted").

    python -m eval.analysis.failure_candidates --out report/failures/candidates

Code finds the failures each task's criterion defines and writes them with their evidence, one JSONL per
task; sorting them into taxonomy categories (root cause, severity) is the next, manual step.

- t1.jsonl: Kate's Top stories an arm's briefs missed (per user, within 2 days); full-arm for-you picks
  with relevance < 0.2; empty or short briefs.
- t2.jsonl: spoken story sentences that either judge labelled unsupported (full final, b5), with each
  judge's claims and rationales and the cited passages' text.
- t3.jsonl: answers judged incorrect or unsupported, and answers failing a code check (claimed an action
  with no tool call, offered a search without making it).
- t4.jsonl: failed scenario runs, with the failed assertions.
"""

from __future__ import annotations

import argparse
import json
import random
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

from eval.analysis.compare_arms import load_kate_items
from eval.graders import selection as gsel
from eval.graders.from_run import shown_stories
from eval.runner.traces import RUNS_DIR, load_day_records, load_digest
from eval.tasks.hindsight import LabelRow, label_map_from_urls
from eval.sim.profile import load_panel

COVERAGE = Path("eval/labels/coverage_ai_2026-11-16_2026-12-01_v2.jsonl")
KATE = Path("eval/labels/final/labels_importance_kate.jsonl")
KATE_ITEMS = Path("eval/labels/final/items_importance_days.jsonl")
JUDGES = {"sol": "", "gemini": ".google_gemini-4-hydrogen"}
CAP = 30  # failures per arm and kind (taxonomy: up to 30 per task per arm)


def _sample(rows: list[dict[str, Any]], seed: int = 0) -> list[dict[str, Any]]:
    """Up to CAP rows, stratified by user (round-robin over users in a seeded order)."""
    if len(rows) <= CAP:
        return rows
    by: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by[r.get("user") or ""].append(r)
    rng = random.Random(seed)
    for v in by.values():
        rng.shuffle(v)
    out: list[dict[str, Any]] = []
    while len(out) < CAP:
        for u in sorted(by):
            if by[u] and len(out) < CAP:
                out.append(by[u].pop())
    return out


# ---- T1 ------------------------------------------------------------------------------------------


def t1(runs_dir: Path) -> list[dict[str, Any]]:
    profiles = {p.id: p for p in load_panel()}
    cov = [json.loads(x) for x in COVERAGE.read_text().splitlines() if x.strip()]
    label_rows = [LabelRow.model_validate(x) for x in cov]
    items = [i for i in load_kate_items(KATE_ITEMS, KATE, cov) if i.tier == "top"]
    out: list[dict[str, Any]] = []
    for run in ("final-full", "final-b1", "final-b5"):
        recs = load_day_records(runs_dir, run)
        days = sorted({d for _, d in recs})
        in_window = [i for i in items if days[0] <= i.day <= days[-1]]  # as compare_arms' tier_recall
        man = json.loads((runs_dir / run / "manifest.json").read_text())
        dg_run = (man.get("reuse") or {}).get("digests_from") or f"{run}-digests"
        shown, urls_of = [], {}
        for (pid, d), rec in sorted(recs.items()):
            dg = load_digest(runs_dir, dg_run, d, "ai")
            entries = {e.story_id: e for e in dg.entries} if dg else {}
            urls = {c.story_ref: c.urls for c in rec.candidates}
            urls.update({e.story_id: e.urls for e in entries.values()})
            for pk in rec.packs:  # b5: its stories' URLs are only in its packs
                urls.setdefault(pk.story_ref, [p.url for p in pk.passages if p.url])
            for s in shown_stories(rec, entries, label_map_from_urls(urls, label_rows)):
                shown.append(s)
                urls_of[(s.user_id, s.day, s.story_ref)] = list(urls.get(s.story_ref) or [])
            n = len(rec.brief.stories)
            if n < 3:
                out.append({"task": "T1", "kind": "short_brief", "run_id": run, "user": pid,
                            "day": d.isoformat(), "item": f"brief:{rec.brief.brief_id}", "n_stories": n,
                            "sentences": [s.text for s in rec.brief.sentences][:4]})
        users = sorted({s.user_id for s in shown} | {pid for pid, _ in recs})
        for it in in_window:
            for u in users:
                got = [s for s in shown if s.user_id == u and 0 <= (s.day - it.day).days <= 2
                       and gsel.story_matches_item(s, urls_of.get((s.user_id, s.day, s.story_ref), []), it)]
                if not got:
                    same_days = [{"day": s.day.isoformat(), "headline": s.headline} for s in shown
                                 if s.user_id == u and 0 <= (s.day - it.day).days <= 2]
                    out.append({"task": "T1", "kind": "missed_kate_top", "run_id": run, "user": u,
                                "day": it.day.isoformat(), "item": f"kate:{it.item_id}",
                                "headline": it.headline, "urls": it.urls[:3],
                                "briefed_instead": same_days[:12]})
        if run == "final-full":
            low = []
            for s in shown:
                if s.slot != "for_you":
                    continue
                p = profiles[s.user_id]
                rel = gsel.relevance(s, p.interests_at(s.day_index))
                if rel < 0.2:
                    low.append({"task": "T1", "kind": "low_relevance_pick", "run_id": run, "user": s.user_id,
                                "day": s.day.isoformat(), "item": f"story:{s.story_ref}", "relevance": round(rel, 3),
                                "headline": s.headline, "subtopics": s.subtopics,
                                "hidden_interests": [{"subtopic": i.subtopic, "weight": round(i.weight, 2),
                                                      "keywords": list(i.keywords)[:5]}
                                                     for i in p.interests_at(s.day_index)]})
            out += _sample(low)
    return out


# ---- T2 ------------------------------------------------------------------------------------------


def t2(runs_dir: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for run in ("final-full", "final-b5"):
        recs = load_day_records(runs_dir, run)
        by_bid = {rec.brief.brief_id: rec for rec in recs.values()}
        flagged: dict[tuple[str, str, str], dict[str, Any]] = {}
        for jname, suf in JUDGES.items():
            j = json.loads((runs_dir / run / "judged" / f"faithfulness_story{suf}.json").read_text())
            for res in j["results"]:
                bid, ref = res["item_id"].split(":", 1)
                for c in res["output"]["claims"]:
                    if c["label"] != "unsupported":
                        continue
                    for sid in c["sids"] or ["?"]:
                        row = flagged.setdefault((bid, ref, sid), {"judges": {}})
                        row["judges"].setdefault(jname, []).append(
                            {"claim": c["claim"], "rationale": c["rationale"], "passage_ids": c["passage_ids"]})
        rows = []
        for (bid, ref, sid), v in flagged.items():
            rec = by_bid[bid]
            sent = next((s for s in rec.brief.sentences if s.sid == sid), None)
            pack = next((p for p in rec.packs if p.story_ref == ref), None)
            cited = set(sent.cites) if sent else set()
            pids = {p for js in v["judges"].values() for c in js for p in c["passage_ids"]} | cited
            passages = [{"passage_id": p.passage_id, "source": p.source, "url": p.url, "text": p.text[:700]}
                        for p in (pack.passages if pack else []) if p.passage_id in pids]
            story_sents = [s.text for s in rec.brief.sentences if s.story_ref == ref]
            rows.append({"task": "T2", "kind": "unsupported_sentence", "run_id": run, "user": rec.profile_id,
                         "day": rec.day.isoformat(), "item": f"sentence:{bid}/{sid}", "story_ref": ref,
                         "flagged_by": sorted(v["judges"]),
                         "sentence": sent.text if sent else None, "story_sentences": story_sents,
                         "judges": v["judges"], "passages": passages,
                         "c8_status": (((rec.cos or {}).get("c8") or {}).get("stories") or {}).get(ref, {}).get("status")})
        out += _sample(rows)
    return out


# ---- T3 / T4 -------------------------------------------------------------------------------------


def t3(run: Path) -> list[dict[str, Any]]:
    out = []
    for line in (run / "graded.jsonl").read_text().splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        lab = (r.get("judge") or {}).get("label")
        ck = r.get("checks") or {}
        why = []
        if lab in ("incorrect", "unsupported"):
            why.append(f"judge:{lab}")
        if ck.get("claimed_action_without_tool"):
            why.append("code:claimed_action_without_tool")
        if ck.get("offered_search_without_call"):
            why.append("code:offered_search_without_call")
        if not why:
            continue
        out.append({"task": "T3", "kind": "+".join(why), "run_id": f"final-t3/{r['arm']}", "user": "kate",
                    "item": f"turn:{r['id']}", "question": r["question"], "answer": r["answer"],
                    "judge": r.get("judge"), "tools": [c.get("name") for c in r.get("tool_calls") or []],
                    "unbacked_claims": ck.get("unbacked_claims"), "answer_status": ck.get("answer_status")})
    return out


def t4(runs: list[Path]) -> list[dict[str, Any]]:
    out = []
    for run in runs:
        for s in json.loads((run / "results.json").read_text())["scenarios"]:
            if s["status"] != "fail":
                continue
            out.append({"task": "T4", "kind": "scenario_fail", "run_id": run.name, "item": f"scenario:{s['id']}",
                        "behaviour": s["behaviour"], "detail": s.get("detail"),
                        "failed_assertions": [a for a in s.get("assertions") or [] if not a.get("ok", True)],
                        "transcript": s.get("transcript")})
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.analysis.failure_candidates")
    ap.add_argument("--runs-dir", type=Path, default=RUNS_DIR)
    ap.add_argument("--out", type=Path, default=Path("report/failures/candidates"))
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    sets = {
        "t1": t1(a.runs_dir),
        "t2": t2(a.runs_dir),
        "t3": t3(a.runs_dir / "final-t3"),
        "t4": t4([a.runs_dir / f"final-t4-r{i}" for i in (1, 2, 3)]),
    }
    for k, rows in sets.items():
        (a.out / f"{k}.jsonl").write_text("".join(json.dumps(r, default=str) + "\n" for r in rows))
        counts: dict[str, int] = defaultdict(int)
        for r in rows:
            counts[f"{r['run_id']} {r['kind']}"] += 1
        print(k, dict(counts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
