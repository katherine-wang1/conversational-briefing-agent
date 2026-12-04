#!/usr/bin/env bash
# Quick check of the evaluation harness on the current agent (docs/eval-plan.md § Freeze; ~$1, ~10 min).
# One persona (sim_kate) x one collected day (2026-11-27) x arm `full`: newsroom + story notes, onboarding,
# the brief with its story-level claim check (C8), a simulated spoken session, the memory update; then the
# story-level judge (faithfulness_story) on the brief's stories and the T1/T2 tables for that one run.
# Fails loudly (non-zero exit, PROBLEM lines) if any step breaks or comes back empty.
#
#   scripts/eval_check.sh                 # fresh output dir eval/runs/check/<UTC time>/
#   EVAL_CHECK_DIR=/tmp/x scripts/eval_check.sh
#
# Needs OPENROUTER_API_KEY (and SEARCH_API_KEY for search). No Anthropic key is used: every model call
# goes through OpenRouter. LLM_SPEND_CAP_USD (default 3) caps each model client's spend.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
[ -x "$PY" ] || { python3 -m venv .venv && .venv/bin/pip install -q -e ".[dev,newsroom]"; }
: "${OPENROUTER_API_KEY:?set OPENROUTER_API_KEY}"
OUT="${EVAL_CHECK_DIR:-eval/runs/check/$(date -u +%Y%m%dT%H%M%SZ)}"
mkdir -p "$OUT"
export EVAL_RUNS_DIR="$OUT" EVAL_LEDGER_DIR="$OUT" PYTHONPATH=. LLM_SPEND_CAP_USD="${LLM_SPEND_CAP_USD:-3}"
RUN="env -u ANTHROPIC_API_KEY -u CLAUDE_API_KEY $PY"
LABELS=eval/labels/coverage_ai_2026-11-16_2026-11-29.jsonl
t0=$(date +%s)
fail() { echo "EVAL CHECK FAILED: $*" >&2; exit 1; }

echo "== 1/4 run: newsroom, brief, simulated session, memory  (output: $OUT)"
$RUN -m eval.runner run --manifest eval/runner/manifests/check-full.yaml --runs-dir "$OUT" \
  --agent eval.runner.real:factory --sim-client eval.runner.real:sim_client > "$OUT/run.log" 2>&1 \
  || { tail -40 "$OUT/run.log"; fail "the run failed (log: $OUT/run.log)"; }

echo "== 2/4 judge: story-level faithfulness on the brief's stories"
$RUN -m eval.analysis.judge_runs --runs check-full --runs-dir "$OUT" || fail "the judge failed"

echo "== 3/4 checks"
$RUN -m eval.analysis.check_run --runs-dir "$OUT" --run check-full --judged || fail "checks found problems"

echo "== 4/4 tables (one user-day: plumbing, not results)"
$RUN -m eval.analysis.compare_arms --runs check-full --ref check-full --runs-dir "$OUT" \
  --ledger "$OUT/agent_ledger.jsonl" --labels "$LABELS" --resamples 200 --out "$OUT/tables.md" > /dev/null \
  || fail "compare_arms failed"
grep -q "Relevance to hidden interests" "$OUT/tables.md" || fail "no T1 table"
grep -q "Unsupported claims per story" "$OUT/tables.md" || fail "no T2 table"
$RUN -m eval.analysis.run_costs --ledger-dir "$OUT" --runs check-full --out "$OUT/cost.md"
echo "EVAL CHECK OK in $(( $(date +%s) - t0 )) s. Files: $OUT (run.log, tables.md, cost.md, check-full/)"
