#!/usr/bin/env bash
# Rebuild past evaluation days (free) and collect today live, into eval/days/ (committed, gzipped).
# Days are collected as of 14:00 UTC (6 am Pacific), the newsroom time for the evaluation.
# Usage: scripts/collect_eval_days.sh 2026-11-16 2026-11-30   (past days)   |   scripts/collect_eval_days.sh live
set -u
export NEWSROOM_COMPARE_DIR=eval/days
PY=.venv/bin/python
if [ "${1:-}" = "live" ]; then
  day=$(date -u +%F)
  $PY -m eval.newsroom_compare collect --day "$day"
  $PY -m eval.newsroom_compare pack --day "$day"
  exit 0
fi
d="$1"
while [ "$(date -u -d "$d" +%s)" -le "$(date -u -d "$2" +%s)" ]; do
  if [ -f "eval/days/$d/ai/observations.jsonl.gz" ] && [ -f "eval/days/$d/physical_ai/observations.jsonl.gz" ]; then
    echo "$d: already collected"; else
    echo "== $d"
    $PY -m eval.newsroom_compare collect --day "$d" --at "${d}T14:00:00+00:00"
    $PY -m eval.newsroom_compare pack --day "$d"
  fi
  d=$(date -u -d "$d + 1 day" +%F)
done
