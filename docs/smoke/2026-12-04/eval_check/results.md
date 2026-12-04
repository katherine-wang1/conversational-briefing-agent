# Quick check of the evaluation harness on the current agent (F-8), 2026-12-04

`scripts/eval_check.sh` on `main` + the eval tooling (agent as of c148af8: narrative brief, story-level
claim check and repair C8, hold-brief-after-question). One persona (`sim_kate`) × one collected day
(2026-11-27, AI beat) × arm `full`, then the story-level judge (`faithfulness_story`, `openai/gpt-6.2-sol`
on OpenRouter) on the brief's stories, loud checks, and the T1/T2 tables. **A plumbing check, not a
result.** Run files are in `eval/runs/check/` (not committed).

## Result

**Passed** on the second attempt: exit 0, **184 s** wall time, **$0.335**.

| Part | USD |
|---|---|
| Newsroom editor + story notes, 1 day | 0.108 |
| Per user-day: onboarding, C1–C8, voice turns, memory | 0.114 |
| Simulator | 0.003 |
| Story-level judge, 6 stories (67 claims) | 0.111 |
| **Total** | **0.335** |

- Brief: 6 stories, 35 sentences; C8 kept 4 stories and repaired 2.
- Judge: 60 supported, 6 partial, 1 unsupported claim (one day; not a result).
- Session: 6 turns. In the first attempt the agent's answer to a question about Sierra's round ended
  with an offer to search; the session held the brief, the simulator answered with the new `reply` action ("No,
  thanks. Let's keep going.") and the agent resumed the brief with `navigate`.

## Broke and fixed

1. **Judge output truncated** (first attempt, exit 1 at step 2). `faithfulness_story` on gpt-6.2-sol
   hit the 1024-token output cap on all 7 stories (it lists every claim, and part of the cap goes to
   reasoning): invalid JSON after the repair retry. `JudgeSpec` now has a `max_output_tokens`; the
   story judge uses 6000. A probe on one story with both candidates (default and low reasoning)
   used 775–1368 output tokens, all `finish=stop`.
2. **Held briefs** (found by reading the code, before the run). Since VO-11 an answer that ends with
   a question holds the brief with no auto-resume. The simulator can now answer (`reply`, not counted
   as a question) or say "Go on." (a resume command: no model call, no agent turn, so the per-turn tool
   log stays aligned). Unit tests for both paths.
3. **C8 wasn't in the traces.** The day records now keep a summary of the cos trace (C8 story statuses,
   repaired / dropped / replaced stories, C6 swaps, C5 slot targets), which the T2 tables use.

## Baselines on the current pipeline (same day, reused digests)

| Arm | Stories | Sentences | C8 | Wall | USD (user-day) |
|---|---|---|---|---|---|
| `b1_importance_only` | 6 | 36 | 4 kept, 1 lengthened, 1 repaired | 59 s | 0.103 |
| `b5_naive` | 6 | 9 | — (no C5–C8) | 69 s | 0.182 |

Both run without changes. `b5_naive` writes much shorter briefs (one or two sentences a story).

## Live spend in this session

| Run | USD |
|---|---|
| Attempt 1 (run ok, judge failed) | 0.302 |
| Judge probe (1 story × 2 models × 2 reasoning settings) | 0.047 |
| Attempt 2 (passed) | 0.335 |
| b1 and b5 one-day checks | 0.285 |
| **Total** | **0.97** |

## Expected cost of the full suite (from these numbers)

Per user-day: full ≈ $0.12, b1 ≈ $0.10, no-claim-check ≈ $0.10, b5 ≈ $0.18 → 30 user-days × 4 arms
≈ **$15**, plus the newsroom for 6 days ≈ $0.65. The story judge costs ≈ $0.018 a story with gpt-6.2-sol
(≈ $0.010 with gpt-6.1-terra): ≈ 540 stories (full, b5, no-claim-check) ≈ **$10** (sol) or ≈ $5.5 (terra).
That is above the plan's $9 + $3; the judge choice (F-9) halves the judge part if terra agrees as well.

## Personas (final manifests)

`sim_kate` + the 4 test profiles whose hidden interests the collected AI days of Nov 24–29 cover best,
and whose main interests differ from each other and from `sim_kate` (business, frontier labs, agents):

| Persona | Coverage score | Main interest |
|---|---|---|
| `sim_t10` | 1.00 | evals and safety (0.8) |
| `sim_t01` | 0.97 | research methods (RL, reasoning) |
| `sim_t03` | 0.88 | products and apps (enterprise rollouts) |
| `sim_t05` | 0.88 | policy and regulation |

Coverage score: for each hidden interest, the mean number of distinct headlines a day (title + snippet,
Nov 24–29) that name one of its keywords or entities, capped at 5 and weighted by the interest's
weight. Next were `sim_t04` (0.82, business, same main interest as `sim_kate`), `sim_t07` (0.77),
`sim_t02` (0.76). Caveat for the report: several onboarding texts restate the hidden interests, so
relevance partly measures onboarding extraction.

## Hindsight labels after Nov 29

Labels for day d need collected days d..d+2. Dec 2 and Dec 3 (AI beat) were rebuilt and committed
(`eval/days/2026-12-0{2,3}/ai/`), and `eval/labels/coverage_ai_2026-11-16_2026-12-01.jsonl` built:
same k = 2 and the same per-day counts for Nov 16–29 as the committed file; Nov 30: 5 important
stories; Dec 1: 46. Dec 1 was collected live (front pages, Techmeme, HN included), so its count isn't
comparable with the rebuilt days. The final manifests stay on Nov 24–29 and the committed
Nov 16–29 labels.
