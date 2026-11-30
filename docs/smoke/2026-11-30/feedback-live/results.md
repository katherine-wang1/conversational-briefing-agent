# Session feedback: live end-to-end run (2026-11-30)

The feedback feature (docs/feedback/CONTRACT.md) tested against the real backend: Postgres, API,
worker, the built web app on http://localhost:8000 (`./scripts/dev.sh`), real models through
OpenRouter, real TTS. Headless Chromium (Playwright), 390x844, deviceScaleFactor 1, browser speech
recognition stubbed. Branch `claude/sweet-curie-r8ufht` from 070d9fe.

## Setup

- DB `briefing` already had the Nov 27 digests and story notes. So they would count as today's news
  without a newsroom run, the `at` of the latest digest per beat (ai, energy, physical_ai) was set to
  now before the app started. Checked first: `wait_for_news` (app/jobs/handlers.py) waits only while
  a `newsroom_run` is queued, and the scheduler (app/jobs/scheduler.py) queues one only for a slot
  less than 3 h old (latest slot was 18:00 UTC, now 02:39 UTC) or when a beat has no digest from the
  last 24 h. **No `newsroom_run` was queued at any point.** Afterwards `at` was set back to
  2026-11-27 18:00 UTC.
- Four stale `tts_render` jobs from Nov 28 (old briefs) were held (run_at pushed out) during the run
  so they would not spend, and put back afterwards.
- Opening the app (and the scheduler tick) built the dev user's brief for their local date
  (2026-11-29, America/Los_Angeles) in about 2 min, audio included: `br_01m8n54ffg82y6y81nd1q9dzap`, six stories.
- The app was restarted twice to pick up the fixes below. Driver: `driver/live.mjs` (steps 1-7 in one
  browser session; service workers blocked so a stale cached UI can't load). `live.json` is the final
  run's output (checks, the rows read back from `session_feedback`, the agent's answers).

## Results (final run, after the fixes: 30/30 checks)

| # | Step | Result | Details |
|---|---|---|---|
| 1 | Dev sign-in, today's brief, play | pass | Brief ready, `phase playing`, audio advancing, session opened over the WebSocket |
| 2 | Drive-screen feedback button | pass | Sheet opens with moment `anytime`; brief held locally (phase `paused`, audio paused); **no WebSocket frames** while open; typed + Send shows "Got it, thanks."; row: `typed / anytime`, brief_id and session_id set, topic `brief_writing`, story_ref null (still in the intro); brief stays paused until "Resume the brief", which plays again |
| 3 | Menu, Feedback, stubbed speech-to-text | pass | Live transcript shows in the field while listening, final text replaces it; row: `button / anytime`, topic `voice_answers`, session set |
| 4a | Feedback said to the agent | pass after fixes | Typed to the agent: "That transition felt forced, and the voice is a bit fast." The agent called `session_feedback` and said "Got it, I've noted that." once; row `voice / in_conversation`, brief and session set, topic `audio` (the first matching rule wins: "the voice is"); brief resumed. `note_preference` did not fire (no memory signal); expected, nothing in it is a content preference. Before the fixes, see bugs 1 and 2 |
| 4b | A news question is not feedback | pass | Spoken (stubbed STT) "Who is behind that, and why does it matter now?": listening, answering, brief resumed; feedback count unchanged. The agent asked which story, since playback was still in the intro |
| 5 | Brief-end cue | pass | Skipped to the last segment; at `open_floor` the "How was today's brief?" cue shows once; it opens the sheet with moment `brief_end`; row `typed / brief_end`, topic `length`; cue gone after use. After a reload (new session) and playing to the end again: no cue for this brief |
| 6 | End, rating sheet, "Or say it in your own words" | pass | Sheet with moment `session_end`; row `typed / session_end` with the second session's id; the rating sheet is still there afterwards |
| 7 | `GET /api/feedback` | pass | All 13 items, newest first; `?brief_id=` returns only that brief's |
| 8 | `scripts/feedback_report.py` | pass after fix | Wrote `docs/feedback/2026-11-30/feedback.md` (copy: `report-feedback.md`): each item with source, moment, topic, local time and session; the brief's spoken script with sentence ids and story refs; each session's conversation with the marked turn; the trace path `var/traces/cos/br_01m8n54ffg82y6y81nd1q9dzap.json` (exists). `--mark-reviewed-from` that report: "13 item(s) listed; marked 13 reviewed"; a second report run: "0 new item(s) ... No new feedback." (`report-after-review.md`). Before the fix, see bug 3 |

The report covers the feedback of three runs (13 items): the first two found bugs 1 and 2, so their
conversations show the old behaviour. The generated `docs/feedback/2026-11-30/` was removed from the
repo afterwards (test data); the copies here are the evidence.

## Bugs found and fixed

1. **Every tool follow-up round in a voice turn was refused by the token budget.** One `voice.turn`
   round is now about 27k input tokens (the 20 stored stories with their notes); the per-turn budget
   (`budgets.voice_turn.input_tokens`) was 30k across all rounds, so the round after any tool call
   (session_feedback, get_story, note_preference, bookmark_question) raised `BudgetExceeded`. Live, the
   listener heard "This is feedback about the brief itself, so I'll record it. Sorry, I can't look into
   that right now." (`shots/bug1-before-fix-ack.png`). The feedback row was still stored. Fix: budget
   100k (three rounds), in `config/agent.yaml` and the `VoiceConfig` default
   (`app/agents/voice/session.py`). Test: `test_voice_turn_budget_fits_every_tool_round`.
2. **The acknowledgement was spoken twice** ("Got it, I've noted that. Got it, I've noted that.",
   `shots/bug2-before-fix-double-ack.png`): the model said it in the same round as the
   `session_feedback` call, then again after the tool result. Fixes in `app/agents/voice/session.py`:
   a round that already spoke and only called record tools (session_feedback, note_preference,
   save_for_later, bookmark_question) with no tool error ends the turn, which also saves a model call.
   `voice.turn.md`: call `session_feedback` first, saying nothing before it. `context.py`:
   "This is feedback..., so I'll record it" style narration is dropped as a meta sentence. Tests:
   `test_acknowledged_with_the_record_call_ends_the_turn`, new cases in the meta-sentence tests.
3. **The report marked the wrong turn.** "Nearest in time" marked turns *after* the feedback: button
   feedback given before anything was said in the session was marked on a later, unrelated question,
   and spoken feedback on the agent's reply instead of the utterance. Fix
   (`scripts/feedback_report.py`): mark the last turn at or before the item (the one the listener had
   just said or heard), none if there is none; docs/feedback/PROCESS.md wording. Test: extended
   `test_feedback_report_groups_evidence_and_marks_reviewed`.

`pytest tests/unit tests/isolation`: 816 passed, 2 skipped. No web changes.

## Notes (not changed)

- The topic is one keyword rule (first match), so mixed feedback gets one topic: "That transition
  felt forced, and the voice is a bit fast" is `audio`, "I liked being able to ask follow-ups" is
  `voice_answers`. Fine for grouping; the report shows the text.
- Button feedback opened during the intro has no story_ref (by design: only mid-story).
- `GET /api/feedback` doesn't return `status` (the contract doesn't list it).

## Cost

`llm_calls` total 1.493 before, 1.604 after: **$0.111** for three runs. Brief build $0.078
(write_brief $0.056), TTS $0.022 (brief and answers), voice turns $0.008, memory reflect $0.003. Tavily
searches for the brief are not in the ledger.
