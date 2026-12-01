# Stop control, voice pain points, interests by talking: live end-to-end run (2026-12-01)

Kate's 2026-12-01 session (`docs/feedback/2026-12-01/export/conversation.txt`) and the changes it led to
(`docs/feedback/INTERESTS_CONTRACT.md`, voice prompt `voice.turn` v8, the web stop control and the
Memory page "Tell me what to change"), tested against the real backend: Postgres, API, worker, the built
web app on http://localhost:8000 (`./scripts/dev.sh`), real models through OpenRouter, real TTS.
Headless Chromium (Playwright), 390x844, deviceScaleFactor 1, browser speech recognition stubbed.
Branch `claude/sweet-curie-r8ufht` from 7fe0cb5.

## Setup

- Same tricks as `docs/smoke/2026-11-30/feedback-live/results.md`: the Nov 27 digests (ai, energy,
  physical_ai) had their `at` set to now so they count as today's news; the four stale Nov 28
  `tts_render` jobs (460-463) were held (run_at 2099). The 18:00 UTC newsroom slot was only 2.5 h old
  at start (inside the scheduler's 3 h grace), so three placeholder `newsroom_run` rows with that
  slot's dedupe keys (`newsroom:<beat>:2026120118`, status `done`) were inserted first: the scheduler's
  enqueue then dedupes to nothing. **No newsroom run was queued or run.** The dev user's interests
  were saved to a CSV before the run.
- Opening the app built the dev user's brief for 2026-12-01 (`br_01m8sn75294sktwrjq4akfzmpg`, six
  stories: Nvidia's physical AI forecast, Jensen Huang reinstated, the Senate permitting bill, Nano
  Nuclear's cash, MemoraX AI's agent memory leaderboard sweep, SpaceX's FCC approval). There is no
  Amazon open-weight story in this DB, so step 2 used the equivalent comparison on the MemoraX story.
  Its audio render failed four times (bug 1 below); after the fix it rendered with 43 of 44 sentences.
- Afterwards: digests' `at` back to 2026-11-27 18:00 UTC, jobs 460-463 back to their original
  run_at, the three placeholder jobs deleted, the dev user's interests restored from the CSV (so the
  rows changed in steps 3-4 are back as they were; the `memory_signals` audit rows are kept), the two
  test bookmarks set to `dismissed`, app stopped (uvicorn + worker).
