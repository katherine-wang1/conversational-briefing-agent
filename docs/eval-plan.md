# Evaluation plan (final, 2026-12-04)

The single tracker for the final evaluation. Replaces the 2026-12-01 plan on
`claude/determined-mendel-wh00ev` (history only; its tooling is reused, its scope is not). Product work
stays in `docs/plan.md`.

## What we're evaluating

The agent as it is now, not the proposal's original claims. It does four things worth testing:

1. **Picks stories for one person**: one big-news story, four from their interests, one outside them.
2. **Tells each story as a cited paragraph** and checks and repairs each story (C8) before it is spoken.
3. **Answers spoken questions from its sources**: the brief's packs, a stored set of ~20 ready
   stories (`get_story`), quick search.
4. **Runs a conversation**: interrupt anywhere, hold the brief while a question is open, resume at the
   right sentence, take interest edits by voice.

**Thesis:** on replayed news days and on Kate's real questions, the agent picks more relevant stories
than simpler baselines, says only what its sources support, and handles the conversation correctly;
the error analysis shows where each of these breaks.

What the course grades (cs329z.stanford.edu/project.html): Results 10/25 need a meaningful set of tasks,
baselines or comparisons, and an error analysis; Reproducibility 5/25 means graders run one example from
the README. Simulated users, ablations, cost and human labels are not required.

## Tasks

| Task | Comparison | Metric | Graded by | n |
|---|---|---|---|---|
| **T1 Story selection** | `full` vs `b1_importance_only` vs `b5_naive` | relevance to the persona's hidden interests; share of hindsight-important stories (importance recall); topic diversity | code | 5 personas × 6 days × 3 arms = 90 briefs |
| **T2 Grounding** | `full` vs `b5_naive`; `full` vs `full` with `claim_check: false` (same days) | unsupported / partial claims per story; stories repaired or dropped by C8 | story-level judge (`faithfulness_story`), validated on Kate's labels | ~180 stories |
| **T3 Spoken answers** | current voice agent vs a brief-plus-search baseline, both run now on the same fixed context | answer grounded in its sources; answered vs deflected ("I can search…" without searching); claimed an action with no tool call | judge (`qa`, validated on Kate's labels) + code | ~35 of Kate's real questions |
| **T4 Conversation control** | a written spec of correct behaviour (pass/fail) | pass rate per behaviour | code on session events | ~15 scripted conversations, real voice model |
| **Error analysis** | — | failures sorted into `docs/failure-taxonomy.md`, with counts | Claude sorts; Kate reviews and picks 2–3 worked examples | everything above + Kate's real sessions |

### T1 Story selection
- **Arms:** `full`; `b1_importance_only` (newsroom top stories, no personalisation); `b5_naive` (one model
  call with search and the profile text writes the brief). Configs in `config/experiments/`.
- **Data:** AI beat, collected days **Nov 24–29** (they have hindsight labels). Add later days only if
  their labels can be built (labels need two days after the day).
- **Personas:** `sim_kate` + 4 test profiles from `eval/sim/profiles/panel_v1/`. Their hidden interest
  weights are the relevance ground truth. Each day's simulated session stays on (cheap) so memory and
  the stored set evolve as in use, but its metrics aren't headline results.
- **Metrics:** relevance (code, `eval/graders/selection.py`); importance recall against coverage labels
  (`eval/tasks/coverage_labels.py`, ≥ 2 domains within 48 h); topic diversity.
- **Caveat for the report:** if a persona's onboarding text restates its hidden weights, relevance
  partly measures onboarding extraction.

### T2 Grounding
- **Arms:** `full`, `b5_naive`, and `full_no_claim_check` (`claim_check: false`, same days and personas),
  so the claim check's effect is measured directly (traces don't keep the full pre-repair draft).
- **Judge:** story-level `faithfulness_story` (the narrative brief's sentences can't be judged alone).
- **Judge model:** a different model family from the agent. The writer and repair are Sonnet 5.5 and the
  claim check is Haiku 5.5, so no Anthropic judge. Candidates `openai/gpt-6.2-sol` and
  `openai/gpt-6.1-terra` (OpenRouter); pick the cheaper one whose agreement with Kate's labels is about
  as good as the best (report accuracy and κ).

### T3 Spoken answers
- **Questions:** Kate's real questions from the session exports in `docs/feedback/` (the run folders of
  Dec 1–3; `2026-12-02-ab` and `2026-12-02-narrative-days` are brief experiments, not conversations).
- **Fixed context per question:** that export's brief, source packs, stored set and story notes, and the
  conversation up to the question.
- **Arms, both run now on the frozen tag:**
  - `voice_full`: the voice agent as built (packs, stored set, `get_story`, quick search).
  - `voice_baseline`: same voice model, the brief's text plus plain search only; no packs, stored set
    or `get_story`.
- **The logged answers are not a comparison.** They came from several agent versions with different
  briefs and live search. They're used only in the error analysis, labelled with the date and commit.
- **Code checks:** offered to search but didn't; claimed an action (saved, bookmarked, updated) with no
  matching tool call.

### T4 Conversation control
About 15 scripted conversations in text mode against the real voice model, each checked in code:

| Behaviour | Example script |
|---|---|
| Interrupt pauses the brief; answer comes back; brief resumes at the start of the interrupted sentence | interrupt mid-story 2, ask a detail question |
| Hold while the agent's question is open | answer ends "want me to look into that?"; nothing resumes until the listener replies |
| Bare "yes" / "sure" / "no" answers the agent's last question, never counts as an interruption | "sure" after an offer to search |
| "Go on" / "keep going" resumes | after an answer |
| Quiet after a closed answer resumes | no reply after a statement-ending answer |
| Interest edits by voice change memory | "more on agent evaluation", "drop chip stocks"; check the interest weights |
| Stop and later resume from the same place | stop mid-story, resume |
| Navigation | "skip this one", "go back" |

