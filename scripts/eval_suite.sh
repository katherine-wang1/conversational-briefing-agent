#!/usr/bin/env bash
# The final evaluation in one command (docs/eval-plan.md F-8/F-10). Run on the `eval-final` tag.
#
#   T1 story selection + T2 grounding:
#     1. arm full  (final-full: newsroom + story notes over Nov 24-29, then 5 personas x 6 days)
#     2. arms b1_importance_only, b5_naive in parallel (reuse full's digests)
#     3. story-level judge (faithfulness_story) on a stratified sample of stories (persona x day, fixed
#        seed, EVAL_T2_PER_ARM=60 per arm): full final, full pre-C8 (drafts recorded by the harness;
#        measures the claim check, paired) and b5 final; with two judges when the two-judge calibration
#        (eval/analysis/select_judge.py) found their kappa below 0.6
#     4. checks, then tables into report/tables/ (numbers only, no prose)
#   T3 spoken answers (eval.voice_eval.t3): both arms on all questions -> eval/runs/final-t3/, graded by
#     the qa judge -> report/tables/t3_answers.md
#   T4 conversation control (eval.voice_eval.t4): all scenarios (28 on eval-final) 3 times (the voice model varies run
#     to run) -> eval/runs/final-t4-r{1,2,3}/, pass rate per scenario across the runs ->
#     report/tables/t4_control.md
#
#   scripts/eval_suite.sh                       # everything
#   EVAL_TAG=eval-final scripts/eval_suite.sh   # also refuse to run if frozen paths differ from the tag
#   EVAL_SKIP_VOICE=1 scripts/eval_suite.sh     # T1/T2 only
#   EVAL_DRY_RUN=1 scripts/eval_suite.sh        # print the commands and the projected cost, spend nothing
#   EVAL_STAGE=pilot scripts/eval_suite.sh      # the arms, then T2 judges on 10 stories per arm
#                                               # (EVAL_PILOT_PER_ARM): measured judge cost, projected to
#                                               # 40 and 60 per arm; stop. Then rerun without EVAL_STAGE.
#   EVAL_T2_SECOND_JUDGE= scripts/eval_suite.sh  # T2 with one judge only (the role's)
#
# Judges: the `judge.faithfulness_story` (T2) and `judge.qa` (T3) roles in config/models.yaml
# (openai/gpt-6.2-sol); T2's second judge is EVAL_T2_SECOND_JUDGE (default google/gemini-4-hydrogen:
# the 2026-12-04 calibration gave inter-judge kappa 0.40 on story sentences, 0.36 after the rubric fix
# (faithfulness_story v2; agreement 0.76 -> 0.89, few flags left), below 0.6, so T2 is graded by both;
# see eval/labels/final/judge_disagreement_analysis.md. T3 answers agreed at kappa 0.70, so one judge).
# Re-running resumes: an arm whose run finished (eval/runs/<run>/summary.json) is not run again; delete
# eval/runs/<run>/ to redo it. T3 resumes per answer and is regraded only if the judge model changed; a
# T4 run with results.json is not run again. T2 judging is cached. Needs OPENROUTER_API_KEY and
# SEARCH_API_KEY; no Anthropic key is used (all calls go through OpenRouter).
# Expect ~$23 and 1-2 h: T1/T2 arms ~$12.7 (full $3.6 + newsroom $0.65, b1 $3.0, b5 $5.4), T2 judges
# ~$8.7 (3 samples x 60 stories: sol $3.1 + gemini $5.5; ~$3.1 with one judge), T3 ~$1, T4 ~$0.15.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
[ -x "$PY" ] || { python3 -m venv .venv && .venv/bin/pip install -q -c constraints.txt -e ".[dev,newsroom]"; }
: "${EVAL_DRY_RUN:=}"
[ -n "$EVAL_DRY_RUN" ] || : "${OPENROUTER_API_KEY:?set OPENROUTER_API_KEY}"
export PYTHONPATH=.
RUNS=eval/runs
TABLES=report/tables
LABELS=eval/labels/coverage_ai_2026-11-16_2026-12-01_v2.jsonl  # independent publishers, k = 2
KATE=eval/labels/final/labels_importance_kate.jsonl  # T1 human check: Kate's importance tiers
RUN="env -u ANTHROPIC_API_KEY -u CLAUDE_API_KEY $PY"
M=eval/runner/manifests
fail() { echo "EVAL SUITE FAILED: $*" >&2; exit 1; }
exec 3>&2  # dry-run lines go to the original stderr, past any redirect of the step
x() { if [ -n "$EVAL_DRY_RUN" ]; then echo "   + $*" >&3; else "$@"; fi; }  # run, or print in a dry run
done_or_dry() { [ -z "$EVAL_DRY_RUN" ] && [ -f "$1" ]; }  # a finished step's output (never in a dry run)
role_model() {  # the model of a judge role in config/models.yaml (OpenRouter only)
  $PY -c "from app.config import loader; r = loader.models().for_role('$1')
assert r.provider == 'openrouter', f'$1 is on {r.provider}, not openrouter'; print(r.model)"
}
t0=$(date +%s)
T2_PER_ARM="${EVAL_T2_PER_ARM:-60}"
T2_SECOND_JUDGE="${EVAL_T2_SECOND_JUDGE-google/gemini-4-hydrogen}"

