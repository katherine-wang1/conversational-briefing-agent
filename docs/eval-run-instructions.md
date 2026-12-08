# Running the final evaluation (handoff for a fresh agent)

You are running the final evaluation of this repository's agent (a spoken news briefing agent, CS329Z
final project). The code is **frozen**. Your job is to run the evaluation suite in three stages, save the
results to git after each stage, and report numbers back. Kate (the user) decides the T2 sample size
after stage 2: stop there and ask her.

Read first: `docs/eval-plan.md` (what each task measures, tracker, costs). The suite itself is
`scripts/eval_suite.sh`; its header comment documents every option.

## Ground rules

- **Never change frozen paths.** `scripts/check_freeze.sh eval-final voice` lists them: `app/agents/*`
  (newsroom, cos, memory, prompts, voice), `app/tools`, `app/sources`, `app/llm`, `app/contracts`,
  `config/agent.yaml`, `config/models.yaml`, `config/beats`, `config/taxonomy.yaml`, `config/experiments`,
  `eval/runner/real.py`, `eval/runner/replay_tools.py`, `eval/sim`. If a run fails because of the
  agent itself, **stop and report**: do not patch it (a fix means a new tag `eval-final.1` and rerunning
  every arm it touches, which is Kate's call).
- Graders and analysis (`eval/graders`, `eval/analysis`, `scripts/`) are not frozen. Fix a clear harness
  bug there only if it blocks the run, say exactly what you changed, and add or adjust a unit test.
  Changing a grader means regrading, never rerunning the agent.
- **Never delete `eval/runs/<run>/` to "retry".** The suite resumes: a finished arm
  (`eval/runs/<run>/summary.json`) is not rerun, T3 resumes per answer, a T4 run with `results.json` is
  skipped, and judge calls are cached in `eval/runs/judge_cache.sqlite`. Rerunning the same command is
  the retry.
- Option B (planner/speaker voice) is **out of scope**. Its branch is not merged; ignore it.
- Real money: OpenRouter + Tavily on Kate's keys. Do not run anything beyond the three stages below
  without asking.
- No Anthropic key is used; the scripts unset `ANTHROPIC_API_KEY` for every eval call.

## 0. Setup and preflight (free)

1. Code. The frozen code is `main` at `8512f48` (or later commits that touch only non-frozen files).
   This doc and the judge changes it relies on came in commit `34c694c` (branch
   `claude/nifty-hawking-r6fagi`). Check you have them:
   ```bash
   git fetch origin
   git merge-base --is-ancestor 34c694c HEAD && echo "have it"
   ```
   If not, merge `origin/claude/nifty-hawking-r6fagi` into your working branch (fast-forward from `main`).
2. Tag. The suite checks frozen paths against the tag `eval-final`.
   ```bash
   git fetch --tags origin
   git rev-parse eval-final
   ```
   If the tag is missing (Kate pushes it herself; sessions may not be able to push tags), create it
   locally on the frozen commit and tell Kate: `git tag eval-final 8512f48`.
3. Environment: `OPENROUTER_API_KEY`, `SEARCH_API_KEY` and `SEARCH_PROVIDER=tavily` must be set (check
   names only, never print values). Create the venv and the runs folder:
   ```bash
   python3 -m venv .venv && .venv/bin/pip install -q -e ".[dev,newsroom]"
   mkdir -p eval/runs
   ```
4. Checks, all must pass:
   ```bash
   PYTHONPATH=. .venv/bin/python -m pytest tests/unit -q   # expect ~883 passed
   scripts/check_freeze.sh eval-final voice          # "OK: frozen paths match eval-final"
   EVAL_TAG=eval-final EVAL_DRY_RUN=1 scripts/eval_suite.sh   # prints the plan, spends nothing
   ```

Long commands: run them in the background with output to a log file and wait for them to exit; do not
poll in a tight loop. Arms take up to ~1 h; a single command should stay under ~2 h (the suite's stages
keep it there, and it resumes if interrupted).

## 1. Quick check (~$0.55, ~5 min)

```bash
scripts/eval_check.sh 2>&1 | tee eval/runs/logs-eval_check.txt
```
One persona × one day × arm `full`, the story judge on final and pre-C8 stories, 2 T3 questions, one T4
run. It must end with exit 0 and no `PROBLEM` lines. If it fails, stop and report the failing step and
the log tail. Its output goes to `eval/runs/check/<UTC time>/`.

## 2. Arms + T2 pilot (~$13 arms + ~$0.5–1 pilot), then STOP

```bash
EVAL_TAG=eval-final EVAL_STAGE=pilot scripts/eval_suite.sh 2>&1 | tee eval/runs/logs-stage2.txt
```
- Runs arm `final-full` (newsroom + story notes for Nov 24–29, then 5 personas × 6 days), then
  `final-b1` and `final-b5` in parallel (they reuse full's digests). Per-arm logs in `eval/runs/logs/`.
- Then both T2 judges (`openai/gpt-6.2-sol`, `google/gemini-4-hydrogen`) on 10 sampled stories per arm
  and stops. It prints `T2 pilot: ... measured $X` per judge and `projected at --per-arm 40 / 60`.
  The pilot's stories are a subset of every larger sample (same seed), so stage 3 reuses those calls.
- If an arm fails: rerun the same command once (it resumes). If it fails again, stop and report the
  log tail from `eval/runs/logs/final-<arm>.log`.

Save to git (section "Saving results"), then **report to Kate and wait**:
- arm spend (`PYTHONPATH=. .venv/bin/python -m eval.analysis.run_costs --runs final-full final-b1 final-b5`),
- the pilot's measured judge cost and both projections,
- from the pilot's pre-C8 file, how many drafts reused the final grade:
  `eval/runs/final-full/judged/faithfulness_story_pre_c8.json` → `sample.reused_from_final` / `sample.judged`,
- anything odd (failed days, empty briefs, warnings in the logs).

Ask her: `EVAL_T2_PER_ARM` 60 (default; CI ≈ ±0.12 on a story share) or 40 (≈ ±0.15, cheaper). Both
judges stay in either case.

## 3. The rest of the suite (after Kate picks N)

```bash
EVAL_TAG=eval-final EVAL_T2_PER_ARM=<N> scripts/eval_suite.sh 2>&1 | tee eval/runs/logs-stage3.txt
```
Arms are skipped (already ran). Then: T2 judges on N stories per arm × 3 samples (full final, full
pre-C8, b5) with both judges; checks; tables; T3 (both arms on Kate's ~35 questions, `qa` judge sol,
spend cap $3); T4 (17 scenarios × 3 runs, spend cap $1 each). Ends with `EVAL SUITE OK`.
If T3 stops on its spend cap or with failed answers, rerun the same command (it resumes and retries).

Outputs:
- `report/tables/t1_selection.md`, `t2_grounding.md`, `t2_grounding_judge2.md` (gemini, the T2
  headline judge per the eval plan; sol is the strict reading), `cost_t1_t2.md`, `t3_answers.md`,
  `t4_control.md`
- `eval/runs/final-full/judged/c8_effect.json` (paired pre vs post claim check)
- `eval/runs/final-t3/`, `eval/runs/final-t4-r{1,2,3}/`

Save to git, then report: the headline numbers from each table (T1: relevance, importance recall,
Kate's-label recall per arm with CIs; T2: stories with any unsupported claim per arm and pre vs post C8,
both judges; T3: correct and supported, deflections, unbacked action claims per arm; T4: pass rate per
scenario), total spend, and anything that looks wrong. Do not write report prose: the course forbids AI
writing the report; Kate writes it from the tables.

## Saving results (after stages 1, 2 and 3)

The container is temporary and `eval/runs/` and `report/` outputs may be gitignored (`eval/runs/` and
`*.sqlite` are). Commit them to your session's working branch with `git add -f`:
```bash
du -sh eval/runs/* report 2>/dev/null
git add -f report/tables eval/runs/final-* eval/runs/check eval/runs/logs eval/runs/logs-*.txt \
  eval/runs/*_ledger.jsonl
git add -f eval/runs/judge_cache.sqlite   # only if under ~50 MB: lets a later session resume for free
git commit -m "Eval run on eval-final: <stage>"
git push -u origin <your branch>
```
Leave out any single file over ~50 MB (list it in the commit message instead). Never commit `.env` or
anything with a key in it; grep the staged diff for `sk-` / `api_key` before committing.

## Known facts that save time

- Costs per user-day (2026-12-04 check): full $0.12, b1 $0.10, b5 $0.18; newsroom + notes ~$0.11/day.
  Judge per story: sol ~$0.017, gemini ~$0.031 (full-agent stories; b5's 1–2 sentence stories cost less).
- gemini runs at reasoning effort medium (`JUDGE_PARAMS` in `eval/analysis/judge_runs.py`); a judge call
  that hits its output cap is retried once by the harness.
- `b5_naive` briefs are short (one or two sentences a story) by design, not a bug.
- T1 caveat already documented: the rebuilt days' story pool is mostly Google News keyword hits.
- Kate's importance labels: `eval/labels/final/labels_importance_kate.jsonl`; coverage labels v2:
  `eval/labels/coverage_ai_2026-11-16_2026-12-01_v2.jsonl` (k = 2 headline, k = 3 sensitivity).
