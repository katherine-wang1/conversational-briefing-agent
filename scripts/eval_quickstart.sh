#!/usr/bin/env bash
# Reproduce one example from the evaluation (README § Reproducing the evaluation).
#   scripts/eval_quickstart.sh grade   # no key: grade the committed smoke run with the evaluation's graders
#   scripts/eval_quickstart.sh run     # OPENROUTER_API_KEY: run one simulated user-day on the real agent
#                                      # (~4 min, ~$0.20), then grade it
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
[ -x "$PY" ] || { python3 -m venv .venv && .venv/bin/pip install -q -c constraints.txt -e ".[dev,newsroom]"; }
LABELS=eval/labels/coverage_ai_2026-11-16_2026-12-01_v2.jsonl  # independent publishers, k = 2
case "${1:-grade}" in
  grade)
    RUNS=docs/smoke/2026-12-01/eval_smoke
    echo "Grading the committed run in $RUNS/run (no model calls)"
    TMP=$(mktemp -d) && cp -r "$RUNS/run" "$TMP/smoke-full-s1" && cp -r "$RUNS/digests" "$TMP/smoke-full-s1-digests"
    $PY -m eval.analysis.compare_arms --runs smoke-full-s1 --ref smoke-full-s1 --runs-dir "$TMP" \
      --ledger "$RUNS/agent_ledger.jsonl" --labels "$LABELS" --resamples 200
    ;;
  run)
    : "${OPENROUTER_API_KEY:?set OPENROUTER_API_KEY (openrouter.ai -> Keys)}"
    rm -rf eval/runs/quickstart-full eval/runs/quickstart-full-digests  # traces append: start clean each time
    env -u ANTHROPIC_API_KEY PYTHONPATH=. $PY -m eval.runner run --manifest eval/runner/manifests/quickstart.yaml \
      --agent eval.runner.real:factory --sim-client eval.runner.real:sim_client
    $PY -m eval.analysis.compare_arms --runs quickstart-full --ref quickstart-full --labels "$LABELS" --resamples 200
    echo "Run files: eval/runs/quickstart-full/ (brief, simulated session, memory snapshot per day)"
    ;;
  *) echo "usage: $0 [grade|run]"; exit 2;;
esac
