# Voice eval trial run (F-6 T3, F-7 T4), 2026-12-04

Agent: `main` + `docs/eval-plan.md` (84a3b66), harness commits a7d6460 / a0bfd9f. Voice model
`voice.turn` = `anthropic/claude-haiku-5.5` (dev_default), OpenRouter. Judge `openai/gpt-6.2-sol`.
Search live (the configured provider). Code: `eval/voice_eval/`, tests `tests/unit/eval/voice_eval/`.

## Commands

```
python -m eval.voice_eval.t3 extract        # once; items + contexts are committed
python -m eval.voice_eval.t3 run   --out docs/smoke/2026-12-04/voice_eval/t3 --ids t3-005,t3-011,t3-023,t3-031,t3-034 --spend-cap 0.5
python -m eval.voice_eval.t3 grade --run docs/smoke/2026-12-04/voice_eval/t3 --judge-model openai/gpt-6.2-sol
python -m eval.voice_eval.t4 run   --out docs/smoke/2026-12-04/voice_eval/t4 --spend-cap 1
```

## Cost and time

| step | calls | cost (USD) | wall |
|---|---|---|---|
| T3 run, 5 questions x 2 arms | 12 voice rounds, 2 live searches | 0.026 | 21 s |
| T3 grade (qa judge), graded twice while fixing the evidence builder | 20 | 0.198 (0.096 per grading) | ~15 s |
| T4 run, 17 scenarios (this folder) | 19 voice rounds | 0.031 | 17 s |
| Other trial runs (first T4 run, offer-question fix rerun, T4 on Kate's branch, 1-question smoke) | | ~0.09 | |
| **Total live spend** | | **~0.35** | |

Projected for the full suite: T3 37 questions x 2 arms ~0.25 voice + ~0.75 judge, ~3 min run + ~2 min grade;
T4 ~0.04, ~20 s.

## T3 Spoken answers (5 questions, trial)

| metric | voice_baseline | voice_full |
|---|---|---|
| n | 5 | 5 |
| judge correct_supported | 2 | 4 |
| judge unsupported | 2 | 0 |
| judge incorrect | 0 | 0 |
| judge abstained | 1 | 1 |
| grounded rate of non-abstained answers | 0.50 | 1.00 |
| answered / partial / deflected | 2 / 3 / 0 | 2 / 3 / 0 |
| offered search without searching | 2 | 2 |
| deflected with an offer | 2 | 2 |
| claimed action without tool | 0 | 0 |
| quick_search calls | 1 | 1 |
| get_story calls | 0 | 0 |

| id | question (short) | voice_full | voice_baseline |
|---|---|---|---|
| t3-005 | OpenAI's funding | correct_supported | correct_supported |
| t3-011 | What's the Sierra news | correct_supported, offer instead of search | unsupported, offer instead of search |
| t3-023 | bookmark as a background item | correct_supported (bookmark + save) | correct_supported (bookmark) |
| t3-031 | what people are excited about for Cognition | abstained, offer instead of search | abstained, offer instead of search |
| t3-034 | other robotaxi services in Vegas | correct_supported (search timed out at 5 s, answered from CORPUS) | unsupported (searched; mixed up LA and Vegas) |

Per-answer rows: `t3/results.csv`, `t3/graded.jsonl` (answers, tool calls with results, judge rationale).

## T4 Conversation control (17 scenarios)

`t4/results.md`, transcripts in `t4/results.json`.

| id | behaviour | main | Kate's branch (friendly-bardeen) |
|---|---|---|---|
| T4-01 | interrupt, answer, resume at the interrupted sentence (story 3) | pass | pass |
| T4-02 | same, story 1 | pass | pass |
| T4-03 | hold while the agent's question is open | pass | pass |
| T4-04 | bare "sure" answers the offer (runs the search), not an interruption | pass | pass |
| T4-05 | bare "no thanks", brief resumes where it stopped | **fail** | **fail** |
| T4-06 | "go on" resumes while a question is open, no model call | pass | pass |
| T4-07 | "back to the brief" resumes, no model call | pass | precondition not met |
| T4-08 | "...you can continue with the brief now" resumes without retelling | **fail** | pass |
| T4-09 | quiet after a closed answer resumes (story 2) | pass | pass |
| T4-10 | "keep going" right after a closed answer | pass | pass |
| T4-11 | interest edit: more of an existing interest | **fail** (passed in the first run) | **fail** |
| T4-12 | interest edit: drop an interest | pass | pass |
| T4-13 | interest edit: add an interest | pass | pass |
| T4-14 | stop, stay stopped, resume at the same sentence | pass | pass |
| T4-15 | "skip this one" | pass | pass |
| T4-16 | skip control | pass | pass |
| T4-17 | "start this story again from the top" | **fail** | **fail** |
| | **pass rate (pass / (pass+fail))** | **13/17 = 0.76** | **13/16 = 0.81** |

Kate's branch was checked by overlaying its `app/`, `config/` on this harness (no merge); unit tests pass
there too. Its results: `t4_kate_branch/`.

## Agent bugs found (not fixed; `app/` untouched)

1. **Answers carry no citation markers.** 0 of 49 answer sentences in this T3 trial had a `[p:...]`
   marker; Kate's Dec 1-3 logs: 6 of 54 agent turns. The voice prompt requires one per factual sentence.
   Effect: the app's source chips are empty and answers can't be traced to passages (the T3 judge gets
   the passages of the stories an answer is about instead).
2. **An offer phrased as a statement doesn't hold the brief.** "I can run a search for that if you'd
   like." / "If you want, I can run a narrower search..." end without "?", so `awaiting_reply` stays
   unset and the brief auto-resumes over an open offer: the Dec 1 "Sure" bug, by another route. Seen in
   4 of 10 T3 answers and in the first T4 run.
3. **"No thanks" gets another question, so the brief never resumes by itself** (T4-05, 3 of 3 runs):
   "No problem, I won't search for it. Shall I go back to the brief?" keeps the brief held.
4. **"Start this story again" retells the story instead of `navigate(repeat)`** (T4-17, 3 of 3): the
   model recites the story from the CORPUS (with facts not in the brief) and asks a question; on
   Kate's branch it calls `navigate(resume_brief)` (resumes at s020, not the story start).
5. **Wind-up before going back to the brief** (T4-08 on main, 3 of 3): "Picking up the brief on the
   Cognition story, the next part is..." plus an invented preview, then `navigate(resume_brief)`. Fixed
   on Kate's branch (fast path).
6. **"More on X" sometimes goes to `note_preference`, not `update_interests`** (T4-11, 2 of 3 runs), so
   the interest weight doesn't change during the session, after "Noted... I'll keep it in mind".
7. **Live quick_search times out at 5 s** (`budgets.voice_turn.quick_search_timeout_s`): t3-034
   full arm got "search timed out" and answered from the CORPUS ("I couldn't get a fresh search through").
8. Minor: a sentence before "Let me check." is still spoken when it isn't the last one before the
   lookup (T4-04: "The brief only says..." then the filler).

## Harness notes and risks

- Exports don't record where the brief was when Kate asked: positions are inferred from the question's
  words (else the logged answer's opening, else the previous question's story, else "brief finished").
  Same for both arms.
- Search is live, not replayable: results are cached per question and query, shared by both arms, and
  a search the session times out still completes into the cache. Arms usually ask different queries, so
  the sharing mostly helps reruns. The arm that goes first alternates by question.
- The qa judge prompt wants an answerability label we don't have; every item is sent as `answerable`.
  The judge is noisy on "my sources don't say X" sentences (t3-011: same claim, two labels).
- T4 preconditions depend on the model: the offer setup tells the model "Don't search yet: first ask me
  whether you should" (needed: without it the model searched at once in 1 of 6 runs).