if [ -n "${EVAL_TAG:-}" ]; then
  x scripts/check_freeze.sh "$EVAL_TAG" voice || fail "frozen paths differ from $EVAL_TAG"
fi
mkdir -p "$RUNS/logs" "$TABLES"

run_arm() {  # run_arm <manifest-stem> <run_id>
  if done_or_dry "$RUNS/$2/summary.json"; then echo "   $2: already ran (delete $RUNS/$2/ to redo)"; return 0; fi
  x $RUN -m eval.runner run --manifest "$M/$1.yaml" --agent eval.runner.real:factory \
    --sim-client eval.runner.real:sim_client > "$RUNS/logs/$2.log" 2>&1
}

search_alive() {  # search_alive <run_id>: fail if every live search came back empty (dead search key)
  x $PY -c "import json, sys
r = json.load(open('$RUNS/$1/summary.json')).get('replay') or {}
live = (r.get('searches') or 0) - (r.get('search_cache_hits') or 0)
got = sum(r.get(k) or 0 for k in ('hits_kept', 'hits_dropped_later', 'hits_dropped_undated'))
sys.exit(f'$1: {live} live searches, no hits at all (search key over its limit?)' if live > 0 and got == 0 else 0)"
}

# ---- T1 / T2 ------------------------------------------------------------------------------------
echo "== 1/5 arm full (newsroom + notes for Nov 24-29, then 5 personas x 6 days)"
run_arm final-full final-full || { tail -30 "$RUNS/logs/final-full.log"; fail "final-full"; }
search_alive final-full || fail "search returned nothing in final-full"

echo "== 2/5 arms b1, b5 (in parallel)"
pids=()
for a in b1 b5; do run_arm "final-$a" "final-$a" & pids+=("$!"); done
rc=0
for i in 0 1; do wait "${pids[$i]}" || { rc=1; echo "   arm ${i} failed"; }; done
for a in b1 b5; do [ -n "$EVAL_DRY_RUN" ] || [ -f "$RUNS/final-$a/summary.json" ] || echo "   see $RUNS/logs/final-$a.log"; done
[ "$rc" = 0 ] || fail "an arm failed (logs in $RUNS/logs/)"
for a in b1 b5; do search_alive "final-$a" || fail "search returned nothing in final-$a"; done

