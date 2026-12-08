"""Loud checks on a finished evaluation run (scripts/eval_check.sh, scripts/eval_suite.sh).

    python -m eval.analysis.check_run --runs-dir eval/runs --run final-full [--judged] [--min-stories 4]

Fails (exit 1, one line per problem) when a run would silently produce empty or broken tables: failed
user-days, live searches that all came back empty, missing day records, briefs without stories or packs, story sentences missing, no C8 record
on an arm that checks claims, a session with no exchange at all, or (with --judged) a missing or empty
story-level judgement. Prints a short summary either way.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from eval.runner.traces import RUNS_DIR, load_day_records


def check(
    runs_dir: Path, run_id: str, *, judged: bool = False, min_stories: int = 3
) -> tuple[list[str], list[str]]:
    problems: list[str] = []
    info: list[str] = []
    d = runs_dir / run_id
    summ = json.loads((d / "summary.json").read_text()) if (d / "summary.json").exists() else None
    if summ is None:
        return [f"{run_id}: no summary.json (the run did not finish)"], info
    if summ.get("days_failed"):
        problems.append(f"{run_id}: {summ['days_failed']} user-day(s) failed")
    rep = summ.get("replay") or {}
    live = (rep.get("searches") or 0) - (rep.get("search_cache_hits") or 0)
    got = sum(rep.get(k) or 0 for k in ("hits_kept", "hits_dropped_later", "hits_dropped_undated"))
    if live > 0 and got == 0:  # e.g. the search key over its plan limit: every call errors, days still "ok"
        problems.append(f"{run_id}: {live} live search(es) returned no hits at all (search key or provider down?)")
    if (d / "failures.jsonl").exists():
        for line in (d / "failures.jsonl").read_text().splitlines()[:5]:
            problems.append(f"{run_id}: failure {line[:300]}")
    man = json.loads((d / "manifest.json").read_text())
    exp = (man.get("experiment_cfg") or {}).get("flags") or {}
    naive = exp.get("pipeline") == "naive"
    checks_claims = exp.get("claim_check", True) and not naive
    recs = load_day_records(runs_dir, run_id)
    expected = len(man.get("users") or []) * man["window"]["days"]
    if expected and len(recs) != expected:
        problems.append(f"{run_id}: {len(recs)} day records, expected {expected}")
    n_st = n_sent = n_turns = held = n_pre = 0
    statuses: dict[str, int] = {}
    for (pid, day), rec in sorted(recs.items()):
        tag = f"{run_id} {pid} {day}"
        stories = rec.brief.stories
        n_st += len(stories)
        if len(stories) < min_stories:
            problems.append(f"{tag}: brief has {len(stories)} stories (< {min_stories})")
        said = {s.story_ref for s in rec.brief.sentences if s.kind == "story" and s.story_ref}
        missing = [s.story_ref for s in stories if s.story_ref not in said]
        if missing:
            problems.append(f"{tag}: stories with no spoken sentences: {missing}")
        n_sent += len(rec.brief.sentences)
        if not rec.packs:
            problems.append(f"{tag}: no source packs")
        elif not any(p.passages for p in rec.packs):
            problems.append(f"{tag}: source packs have no passages")
        c8 = (rec.cos or {}).get("c8")
        if checks_claims:
            if not c8 or not c8.get("checked"):
                problems.append(f"{tag}: no story-level claim check (C8) record")
            pre = (rec.cos or {}).get("c8_pre") or {}
            pre_st = pre.get("stories") or {}
            if not pre_st:  # recorded by the harness (eval/runner/real.py install_c8_capture)
                problems.append(f"{tag}: no pre-C8 drafts (cos.c8_pre) for the T2 pre/post comparison")
            elif not all(v.get("sentences") and v.get("pack") for v in pre_st.values()):
                problems.append(f"{tag}: pre-C8 draft without sentences or source pack")
            else:
                n_pre += len(pre_st)
        for st in ((c8 or {}).get("stories") or {}).values():
            statuses[st.get("status", "?")] = statuses.get(st.get("status", "?"), 0) + 1
        n_turns += len(rec.session.turns)
        held += rec.session.held_by_agent_question
        if rec.session.end_reason == "error":
            problems.append(f"{tag}: session ended with an error")
        if not rec.session.turns and not rec.session.brief_completed:
            problems.append(f"{tag}: session neither finished the brief nor exchanged a turn")
        if rec.snapshot is None:
            problems.append(f"{tag}: no memory snapshot")
    info.append(
        f"{run_id}: {len(recs)} user-day(s), {n_st} stories, {n_sent} sentences, {n_turns} session turns, "
        f"{held} held answer(s); C8 statuses {statuses or '-'}; pre-C8 drafts {n_pre}; "
        f"wall {summ.get('wall_s')} s"
    )
    if judged:
        jp = d / "judged" / "faithfulness_story.json"
        if not jp.exists():
            problems.append(f"{run_id}: not judged ({jp} missing)")
        else:
            j = json.loads(jp.read_text())
            if not j.get("per_story") or not j.get("claims"):
                problems.append(f"{run_id}: the story-level judge returned no stories/claims")
            else:
                if checks_claims and not (d / "judged" / "faithfulness_story_pre_c8.json").exists():
                    problems.append(f"{run_id}: pre-C8 sample not judged")
                info.append(
                    f"{run_id}: judge {j.get('judge_model')}: {len(j['per_story'])} sampled stories, "
                    f"{j['claims']} claims, "
                    f"supported {j['supported']}, partial {j['partial']}, unsupported {j['unsupported']}"
                )
    return problems, info


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.analysis.check_run")
    ap.add_argument("--runs-dir", type=Path, default=RUNS_DIR)
    ap.add_argument("--run", action="append", required=True)
    ap.add_argument("--judged", action="store_true")
    ap.add_argument("--min-stories", type=int, default=3)
    a = ap.parse_args(argv)
    bad = 0
    for r in a.run:
        problems, info = check(a.runs_dir, r, judged=a.judged, min_stories=a.min_stories)
        for line in info:
            print(line)
        for p in problems:
            print("PROBLEM:", p)
        bad += len(problems)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
