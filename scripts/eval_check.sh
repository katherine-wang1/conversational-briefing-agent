#!/usr/bin/env bash
# Quick check of the evaluation harness on the current agent (docs/eval-plan.md § Freeze; ~$0.55, ~5 min).
# One persona (sim_kate) x one collected day (2026-11-27) x arm `full`: newsroom + story notes, onboarding,
# the brief with its story-level claim check (C8) and the harness's record of the pre-C8 drafts
# (cos.c8_pre), a simulated spoken session, the memory update; then the story-level judge
# (faithfulness_story) on the brief's stories, final and pre-C8 (check_run fails if either is missing),
# and the T1/T2 tables for that one run;
# then T3 on 2 of Kate's questions (both arms, qa judge) and one T4 run of all scenarios (28 on eval-final).
# Fails loudly (non-zero exit, PROBLEM lines) if any step breaks or comes back empty.
#
#   scripts/eval_check.sh                 # fresh output dir eval/runs/check/<UTC time>/
#   EVAL_CHECK_DIR=/tmp/x scripts/eval_check.sh
#   EVAL_DRY_RUN=1 scripts/eval_check.sh  # print the commands, run nothing, spend nothing
#
# Needs OPENROUTER_API_KEY (and SEARCH_API_KEY for search). No Anthropic key is used: every model call
# goes through OpenRouter. LLM_SPEND_CAP_USD (default 3) caps each model client's spend.
# Judges: the judge.faithfulness_story / judge.qa roles in config/models.yaml.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
[ -x "$PY" ] || { python3 -m venv .venv && .venv/bin/pip install -q -c constraints.txt -e ".[dev,newsroom]"; }
: "${EVAL_DRY_RUN:=}"
[ -n "$EVAL_DRY_RUN" ] || : "${OPENROUTER_API_KEY:?set OPENROUTER_API_KEY}"
OUT="${EVAL_CHECK_DIR:-eval/runs/check/$(date -u +%Y%m%dT%H%M%SZ)}"
mkdir -p "$OUT"
export EVAL_RUNS_DIR="$OUT" EVAL_LEDGER_DIR="$OUT" PYTHONPATH=. LLM_SPEND_CAP_USD="${LLM_SPEND_CAP_USD:-3}"
RUN="env -u ANTHROPIC_API_KEY -u CLAUDE_API_KEY $PY"
LABELS=eval/labels/coverage_ai_2026-11-16_2026-12-01_v2.jsonl  # independent publishers, k = 2
KATE=eval/labels/final/labels_importance_kate.jsonl  # T1 human check: Kate's importance tiers
t0=$(date +%s)
fail() { echo "EVAL CHECK FAILED: $*" >&2; exit 1; }
exec 3>&2  # dry-run lines go to the original stderr, past any redirect of the step
x() { if [ -n "$EVAL_DRY_RUN" ]; then echo "   + $*" >&3; else "$@"; fi; }  # run, or print in a dry run

echo "== 1/5 run: newsroom, brief, simulated session, memory  (output: $OUT)"
x $RUN -m eval.runner run --manifest eval/runner/manifests/check-full.yaml --runs-dir "$OUT" \
  --agent eval.runner.real:factory --sim-client eval.runner.real:sim_client > "$OUT/run.log" 2>&1 \
  || { tail -40 "$OUT/run.log"; fail "the run failed (log: $OUT/run.log)"; }

echo "== 2/5 judge: story-level faithfulness on the brief's stories, final and pre-C8"
x $RUN -m eval.analysis.judge_runs --runs check-full --runs-dir "$OUT" || fail "the judge failed"

echo "== 3/5 checks"
x $RUN -m eval.analysis.check_run --runs-dir "$OUT" --run check-full --judged || fail "checks found problems"

echo "== 4/5 tables (one user-day: plumbing, not results)"
x $RUN -m eval.analysis.compare_arms --runs check-full --ref check-full --runs-dir "$OUT" \
  --ledger "$OUT/agent_ledger.jsonl" --labels "$LABELS" --kate-labels "$KATE" --resamples 200 --out "$OUT/tables.md" > /dev/null \
  || fail "compare_arms failed"
x grep -q "Relevance to hidden interests" "$OUT/tables.md" || fail "no T1 table"
x grep -q "Unsupported claims per story" "$OUT/tables.md" || fail "no T2 table"
x $RUN -m eval.analysis.run_costs --ledger-dir "$OUT" --runs check-full --out "$OUT/cost.md"

echo "== 5/5 voice: T3 on 2 questions (both arms, qa judge), T4 once (all scenarios)"
QA_JUDGE=$($PY -c "from app.config import loader; print(loader.models().for_role('judge.qa').model)")
x $RUN -m eval.voice_eval.t3 run --out "$OUT/t3" --limit 2 --spend-cap 0.5 > "$OUT/t3.log" 2>&1 \
  || { tail -30 "$OUT/t3.log"; fail "T3 run (log: $OUT/t3.log)"; }
x $RUN -m eval.voice_eval.t3 grade --run "$OUT/t3" --judge-model "$QA_JUDGE" >> "$OUT/t3.log" 2>&1 \
  || { tail -30 "$OUT/t3.log"; fail "T3 grade (log: $OUT/t3.log)"; }
x $PY -c "import json, sys
rows = [json.loads(x) for x in open('$OUT/t3/graded.jsonl') if x.strip()]
ok = [r for r in rows if 'failed' not in r and r.get('answer') and (r.get('judge') or {}).get('label')
      and 'judge failed' not in (r.get('judge') or {}).get('rationale', '')]
sys.exit(0 if len(ok) == 4 else f'T3: {len(ok)} of 4 answers answered and judged')" || fail "T3 check"
x $RUN -m eval.voice_eval.t4 run --out "$OUT/t4" --spend-cap 1 > "$OUT/t4.log" 2>&1 \
  || { tail -30 "$OUT/t4.log"; fail "T4 run (log: $OUT/t4.log)"; }
x $PY -c "import json, sys
from eval.voice_eval.t4 import scenarios
want = len(scenarios())
sc = json.load(open('$OUT/t4/results.json'))['scenarios']
err = [s['id'] for s in sc if s['status'] == 'error']
sys.exit(0 if len(sc) == want and not err else f'T4: {len(sc)} of {want} scenarios, errors in {err}')" || fail "T4 check"
x $RUN -m eval.voice_eval.t4 summarize --runs "$OUT/t4" --out "$OUT/t4_control.md" > /dev/null || fail "T4 table"
echo "EVAL CHECK OK in $(( $(date +%s) - t0 )) s${EVAL_DRY_RUN:+ (dry run: nothing ran)}. Files: $OUT (run.log, tables.md, cost.md, check-full/, t3/summary.md, t4_control.md)"
