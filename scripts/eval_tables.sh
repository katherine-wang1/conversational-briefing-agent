#!/usr/bin/env bash
# Rebuild the paper's tables from the committed run records in eval/runs/. No API key, no model calls,
# a few seconds. Writes to report/tables-rebuilt/ (or the folder given) so you can diff it against the
# committed report/tables/: the numbers match; only the "Generated <time>" lines differ.
#
#   scripts/eval_tables.sh                  # -> report/tables-rebuilt/
#   scripts/eval_tables.sh /tmp/tables      # -> /tmp/tables/
#   diff -r -I '^Generated' report/tables report/tables-rebuilt
#
# Not rebuilt here: t2_c8_targeted.md (it calls the judges on every story the claim check changed) and
# t3_answers.md (a copy of eval/runs/final-t3/summary.md). The whole evaluation, models included, is
# scripts/eval_suite.sh. The committed records keep scores, judgments, claims, headlines and links but
# not article text (the repository is public), so re-judging needs a fresh run.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
[ -x "$PY" ] || { python3 -m venv .venv && .venv/bin/pip install -q -c constraints.txt -e ".[dev,newsroom]"; }
OUT="${1:-report/tables-rebuilt}"
mkdir -p "$OUT"
export PYTHONPATH=.
RUN="env -u ANTHROPIC_API_KEY -u CLAUDE_API_KEY -u OPENROUTER_API_KEY $PY"  # proves no model is called
LABELS=eval/labels/coverage_ai_2026-11-16_2026-12-01_v2.jsonl  # independent publishers, k = 2
KATE=eval/labels/final/labels_importance_kate.jsonl            # T1 human check
B5_NOTE="b5 picks stories by open web search, outside the newsroom pool the labels and subtopics are defined on: its stories carry no subtopics and no candidate URLs, so subtopic relevance, coverage-label importance recall (URL match) and topic entropy can't be computed for it. Kate-label recall falls back to headline matching and is measured."

echo "T1 selection           -> $OUT/t1_selection.md"
$RUN -m eval.analysis.compare_arms --runs final-full final-b1 final-b5 --ref final-full --labels "$LABELS" \
  --kate-labels "$KATE" --group t1 --out "$OUT/t1_selection.md" \
  --exclude final-b5=relevance,importance_recall,topic_entropy --exclude-note "$B5_NOTE" > /dev/null
echo "T2 grounding           -> $OUT/t2_grounding.md, t2_grounding_judge2.md"
$RUN -m eval.analysis.compare_arms --runs final-full final-full:pre_c8 final-b5 --ref final-full \
  --group t2 --out "$OUT/t2_grounding.md" > /dev/null
$RUN -m eval.analysis.compare_arms --runs final-full final-full:pre_c8 final-b5 --ref final-full \
  --group t2 --judge-suffix ".google_gemini-4-hydrogen" --out "$OUT/t2_grounding_judge2.md" > /dev/null
echo "Cost                   -> $OUT/cost_t1_t2.md"
$RUN -m eval.analysis.run_costs --runs final-full final-b1 final-b5 --out "$OUT/cost_t1_t2.md" > /dev/null
echo "T3 spoken answers      -> $OUT/t3_paired.md"
$RUN -m eval.analysis.t3_paired --run eval/runs/final-t3 --out "$OUT/t3_paired.md" > /dev/null
echo "T4 conversation control -> $OUT/t4_control.md"
$RUN -m eval.voice_eval.t4 summarize --runs eval/runs/final-t4-r1 eval/runs/final-t4-r2 eval/runs/final-t4-r3 \
  --out "$OUT/t4_control.md" > /dev/null
echo "Run checks (the committed runs are complete and judged)"
$RUN -m eval.analysis.check_run --run final-full --run final-b5 --judged | tail -2
$RUN -m eval.analysis.check_run --run final-b1 | tail -1
echo "Done. Compare: diff -r -I '^Generated' report/tables $OUT"