The exact set follows the behaviour on the frozen tag; if Kate changes hold/resume rules, the spec
changes with it.

### Error analysis
- Sources: failures from T1–T4 on the frozen tag, plus Kate's real sessions (labelled by version).
- Claude sorts failures into `docs/failure-taxonomy.md` with counts per category; Kate reviews and picks
  2–3 worked examples. For a failure seen in a real session, say whether the frozen agent still fails
  the matching T4 script.

## Out of scope (state in the report)

Memory learning against hidden weights (circular with a simulator that states preferences; T4 covers
voice edits instead), prompt injection, follow-up research, ablations `a1`–`a3`, `b2`, `b3`, `b4`,
voice latency arms (real latency is quoted from Kate's live logs, descriptively), multiple seeds,
model bake-off, the Aug–Oct Wayback replay, energy and physical-AI beats.

## Human labels (Kate, ~40 min)

| Batch | Items | Used for | Time |
|---|---|---|---|
| L-story | 30 brief stories with their source passages, from Kate's Dec 2–3 exports: label each sentence supported / partial / unsupported | choosing and validating the T2 judge | ~25 min |
| L-answer | 15 voice answers with the sources they had: grounded / partly / not; answered vs deflected | validating the T3 judge | ~10 min |
| Examples | 2–3 worked examples from the sorted failures | error analysis | ~5 min |

Labels come from a slightly earlier agent version than the frozen tag. They validate the judge, not
the agent, so this is fine; say so in the report. Labelling page: see the tracker.

## Statistics

- T1: 30 paired user-days per arm; paired cluster bootstrap over personas (`eval/analysis/compare_arms.py`).
  A gap against `b5_naive` should show; a small gap against `b1` may not. Say so.
- T2: per-story rates with bootstrap CIs; paired across arms on the same days.
- T3, T4: descriptive at n ≈ 35 and 15.

## Reproducibility

- `scripts/eval_quickstart.sh grade`: grades the committed frozen run, no API key.
- `scripts/eval_quickstart.sh run`: one persona on one committed day, `full` arm, then grading (~$0.15).
- README § Reproducing the evaluation, checked from a clean clone.

## Cost (OpenRouter)

| Item | Estimate |
|---|---|
| Newsroom + notes, AI beat, 6 days (shared by arms) | ~$1 |
| T1/T2 briefs: `full`, `b1`, `b5`, `full_no_claim_check` | ~$9 |
| Judges (T2 stories, T3 answers) | ~$3 |
| T3 replay, T4 scripts | ~$1.5 |
| Trial runs, quick checks, judge selection | ~$3 |
| **Total** | **~$17** |

## Freeze

- Kate's last agent change: **Sat Dec 5, evening.** Then merge to `main` and tag `eval-final`.
- Frozen: `app/` (agents, prompts, tools, llm, contracts), `config/` agent and model roles,
  `eval/runner/real.py`, `eval/runner/replay_tools.py`, `eval/sim`. Not frozen: `web/`, docs,
  `eval/graders`, `eval/analysis` (changing a grader means regrading, never rerunning the agent).
- If something must change after the tag: fix, tag `eval-final.1`, rerun every arm it touches.
- Until then, `scripts/eval_check.sh` (~$1, ~10 min) confirms the harness still runs on the current
  agent after a change. Tell Claude about changes to the agent's entry points (newsroom run, per-user
  pipeline, voice session) or to hold/resume behaviour.

## Tracker

| ID | Task | Owner | Status |
|---|---|---|---|
| F-1 | This plan | Claude | done |
| F-2 | Labelling batch (L-story, L-answer) and labelling page | Claude | doing |
| F-3 | Bring the eval tooling from `claude/determined-mendel-wh00ev` onto current `main`; resolve conflicts (`specs.py`, `from_run.py`, `models.yaml`) | Claude | done (`eval/runner/real.py`: held briefs, story-level C8 in traces) |
| F-4 | Judges: story-level faithfulness wired into grading; OpenAI judge candidates; judge selection script | Claude | done (`eval/analysis/judge_runs.py`, `select_judge.py`) |
| F-5 | `full_no_claim_check` arm; T1/T2 manifests (5 personas × Nov 24–29) | Claude | done (`config/experiments/full_no_claim_check.yaml`, `eval/runner/manifests/final-*.yaml`) |
| F-6 | T3 question replay (`voice_full` vs `voice_baseline`) from the exports, plus code checks | Claude | open |
| F-7 | T4 scripted conversation suite | Claude | open |
| F-8 | One command for the whole suite (`scripts/eval_suite.sh`) and the quick check (`scripts/eval_check.sh`); trial run on the current agent | Claude | done (`docs/smoke/2026-12-04/eval_check/results.md`) |
| K-1 | Label L-story and L-answer (~35 min) | Kate | open |
| K-2 | Last agent change, merge, tag `eval-final` (Sat Dec 5 evening) | Kate | open |
| F-9 | Choose the judge from Kate's labels | Claude | after K-1 |
| F-10 | Full suite on `eval-final`, grading, tables and figures | Claude | after K-2 |
| F-11 | Error analysis first pass | Claude | after F-10 |
| K-3 | Pick 2–3 worked examples (~5 min) | Kate | after F-11 |
| F-12 | Quick-start pointed at the frozen run; README checked from a clean clone | Claude | after F-10 |

Report: Kate writes it (course rule: AI may not write project reports). Claude supplies numbers,
tables, figures and evidence on request; the AI-use disclosure says so.
