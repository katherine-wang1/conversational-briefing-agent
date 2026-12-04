#!/usr/bin/env bash
# Fail if the evaluated code differs from a freeze tag (PR-12, docs/eval-plan.md § Freeze checklist).
#   scripts/check_freeze.sh eval-v1          # pipeline freeze: newsroom, chief of staff, memory, config
#   scripts/check_freeze.sh eval-v2 voice    # also the voice agent
# Run before every evaluation run; the runner records the commit (git_sha) in each run's manifest.
set -euo pipefail
tag="${1:?usage: check_freeze.sh <tag> [voice]}"
paths=(app/agents/newsroom app/agents/cos app/agents/memory app/agents/prompts app/tools app/sources
       app/llm app/contracts config/agent.yaml config/models.yaml config/beats config/taxonomy.yaml
       config/experiments eval/runner/real.py eval/runner/replay_tools.py eval/sim)
if [ "${2:-}" = "voice" ]; then paths+=(app/agents/voice); fi
git rev-parse -q --verify "refs/tags/$tag" >/dev/null || { echo "no tag $tag"; exit 2; }
if ! git diff --quiet "$tag" -- "${paths[@]}"; then
  echo "Frozen paths differ from $tag:"; git diff --stat "$tag" -- "${paths[@]}"; exit 1
fi
if [ -n "$(git status --porcelain -- "${paths[@]}")" ]; then
  echo "Uncommitted changes in frozen paths:"; git status --short -- "${paths[@]}"; exit 1
fi
echo "OK: frozen paths match $tag"
