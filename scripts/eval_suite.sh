#!/usr/bin/env bash
# The final evaluation in one command (docs/eval-plan.md F-8/F-10). Run on the `eval-final` tag.
#
#   T1 story selection + T2 grounding:
#     1. arm full  (final-full: newsroom + story notes over Nov 24-29, then 5 personas x 6 days)
#     2. arms b1_importance_only, b5_naive, full_no_claim_check in parallel (reuse full's digests)
#     3. story-level judge (faithfulness_story) on full, b5 and no-claim-check briefs
#     4. checks, then tables into report/tables/ (numbers only, no prose)
#   T3 spoken answers + T4 conversation control: the hook at the end (eval/voice_eval, separate owner).
#
#   scripts/eval_suite.sh                  # everything
#   EVAL_TAG=eval-final scripts/eval_suite.sh   # also refuse to run if frozen paths differ from the tag
#   EVAL_SKIP_VOICE=1 scripts/eval_suite.sh     # T1/T2 only
#   EVAL_JUDGE_MODEL=openai/gpt-6.1-terra ...   # judge override (default: judge roles in config/models.yaml)
#
# Re-running resumes: an arm whose run finished (eval/runs/<run>/summary.json) is not run again; delete
# eval/runs/<run>/ to redo it. Judging is cached. Needs OPENROUTER_API_KEY and SEARCH_API_KEY; no Anthropic
# key is used (all calls go through OpenRouter). Expect ~$12-15 and 1-2 h.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
[ -x "$PY" ] || { python3 -m venv .venv && .venv/bin/pip install -q -e ".[dev,newsroom]"; }
: "${OPENROUTER_API_KEY:?set OPENROUTER_API_KEY}"
export PYTHONPATH=.
RUNS=eval/runs
TABLES=report/tables
LABELS=eval/labels/coverage_ai_2026-11-16_2026-11-29.jsonl
RUN="env -u ANTHROPIC_API_KEY -u CLAUDE_API_KEY $PY"
M=eval/runner/manifests
fail() { echo "EVAL SUITE FAILED: $*" >&2; exit 1; }
t0=$(date +%s)

if [ -n "${EVAL_TAG:-}" ]; then
  scripts/check_freeze.sh "$EVAL_TAG" voice || fail "frozen paths differ from $EVAL_TAG"
fi
mkdir -p "$RUNS/logs" "$TABLES"

run_arm() {  # run_arm <manifest-stem> <run_id>
  if [ -f "$RUNS/$2/summary.json" ]; then echo "   $2: already ran (delete $RUNS/$2/ to redo)"; return 0; fi
  $RUN -m eval.runner run --manifest "$M/$1.yaml" --agent eval.runner.real:factory \
    --sim-client eval.runner.real:sim_client > "$RUNS/logs/$2.log" 2>&1
}

# ---- T1 / T2 ------------------------------------------------------------------------------------
echo "== 1/5 arm full (newsroom + notes for Nov 24-29, then 5 personas x 6 days)"
run_arm final-full final-full || { tail -30 "$RUNS/logs/final-full.log"; fail "final-full"; }

echo "== 2/5 arms b1, b5, no-claim-check (in parallel)"
pids=()
for a in b1 b5 nocc; do run_arm "final-$a" "final-$a" & pids+=("$!"); done
rc=0
for i in 0 1 2; do wait "${pids[$i]}" || { rc=1; echo "   arm ${i} failed"; }; done
for a in b1 b5 nocc; do [ -f "$RUNS/final-$a/summary.json" ] || echo "   see $RUNS/logs/final-$a.log"; done
[ "$rc" = 0 ] || fail "an arm failed (logs in $RUNS/logs/)"

echo "== 3/5 judge: story-level faithfulness (T2 arms)"
$RUN -m eval.analysis.judge_runs --runs final-full final-b5 final-nocc ${EVAL_JUDGE_MODEL:+--model "$EVAL_JUDGE_MODEL"} \
  || fail "judging"

echo "== 4/5 checks"
$RUN -m eval.analysis.check_run --run final-full --run final-b5 --run final-nocc --judged || fail "checks (judged arms)"
$RUN -m eval.analysis.check_run --run final-b1 || fail "checks (b1)"

echo "== 5/5 tables -> $TABLES/"
$RUN -m eval.analysis.compare_arms --runs final-full final-b1 final-b5 --ref final-full --labels "$LABELS" \
  --group t1 --out "$TABLES/t1_selection.md" > /dev/null || fail "T1 table"
$RUN -m eval.analysis.compare_arms --runs final-full final-b5 final-nocc --ref final-full \
  --group t2 --out "$TABLES/t2_grounding.md" > /dev/null || fail "T2 table"
$RUN -m eval.analysis.run_costs --runs final-full final-b1 final-b5 final-nocc --out "$TABLES/cost_t1_t2.md" > /dev/null
echo "   T1/T2 done in $(( $(date +%s) - t0 )) s: $TABLES/t1_selection.md, t2_grounding.md, cost_t1_t2.md"

# ---- T3 / T4 HOOK (eval/voice_eval, built separately) -------------------------------------------
# The voice evaluation provides these entry points; this script only calls them. Expected to write
# their own tables into $TABLES/ (t3_answers.md, t4_conversation.md) and exit non-zero on failure.
if [ -n "${EVAL_SKIP_VOICE:-}" ]; then
  echo "== T3/T4 skipped (EVAL_SKIP_VOICE set)"
elif [ -d eval/voice_eval ]; then
  echo "== T3 spoken answers (eval.voice_eval.t3)"
  $RUN -m eval.voice_eval.t3 --out "$TABLES" || fail "T3"
  echo "== T4 conversation control (eval.voice_eval.t4)"
  $RUN -m eval.voice_eval.t4 --out "$TABLES" || fail "T4"
else
  echo "== T3/T4 not run: eval/voice_eval/ is not in this checkout"
fi
echo "EVAL SUITE OK in $(( $(date +%s) - t0 )) s"
