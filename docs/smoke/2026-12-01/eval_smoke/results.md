# First real evaluation-harness run (EP-4), 2026-12-01

One simulated user (`sim_t01`), one rebuilt day (2026-11-20), arm `full`, three beats, on the real
agent through `eval/runner/real.py`. **A plumbing check, not a result.** Manifest:
`eval/runner/manifests/smoke-full.yaml`. Run files: `run/` (manifest, summary, the day record with brief,
packs, candidates, simulated session, ratings, per-turn tool log and memory snapshot); ledgers next to it.

```bash
PYTHONPATH=. .venv/bin/python -m eval.runner run --manifest eval/runner/manifests/smoke-full.yaml \
  --agent eval.runner.real:factory --sim-client eval.runner.real:sim_client
```

## What happened

- Newsroom over the collected day (3 beats), story notes, onboarding from the profile's text, the
  per-user run (6 stories, 42 sentences, est. 240 s), a simulated session (interrupt on the Riemann
  story, two detail questions answered by search, then a bookmark and four preference statements),
  memory update. 292 s wall time. Exit 0, no failed days.
- Memory picked up the explicit preference ("formal verification of math proofs", weight 0.5,
  evidence on the two turns). Interest recovery vs the hidden profile: Spearman 0.92, NDCG@5 0.94 on
  day 0 (one day; not meaningful yet).
- Leakage guards (`summary.json` → `replay`): 29 searches; 59 hits kept, 9 dropped as dated after the
  simulated time, 20 dropped as undated (a third of hits). 151 fetches, 99 with a date, 7 of those
  newer than the simulated day.

## Cost (OpenRouter)

| Part | USD |
|---|---|
| Newsroom editor, 3 beats (Sonnet) | 0.222 |
| Story notes, ~80 stories (Haiku) | 0.043 |
| Per user-day: onboarding, C1–C8 (Sonnet writer), voice turns, memory | 0.096 |
| Simulator (Haiku) | 0.004 |
| **Total** | **0.365** |

## Found and fixed

1. **Simulator read the brief as the answer.** In text mode the server sends the whole brief (from
   the play point) as agent transcript messages at once; the simulator took those still in the queue
   for the answer to its question. Fixed in the transport (stale messages dropped before each utterance).
2. **Brief before the news.** Profiles' brief time (07:00 UTC) came before the 14:00 UTC collection.
   Manifests now set `brief_time_utc: "15:00"`.
3. **Voice tool calls were invisible to the graders.** `quick_search`, `bookmark_question`,
   `update_interests` and `get_story` run inside the session, not through the shared tools; the adapter
   now logs them per turn. The pre-fetch grader counted search turns as hits; `search` added to its
   slow-path set.
4. **Eval roles on Tinker** (no key, against the OpenRouter-only rule): moved to OpenRouter Haiku.
5. **Editor newsroom needs numpy** (the `newsroom` extra); the dev install lacked it.
6. **Per-user cost:** synthetic users have no UUID, so ledger rows have no user id; costs are now per
   run ÷ user-days.

## Product observations (for `docs/plan.md`, not fixed here)

- First answer narrated its plan: "I should search for the formalization library…" (VO-5).
- Agent answers carried no citation markers (0 citations on 6 turns; VO-7, known).
- The brief ran 240 s for a user whose profile prefers 420 s; the profile's preference is only in its
  hidden delivery settings, not its onboarding text, so that's expected on day 1.
- Simulator open floor: four similar "keep X / skip Y" statements in a row. Worth capping repeated
  preference turns in the simulator (EP-6).