STORY_JUDGE=$(role_model judge.faithfulness_story) || fail "judge.faithfulness_story role"
T2_JUDGES=("$STORY_JUDGE"); [ -z "$T2_SECOND_JUDGE" ] || T2_JUDGES+=("$T2_SECOND_JUDGE")
if [ "${EVAL_STAGE:-}" = "pilot" ]; then
  # Measure what judging really costs before committing to a sample size: judge a small sample (a subset
  # of every larger one, same seed), print the measured spend and its projection, and stop. The full run
  # reuses the pilot's judge calls through the cache, so the pilot is not paid twice.
  PILOT="${EVAL_PILOT_PER_ARM:-10}"
  echo "== pilot: T2 judges on $PILOT stories per arm (${T2_JUDGES[*]}), then stop"
  x $RUN -m eval.analysis.judge_runs --runs final-full final-b5 --models "${T2_JUDGES[@]}" --per-arm "$PILOT" \
    --project-to 40 60 || fail "pilot judging"
  echo "Pilot done. Pick EVAL_T2_PER_ARM, then run the suite again without EVAL_STAGE (the arms are not rerun)."
  exit 0
fi
echo "== 3/5 judge: story-level faithfulness on $T2_PER_ARM sampled stories per arm (${T2_JUDGES[*]})"
x $RUN -m eval.analysis.judge_runs --runs final-full final-b5 --models "${T2_JUDGES[@]}" --per-arm "$T2_PER_ARM" \
  || fail "judging"

echo "== 4/5 checks"
x $RUN -m eval.analysis.check_run --run final-full --run final-b5 --judged || fail "checks (judged arms)"
x $RUN -m eval.analysis.check_run --run final-b1 || fail "checks (b1)"

echo "== 5/5 tables -> $TABLES/"
x $RUN -m eval.analysis.compare_arms --runs final-full final-b1 final-b5 --ref final-full --labels "$LABELS" \
  --kate-labels "$KATE" --group t1 --out "$TABLES/t1_selection.md" \
  --exclude final-b5=relevance,importance_recall,topic_entropy \
  --exclude-note "b5 picks stories by open web search, outside the newsroom pool the labels and subtopics are defined on: its stories carry no subtopics and no candidate URLs, so subtopic relevance, coverage-label importance recall (URL match) and topic entropy can't be computed for it. Kate-label recall falls back to headline matching and is measured." \
  > /dev/null || fail "T1 table"
x $RUN -m eval.analysis.compare_arms --runs final-full final-full:pre_c8 final-b5 --ref final-full \
  --group t2 --out "$TABLES/t2_grounding.md" > /dev/null || fail "T2 table"
if [ -n "$T2_SECOND_JUDGE" ]; then
  x $RUN -m eval.analysis.compare_arms --runs final-full final-full:pre_c8 final-b5 --ref final-full \
    --group t2 --judge-suffix ".${T2_SECOND_JUDGE//\//_}" --out "$TABLES/t2_grounding_judge2.md" > /dev/null \
    || fail "T2 table (second judge)"
fi
x $RUN -m eval.analysis.c8_targeted --run final-full --models "${T2_JUDGES[@]}" \
  --out "$TABLES/t2_c8_targeted.md" > /dev/null || fail "C8 targeted judging"  # every C8-changed story, pre and post
x $RUN -m eval.analysis.run_costs --runs final-full final-b1 final-b5 --out "$TABLES/cost_t1_t2.md" > /dev/null
echo "   T1/T2 done in $(( $(date +%s) - t0 )) s: $TABLES/t1_selection.md, t2_grounding.md, cost_t1_t2.md"