- The app was restarted after each backend fix. Driver: `driver/live.mjs` (`STEPS=1|2|2s|3|4|5`,
  service workers blocked, the server's live log subscribed so tool calls are visible per turn). The
  `live-*.json` files are each run's output (checks, answers with tool calls, DB rows read back):
  `live-1.json` step 1; `live-2-prompt-v8.json` step 2 before the prompt fix; `live-2-210145.json`
  after it; `live-2s345-210333.json` steps 3-5 (and an offer/"sure"); `live-2s-210447.json` the false
  "I've saved MemoraX" claim; `live-22s-210835.json` the final step 2.

## Results

| # | Step | Result | Details |
|---|---|---|---|
| 1a | Pause pill while the brief plays | pass | Pill shows Pause; click → phase `paused` in 45 ms, audio paused, no drift over 1.5 s, `pendingResume` = the sentence playing (s001); pill shows Resume (`shots/02`); Resume replays s001 from its start |
| 1b | Stop during an answer | pass | Spoken question → `answering` with answer audio playing; pill shows Stop; click → `paused`, answer audio paused and still paused 3 s later (`shots/03`, `04`) |
| 1c | Menu / Memory pause | pass | Opening Menu and Memory each paused at once; back on the drive screen it stayed paused for 3 s with Resume offered, no auto-play (`shots/05-*`, `06`); Resume plays |
| 1d | Saying "stop" / a question with "stop" | pass | "stop" (stubbed STT) → paused locally, **no `utterance` frame sent** (only the `interrupt` from opening the mic); "why did they stop the launch?" was sent as an utterance and answered. The agent took "they" as the brief itself ("The brief hadn't reached any story yet…"): no story is about a launch, so a fair reading |
| 2a | Comparison question | pass (partial) | "How does MemoraX's memory system compare to the other teams on the Agent Memory Leaderboard and to Mem0?" First sentence: "On the MemoraX AI story: the reports say MemoraX took first place in all three commercial categories of the Agent Memory Leaderboard's second phase, the only entrant to sweep text, code and multimodal memory." Answers the "other teams" half first; Mem0 (not in the sources) comes in the third sentence: "I don't have the scores of the other teams, and I haven't found anything that compares MemoraX with Mem0…" then an offer to search |
| 2b | Rephrase → search | **fail, fixed (bug 2)**, then pass | v8: "But how does it actually compare to Mem0?" got "Nothing in my sources compares MemoraX with Mem0… I can run one more search specifically for MemoraX against Mem0, if you'd like." (no search: turn 1 had already searched). After v9, three runs all searched; final: quick_search `MemoraX AI versus Mem0 agent memory benchmark comparison`, then "I couldn't find a direct MemoraX versus Mem0 comparison. The closest result is the Agent Memory Leaderboard's GitHub page, which lists MemoraX v0.5 at 58.02 … Mem0 reports 94.4 on LongMemEval, but that is a different benchmark, so the numbers aren't comparable. Shall I bookmark…?" (a new answer, not a repeat) |
| 2c | Offer → "sure" | pass | Three runs: (1) offer to search → "sure" → quick_search at once, answer, no re-ask; (2) offer to bookmark → "sure" → `bookmark_question` called, but the spoken text began "The listener said "sure," which answers my offer." (bug 3, fixed); (3) final: offer to bookmark → "sure" → it searched again instead (the question was already in OPEN QUESTIONS from run 2), no re-ask. A fourth "sure" answered "I'll have that paper question researched before your next brief." with no tool call: correct, that question was already bookmarked (OPEN QUESTIONS) by run 2 |
| 2d | "Any news on vertical AI startups?" | pass | quick_search `vertical AI startups news` every run; final: "On vertical AI startups, the most concrete item is Aries Global, a UK startup that buys established software companies and uses AI to improve them. Yahoo Finance reports it raised $500 million…" No definition. Before the narration fix one run said "I'll search for recent news on vertical AI startups." before the filler (bug 3) |
| 3a | "What are my interests?" | pass | "Your strongest interest is agent memory research. Next are open-weight models and small modular reactor licensing, which you asked me to keep you posted on. After those come vertical AI startups, then AI agents and Nvidia, both at low strength." All six long-term interests by label, strongest first; no stories, no denial |
| 3b | "Drop agent memory research, add enterprise AI startups, and less of AI agents." | pass | One `update_interests` call with three changes. DB: `agent memory research` (i_8891910bfc) gone; `enterprise AI startups` added, weight 0.5, source explicit; `AI agents` 0.1066 → 0.1 (halved 0.0533, floored at 0.1). `memory_signals`: stop_covering / more_like / less_like, explicit, via `update_interests`. Spoken: "I've dropped agent memory research, added enterprise AI startups, and turned down AI agents." (one sentence) |
| 4a | Memory page propose → review → apply | pass | Typed "Drop Nvidia, more on small modular reactor licensing, and add humanoid robots" → summary "I'll drop Nvidia, turn up small modular reactor licensing, and add humanoid robots." and the list REMOVE Nvidia low → removed / MORE small modular reactor licensing medium → medium, stronger / ADD humanoid robots new → medium (`shots/30`). Removed the MORE row (`31`), Apply → done note shown and the list refreshed (`32`). DB: Nvidia gone, humanoid robots 0.5 explicit, SMR licensing unchanged at 0.4. `memory_signals`: stop_covering Nvidia (before 0.075) and more_like humanoid robots (after 0.5), explicit, via `interests_apply` |
| 4b | Unclear request | pass | "hmm, the thing from before" → stays in editing with the server's question: "I'm not sure which change you mean by 'the thing from before' — could you tell me which interest you'd like to add, remove, or adjust?" (`shots/33`), nothing to apply |
| 5 | Feedback button regression | pass | Drive-screen button → sheet → Send → sent; row `typed / anytime`, topic `app`, brief set |

Final runs: step 1 15/15 checks, steps 3-5 15/15, final step 2 5/6 (the failing check is the
duplicate-bookmark case explained in 2c, not a bug).

## Bugs found and fixed

1. **One sentence the TTS model won't read failed the whole brief.** The claim check dropped s010
   of the Jensen Huang story and left s011 "Newer reports suggest she is an asset of China's Ministry of
   State Security." The audio model (`openai/gpt-audio-mini`) answered it instead of reading it ("I'm
   here to help you with reliable information…", 14-34 words off, reproduced 2/2 with a direct call), so
   `synthesize` raised after 2 attempts, `render_brief_audio` failed, and the `tts_render` job retried
   4 times, re-rendering all 44 sentences each time (~$0.07 wasted) and leaving the brief in
   `rendering`: no brief at all. Fix: a `SpeechMismatch` subclass of `SpeechUnavailable`
   (`app/speech/base.py`, raised by `app/speech/openrouter_audio.py` when the audio doesn't match the
   text); `render_brief_audio` (`app/speech/render.py`) leaves up to 2 such sentences out of the
   manifest with a warning and fails as before beyond that or on any provider error. Live: the
   re-render dropped s011 and the brief played. Tests: three render tests in
   `tests/unit/platform/test_openrouter_audio_tts.py`.
2. **A rephrase after an earlier search got an offer instead of a search** (Kate's pain point, prompt
   v8 rule ignored because "I already searched"). `voice.turn` v9
   (`app/agents/voice/prompts/voice.turn.md`): the rephrase rule holds even if it already searched,
   search again with a narrower query. Also new in v9: never say something was saved, noted, added,
   bookmarked or changed unless the tool was called this turn (live, prompt v9 first cut: "I've saved
   MemoraX as one of your interests, so you'll keep seeing it in the briefs." with no tool call,
   `live-2s-210447.json`). Test: `test_prompt_version_and_transcript_review_rules`.
3. **Narration spoken aloud around searches and offers.** The filler ("Let me check.") is spoken for
   the model, but it kept announcing the search: "I'll search for recent news on vertical AI
   startups.", "I'll run one more search, narrowed to Mem0 and the leaderboard.", "Mem0 is the
   comparison you're after, so I'll search for a direct benchmark on the two.", "I'll check whether
   MemoraX has published a paper on its system.", "Okay, I'll look for a direct MemoraX versus Mem0
   comparison now.", plus reasoning: 'The "that" here is the MemoraX sweep, so you're asking whether…'
   and 'The listener said "sure," which answers my offer.' Fix: `is_meta_sentence`
   (`app/agents/voice/context.py`) drops these forms (an optional "Okay,"/"Sure," lead-in is allowed).
   Each sentence is a test case in `tests/unit/platform/test_voice_session.py`, with new negatives
   ("I'll look into that before your next brief.", "I can run a search for a Mem0 comparison if you'd
   like.", "Sure, the deal closed in March.").

`pytest tests/unit tests/isolation`: 859 passed, 2 skipped. No web changes (web tests not rerun).

## Notes (not changed)

- The dangling "she" in s011 comes from the claim check dropping the sentence that introduced her
  (`claim_check`: dropped s010, s029; restated s011). Leaving a pronoun without its antecedent is a
  brief-writing issue worth its own look; this run only made the render survive it.
- A `tts_render` retry re-synthesises every sentence, even ones already stored.
- 2a: when half of a comparison isn't in the sources (Mem0), the first sentence answers the half it
  can and the "I don't know" comes two sentences later; the prompt asks for the "I don't know" first.
- The model sometimes bookmarks without being asked after a search finds nothing ("I'll bookmark the
  question so it gets a proper look before your next brief.").
- Mixed text-then-tool rounds: a sentence like "I don't have a comparison against Mem0 in my sources,
  so I'll run a search for that now." is now dropped whole, including its first clause; the answer
  after the search covers it.

## Cost

`llm_calls` total 1.604 before, 1.890 after: **$0.286**. TTS $0.156 (about $0.07 of it the four failed
renders of bug 1, then the re-render and answer audio), brief build $0.083 (write_brief $0.063), voice
turns $0.032 (47 rounds over all runs), bookmark research $0.008, memory reflect $0.006, interest
edit $0.001. Not in the ledger: about $0.004 of direct TTS calls to reproduce bug 1, and the Tavily
searches.