# ---- T3 / T4 (eval/voice_eval) -------------------------------------------------------------------
T3=$RUNS/final-t3
T4_RUNS=(1 2 3)
t3_table() {
  { echo "# T3 spoken answers (generated by scripts/eval_suite.sh from $T3; judge $QA_JUDGE)"; echo
    cat "$T3/summary.md"; echo; echo "Per answer: $T3/results.csv, $T3/graded.jsonl"; } > "$TABLES/t3_answers.md"
}
t3_graded_with() {  # the T3 run is already graded by this judge model
  done_or_dry "$T3/summary.json" && $PY -c "import json, sys
sys.exit(json.load(open('$T3/summary.json')).get('judge_model') != '$1')"
}
t3_check_run() {  # the run finished every answer (no spend-cap stop, no failed rows)
  $PY -c "import json, sys
m = json.load(open('$T3/run_meta.json'))
rows = [json.loads(x) for x in open('$T3/answers.jsonl') if x.strip()]
ok = {(r['id'], r['arm']) for r in rows if 'failed' not in r}
bad = sorted({(r['id'], r['arm']) for r in rows if 'failed' in r} - ok)
if m.get('stopped') or bad:
    sys.exit(f'stopped: {m.get(\"stopped\")}; failed: {bad}')"
}
if [ -n "${EVAL_SKIP_VOICE:-}" ]; then
  echo "== T3/T4 skipped (EVAL_SKIP_VOICE set)"
else
  QA_JUDGE=$(role_model judge.qa) || fail "judge.qa role"
  echo "== T3 spoken answers: both arms, all questions -> $T3 (judge $QA_JUDGE)"
  x $RUN -m eval.voice_eval.t3 run --out "$T3" --spend-cap 3 > "$RUNS/logs/final-t3.log" 2>&1 \
    || { tail -30 "$RUNS/logs/final-t3.log"; fail "T3 run"; }
  x t3_check_run || fail "T3 run incomplete (rerun: it resumes and retries failed answers; log $RUNS/logs/final-t3.log)"
  if t3_graded_with "$QA_JUDGE"; then echo "   T3 already graded with $QA_JUDGE"
  else x $RUN -m eval.voice_eval.t3 grade --run "$T3" --judge-model "$QA_JUDGE" > "$RUNS/logs/final-t3-grade.log" 2>&1 \
    || { tail -30 "$RUNS/logs/final-t3-grade.log"; fail "T3 grade"; }
  fi
  x t3_table || fail "T3 table"
  x $RUN -m eval.analysis.t3_paired --run "$RUNS/final-t3" --out "$TABLES/t3_paired.md" > /dev/null || fail "T3 paired"
  echo "== T4 conversation control: ${#T4_RUNS[@]} runs of the T4 scenarios"
  t4_dirs=()
  for i in "${T4_RUNS[@]}"; do
    d="$RUNS/final-t4-r$i"; t4_dirs+=("$d")
    if done_or_dry "$d/results.json"; then echo "   run $i: already ran (delete $d/ to redo)"; continue; fi
    x $RUN -m eval.voice_eval.t4 run --out "$d" --spend-cap 1 > "$RUNS/logs/final-t4-r$i.log" 2>&1 \
      || { tail -30 "$RUNS/logs/final-t4-r$i.log"; fail "T4 run $i"; }
  done
  x $RUN -m eval.voice_eval.t4 summarize --runs "${t4_dirs[@]}" --out "$TABLES/t4_control.md" > /dev/null \
    || fail "T4 table"
  echo "   T3/T4 done: $TABLES/t3_answers.md, $TABLES/t4_control.md"
fi
if [ -n "$EVAL_DRY_RUN" ]; then
  $PY -c "from eval.analysis.judge_runs import estimate_judging
j = estimate_judging([m for m in '${T2_JUDGES[*]:-}'.split() if m], $T2_PER_ARM)
arms, t3, t4 = 12.7, 1.0, 0.15
print(f'   projected: arms \${arms:.1f} + T2 judges \${j:.1f} + T3 \${t3:.1f} + T4 \${t4:.2f} = \${arms + j + t3 + t4:.1f}')"
fi
echo "EVAL SUITE OK in $(( $(date +%s) - t0 )) s${EVAL_DRY_RUN:+ (dry run: nothing ran)}"
