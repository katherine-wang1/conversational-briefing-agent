# Voice agent: are these bugs symptoms of one design problem? (assessment, 2026-12-04)

Status: **assessment only**, no code changed. Written for Kate's question: "are these band-aid fixes, or
symptoms of broader problems?" Base: `main` at 4e93ea1 (includes the friendly-bardeen voice work).
Evidence: the code under `app/agents/voice/`, `app/agents/memory/`, `web/src/session/`, `web/src/audio/`;
the 2026-12-04 eval trial (`docs/smoke/2026-12-04/voice_eval/` on `claude/compassionate-cori-qf0wif`);
Kate's exports `docs/feedback/2026-12-0*/`; `docs/plan.md`; git history. Three extra T4 runs were made
for this note (below).

## Short answer

Yes. Most of the bugs share one root cause, and the patches so far have treated each symptom where it
showed up.

**The conversation has no explicit state of its own.** One streamed model call does four jobs at once:
it answers, it decides which actions to take, it announces them, and, through how its last sentence is
punctuated, it decides what happens to the brief. Nothing records the things a dialogue manager would
track: is an offer open, and for what action? What did the listener just ask for (a question, a control
command, a preference)? What did they actually hear? Instead, the code rebuilds these each turn from
**wording**:

- the server guesses with regexes on the agent's text (`?` in the last two sentences, `_META`) and on
  the listener's text (`is_resume_command`, `is_bare_reply`);
- the browser guesses with a second copy of those regexes (`isResumeCommand`, `isStopCommand`), which
  has already drifted from the server's;
- the model guesses by rereading its own history.

Each live run found a phrasing the guess missed. Each fix added a pattern or a prompt rule at that spot.
The voice prompt grew from 33 lines (v1, 2026-11-05) to 204 lines and 57 rules (v13), and it now
contradicts itself in several places (table C).

The parts around the model are sound: the server state machine, sentence-level brief positions, gated
and validated tools, the hold-until-next-event streaming from ARCH-1, and the text mode that makes T4
cheap and deterministic. **What's missing is a thin dialogue-state layer between the state machine and
the model.** Adding it is a bounded change (option A below, about 8 h). It does not need a rewrite
before the freeze.

## Diagnostic runs made for this note

T4 run three times on `main` 4e93ea1, using the harness from `claude/compassionate-cori-qf0wif`
(ed0c7ff). The harness was copied into the worktree for the runs and not committed. Voice model:
`anthropic/claude-haiku-5.5`, OpenRouter. Live search: Tavily. **Spend: $0.059.**

| scenario | trial (main, Dec 4) | run 1 | run 2 | run 3 | what failed |
|---|---|---|---|---|---|
| T4-03 hold while asked | pass | pass | **precondition** | pass | offer question came first, then 2 more sentences: `?` not in last two, no hold |
| T4-05 "no thanks" resumes | fail | fail | fail | fail | agent answers "no" with another question ("Do you want to carry on with the brief?"), so the brief stays held |
| T4-06 "go on" while asked | pass | **precondition** | pass | pass | same as T4-03 |
| T4-08 long "continue" | fail | pass | pass | pass | now passes, but only because a regex catches it first (`_RESUME_TAIL`); the model path is unchanged |
| T4-11 "more on X" | fail | pass* | pass | fail | `note_preference(more_like)` instead of `update_interests`; *run 1 called **both** |
| T4-17 "start again" | fail | fail | fail | fail | model retells the story aloud ("Happy to. On the Anthropic…"); no `navigate(repeat)` |
| pass / (pass+fail) | 13/17 | 14/16 | 14/16 | 14/17 | |

Not visible in the pass column: T4-11 says "Noted, I'll weight agent memory research higher" **before**
the tool call, so the action is announced before it runs.

## A. The bugs grouped by root cause

| # | Cluster | Bugs it explains | Root cause in the design |
|---|---|---|---|
| **1** | Conversation state inferred from wording | 2 (statement offer doesn't hold), 3 ("no thanks" → another question), T4-03/06 flakiness, "resume stuck", Dec 1 "Sure" landing in the next story | No explicit open-offer or pending-action state. Whether the brief holds is decided by punctuation. |
| **2** | One model turn does every job | 4 (retell instead of `repeat`), 6 (offers instead of searching), 7 (sentence before "Let me check."), 8 (wind-up before resuming), reasoning/plan narration, VO-9 ("I've saved X" with no tool call), "offering instead of acting" | Speech, plan, action choice and control flow all come out of one free-text stream. The code then sorts sentences into "plan" or "answer" by where they fall in the stream. |
| **3** | Tools with overlapping meanings | 1 (`note_preference` vs `update_interests`), 4 in part (`navigate.repeat` never defined) | The same state change can be made two ways, and the descriptions don't separate them. |
| **4** | Prompt rules added patch by patch | 5 (no `[p:]` citations), 6, contradictory talk about sources, more narration rules | Rules are added at the point of failure and never reconciled. Some now cancel each other. |
| **5** | Control decisions split between client and server | resume stuck, resume button missing, two resume timers, "stop" never reaching the server | Two state machines each own part of "where is the brief and should it play". Neither is in charge. |
| **6** | What was heard is not tracked (audio alignment) | resumed mid-sentence, dangling "she" (answers), cut answers | Sentence starts inside a story recording are estimated from word counts. Answer history records what was sent, not what was heard. |
| — | Outside the agent's design | 6 in part (5 s search timeout) | Synchronous search with a hard timeout and no way to finish in the background (VO-10 deferred). |

### Cluster 1: conversation state inferred from wording

**Evidence.**
- `session.py:783-787`: `awaiting_reply` is set only if one of the last two spoken sentences ends with `?`:
  ```python
  q = next((x for x in reversed(spoken[-2:]) if x.rstrip().endswith("?")), None)
  self.awaiting_reply = q.strip() if q else None
  ```
  Some ways this goes wrong: "I can run a search if you'd like." (no `?`, so no hold: bug 2, and Kate's
  run 3 at 11:32, where she cut back in with "Are you running that search"). A question followed by two
  sentences of explanation (no hold: my runs 1 and 2). A rhetorical or quoted question (holds the brief
  by mistake: see section D).
- `session.py:846-861`: `_after_turn` holds the brief only on that flag. Nothing else describes the turn.
- `session.py:659-660`: `is_bare_reply` ("yes", "no thanks") feeds **only a debug log line**. A bare "no"
  to an open offer still goes to the model, which follows its prompt and asks again
  (`voice.turn.md:95-96` suggests ending with "…or shall I go back to the brief?"). That new question
  holds the brief again: bug 3, 3 of 3 runs in the trial and 3 of 3 here.
- `context.py:282-286`: the open question reaches the model only as quoted text ("YOUR LAST TURN ENDED
  WITH A QUESTION…"). The offered action and its query are never recorded, so "sure" has to be
  re-interpreted from scratch each time.
- Five classifiers working on wording decide control flow: `is_resume_command`, `_RESUME_TAIL`,
  `is_bare_reply`, `is_meta_sentence` (server, `context.py:204-323`), and `isResumeCommand` /
  `isStopCommand` (client, `web/src/session/stop.ts:62-92`).

**Patch history for the same symptom:** VO-11 `8339430` (hold on `?`) → `bd13ca6` (look at the last
*two* sentences, after "Which one…? You offered both, and…") → `d91cfe2` (resume-tail regex for "…you
can continue with the brief now"). Each patch widened the guess. None added the missing state.

### Cluster 2: one model turn does every job

**Evidence.**
- `session.py:674-755`: one loop of up to three streamed rounds. Text is spoken as it arrives. A tool
  call can come after any sentence. Control actions (`navigate`) are just more tool calls in the same
  stream.
- ARCH-1's fix (`session.py:690-717`, `discard_preamble` at 643-657) holds **one** sentence until the
  next stream event and drops it if that event is a lookup. That's a good heuristic, but:
  - Only the *last* sentence before the call is held. Earlier ones are already spoken: bug 7 (T4-04,
    "The brief only says…" then "Let me check.").
  - A sentence before a *record* tool is spoken on purpose (the design doc's "Built" note, part 2). So
    "Noted, I'll weight it higher" plays before `update_interests` has run. If the tool fails, the
    claim has already been spoken. This is the VO-9 pattern, built into the structure.
  - `session.py:751-755` ends the turn after a record tool if anything was already spoken. So the
    turns where the model spoke **before** acting are exactly the ones that never see the tool result.
- The model is never told what `navigate(repeat)` does in the app (`tools.py:135-143`: "repeat"
  without a definition; `voice.turn.md:149` is one line). Asked to "start this story again", it does
  what a chat model does: it retells the story. On Kate's branch it guessed `resume_brief` instead
  (trial results.md, bug 4). Control intents are decided by the answering model, and its prompt is
  mostly about answering.
- Narration of the plan: with reasoning off, the model has nowhere to put its plan except speech. The
  rejected alternative in `dropped-sentences.md` ("a structured `{say, plan}` output; it complicates
  streaming for the same gain") is the fix this cluster needs. It was turned down for streaming
  reasons, and the cost shows up here.

**Patch history:** narration/reasoning leaks were patched four times: `1733ef2` (Nov 7: `_META` and a
per-turn reminder), `3c22d9e` (Nov 27: v5, VO-3), `69eef7f` (Dec 1: ARCH-1 cut `_META` to start-anchored
patterns), `d91cfe2` (Dec 3: `_META` widened again, including the unanchored
`\bwithout (needing…) a search\b` that ARCH-1 said can cut answers, plus prompt v12). This round's
eval still shows "Before I search, I should check with you…".

Offer vs act was patched three times: VO-8 (v6, timeout 3 → 5 s), `9916454` ("when you offered and
they say yes, do it"; "rephrased question → search"), `d91cfe2` ("…offer a quick search"). Bug 6
remains: 2 of 5 trial answers in each arm offered without searching.

### Cluster 3: tools with overlapping meanings

**Evidence.**
- `tools.py:11-18`: `note_preference` kinds include `more_like`, `less_like`, `stop_covering` and
  `keep_posted`. `update_interests` (`tools.py:79-116`) has `more`, `less`, `remove` and `add`.
  `app/agents/memory/edit.py:42-49` (`SIGNAL_FOR_OP`) logs `update_interests` ops **as those same
  signal types**. `reflect.py:30-33` maps `note_preference` signals to the same interest ops, applied
  later by an LLM step. So there are two tools for one state change, with different timing and
  precision.
- The prompt's rule to tell them apart is about wording: "more on chips" → `update_interests`, "more
  like this" → `note_preference` (`voice.turn.md:150-156`). "I'd like more on agent memory research"
  sits between the two, and the model splits roughly 50/50 (trial: 2 of 3 wrong; here: 1 wrong, 1 both).
- When it calls both, `reflect.drop_applied` avoids applying the change twice only by matching the
  label text (`reflect.py:57-75`).

**Patch history:** `9916454` (update_interests added beside note_preference), `ced762a` ("read interest
requests by intent", with examples from Kate's session). Bug 1 is still there.

### Cluster 4: prompt rules added patch by patch

`voice.turn.md` v13 has 57 rules. Many are dated incident fixes. Contradictions found:

| Rule | Conflicts with |
|---|---|
| `:11` "Everything you write is spoken aloud, word for word" and `:20` "no symbols" | `:106-108` put `[p:ID]` markers after every factual sentence |
| `:18` "Say 'my sources' or 'the reports I have'" | `:185-187` "Never talk about your material (… 'the sources I have', 'the reports I have')" |
| `:59-60`, `:197-198` "don't offer, call quick_search right away" | `:84` "say so … and offer a quick search"; `:109-110` "either call quick_search … or offer to look into it"; `:202` "offer quick_search or a bookmark" |
| `:95-96` "end with … 'shall I go back to the brief?'" | the code treats any final `?` as "hold the brief" (cluster 1), and T4-05/T4-08 expect a resume |
| `:124`, `:143`, `:153` "say nothing before the tool call" | the session deliberately speaks the sentence before a record tool and ends the turn (cluster 2) |

**Citations (bug 5)** have two compounding causes. First, the prompt contradiction above. Second,
`session.py:599` and `:780-782` store only the **cleaned** spoken text in history, so every earlier
answer the model sees in context has no markers, and it follows its own example. Supporting numbers:
single-turn T4 answers with no history cite in 23 of 127 sentences (18 %). T3 answers replayed with
Kate's real history cite in 0 of 49. (The question sets differ, so treat this as suggestive, not
proof.) VO-7 dropped citation links to low priority (D15), but the T3 grounding judge needs the
markers.

### Cluster 5: control decisions split between client and server

- The server auto-resumes 1.5 s after an answer (`session.py:855-857`, `_auto_resume`). It sends
  `resume_brief` and sets its state to `PLAYING_BRIEF`. The client then waits **another**
  `resume_quiet_ms` = 6 s (`web/src/lib/settings.ts:41`, `conversation.ts:697-720`) before it actually
  plays. For about 6 s, the server believes the brief is playing and the client has it paused.
- The client's `hold()` (voice "stop", stop button, opening the menu, headphone pause;
  `conversation.ts:744-786`) **sends nothing to the server** (by design: "Nothing is sent to the voice
  session"). A server turn in progress keeps running: it can still call tools, add to history and
  auto-resume, and the client then ignores the `resume_brief`.
- The resume-phrase lists are duplicated. `stop.ts:77` says it "Mirrors `is_resume_command`", but it
  lacks the `_RESUME_TAIL` branch added on the server on Dec 3. "Stop" exists only on the client.
- Dialogue state lives in the per-socket `VoiceSession` object. Kate's run 4 has 5 sessions in about
  5 minutes (reloads). Each reload loses history and any open question, and the client restores its own
  saved place from local storage. "Resume stuck" and "resume button missing" (exports `10465f3`,
  `3415fad`) are in this area. The logs don't capture client state, so this is the likely cause, not a
  proven one.

### Cluster 6: what was heard is not tracked

- `app/speech/render.py:124-131` (`_starts`): sentence offsets inside a story recording are **estimated
  by word count**. Both the interrupt position (`BriefPlayer.sentenceAt`) and the resume point
  (`BriefPlayer.locate`) use the estimate. A miss in either direction resumes mid-sentence (Kate's run
  4). This is predictable from the design, not a fluke.
- `session.py:780-782` appends the answer to history even when the turn was **aborted**, including
  sentences whose audio never played (audio is grouped and sent after the transcript). The next turn's
  "don't repeat what they've heard" rule (`voice.turn.md:75-86`) then hides facts the listener never
  heard. The narration filter can also drop a sentence that an earlier pronoun depends on. That is the
  voice-answer version of the dangling "she" that ARCH-1 fixed in the brief.

## B. Is the voice agent built correctly?

**What's sound and should stay:**
- The server state machine (`READY … OPEN_FLOOR`), sentence ids, the playback reports, and the rule
  that the server owns the transcript and the tools.
- Tools with validation (`_valid_story`), untrusted-content wrapping, and interest edits applied
  through the rules engine with an audit signal.
- The ARCH-1 idea of deciding by stream structure instead of wording. It just doesn't go far enough.
- Deterministic fast paths for deterministic intents ("go on" with no model call). This is the right
  instinct. It should become the rule instead of the exception.
- The cached context prefix and the POSITION line that quotes what was heard.
- Text mode and the fake model. These made T4 possible: 17 scenarios, about 17 s, about $0.02.

**What's missing:** a layer that owns the conversation's state and turns it into structured decisions:

```
utterance ─► [1. route] ─► control intent? ─► code: navigate / resume / stop    (no answer model)
                 │          bare reply + open offer? ─► code: run or drop the offered action
                 ▼
             [2. answer model] ─► text to speak + structured actions
                 │                (tool calls, offer{action,args}, brief_after: resume|hold)
                 ▼
             [3. code] runs the actions, then speaks confirmations from the tool results,
                 updates DialogueState {open_offer, last_intent, heard_until, brief_pos},
                 then decides the brief's next step from that state, never from punctuation
```

What a well-built version would have:
1. **`DialogueState` on the server**, saved with the session row: `open_offer`, the pending action and
   its args, `brief_position` (one owner), `heard_answer_until`, and `last_control`. The client renders
   it. It doesn't decide.
2. **Intents for control routed before the answer model**, by one server-side router (the existing
   regexes, plus optionally a small structured classifier for anything ambiguous). The answer model
   never decides to resume, repeat or skip.
3. **Offers as data.** `offer(action, args)` puts an entry in `open_offer`. "Yes" runs that exact
   action, "no" closes it and resumes, and the code does both. Holding the brief follows from
   `open_offer is not None`.
4. **One tool per state change.** `update_interests` for anything about long-term interests;
   `note_preference` only for delivery and time (and story reactions carrying a `story_id`, which
   become an `update_interests` with provenance).
5. **No speech about an action before its result.** The text before any tool call is held, and the
   confirmation is spoken after the result (or generated by code from it: "Added chip export controls to
   your interests.").
6. A shorter prompt with no contradictions, because control and confirmations have moved into code.

## C. Options

Effort is hours of focused work, including unit tests and T4 reruns. The freeze is Sat Dec 5 evening,
the demo Dec 9, the report Dec 11.

| Option | What changes | Fixes | Risk | Effort | Freeze impact |
|---|---|---|---|---|---|
| **0. Freeze as is** | Nothing; document the clusters as limitations | none | none | 1 h (writing) | T4 ≈ 0.82–0.88 on main; report root causes as error analysis |
| **A. Explicit conversation state** (recommended) | A1 `open_offer` state plus an `offer` tool; code handles yes/no; hold = state, with `?` kept only as a logged fallback. A2 one interests tool (cut `more_like` / `less_like` / `stop_covering` / `keep_posted` from `note_preference`). A3 `navigate` actions defined in the tool spec; one server-side control router; the client stops classifying resume. A4 speech before any tool call is held and dropped; confirmation after the result (remove the early break at `session.py:751-755`). A5 history keeps the `[p:]` markers of what was said; fix the prompt contradictions in table C; prompt v14 | 1, 2, 3, 4, 5 (likely), VO-9, T4-03/06 flakiness, part of 6 (an offered search runs on "yes") | medium: offer-tool compliance is new behaviour; the prompt changes need T3 | **8 h** (A1 3, A2 1, A3 1.5, A4 1, A5 0.5, new T4 scenarios 1) | fits Saturday if started Friday night. T4 ×3 before/after; T3 full suite once on the final agent |
| **B. Planner / speaker split** | Turn = non-streamed structured plan (intent, actions, brief_after, offer) → code runs tools → speaker model streams speech from the plan and results, **with no tools** | everything in A, plus 7, 8, narration leaks, claims without action | high: +0.5–1 s to first audio; new prompts; every T3/T4 number moves | 14–20 h | not before the freeze; report it as future work with this sketch |
| **C. One authoritative owner of position** | Server owns position, hold and resume; one quiet timer; `hold` tells the server; state survives reloads; heard-tracking from client audio acks | 5 and 6 (resume stuck, mid-sentence with exact offsets from per-sentence audio, history of what was heard) | medium–high (client and server) | 2–3 days | after the demo |

**Recommendation: A, in this order with a hard stop. A2 → A4 → A1 → A3 → A5.**

A2 and A4 are small and almost risk-free, and they remove a whole failure class each. A1 is the real
structural fix for clusters 1 and 3. If A1 isn't passing T4 by **Saturday ~3 pm**, ship A2 + A4 (+A3)
and document A1 as a limitation. Don't start B or C before the freeze. Use them in the report as the
answer to "is it built correctly": the architecture is right at the session and tool level and
under-built at the dialogue-state level; A adds the minimum of that layer, and B is where it leads.

Why not just freeze (option 0)? The clusters are cheap to fix structurally now. The T4 harness can show
the effect within minutes. A before/after with root-cause attribution is a stronger result for the
report than a list of open bugs. Why not B? A latency regression and a full T3 re-baseline two days
before the freeze is the wrong risk for a Dec 9 demo.

### What to measure (either way)

- **T4, 3 runs per scenario** on main 4e93ea1 (four runs exist: the trial plus the three above) and on
  the final agent. Report pass rate with n = 51 trials, and **precondition-not-met as its own rate**:
  today it measures cluster 1 directly.
- **New T4 scenarios** (about 1 h). Each targets a cluster rather than a phrasing:
  1. an offer phrased as a statement, then quiet → must hold;
  2. a question followed by two sentences, then quiet → must hold;
  3. "yes" → runs **the offered query** (compare the args);
  4. a closed answer containing a rhetorical question → must resume;
  5. "stop" while THINKING → no tool side effects, nothing added to history;
  6. "say that again" / "from the top" → `repeat` (a second phrasing for T4-17);
  7. "more on X" for an existing interest, three phrasings.
- **T3 (spoken answers)**: the code checks already exist. Report "offered search without searching",
  "claimed action without tool", and **cited sentences / factual sentences** per arm. Run the full
  37-question suite once on the final agent (about $1). Also run it on 4e93ea1 for a before/after only
  if Kate approves the total spend (about $2).
- **Latency**: first-sentence time per T4 turn, so A doesn't silently cost latency.

### Leave as documented limitations

- Bug 6 timeouts (needs async search, VO-10). Bug 7 sentence before the filler (needs option B).
- Mid-sentence resume (cluster 6: word-count offsets). Cheap mitigation: back up to the estimated
  sentence start minus about 400 ms. That's a client change, so decide it separately.
- Residual narration leaks (option B). Resume/hold across reloads and the client/server timers (option C).

## D. Same family, not yet caught by the eval but likely from the code

1. **Heard ≠ recorded.** An aborted turn still adds its spoken-to-transcript sentences to history
   (`session.py:780-782`). A cancelled turn's side effects (bookmark, interest edit) persist, but its
   announcement is never heard. This is the reverse of VO-9: a change made without being said.
2. **A false hold ends the session.** A rhetorical or quoted question in the last two sentences holds
   the brief. If the listener says nothing, the 90 s idle timer ends the session as `cut_short`, and
   `end()` writes `not_reached` signals for the unplayed stories (`session.py:1075-1079`). So a
   punctuation heuristic produces negative memory signals.
3. **"Stop" during THINKING** (client `hold`) doesn't cancel the server turn: tools still run, and
   history says the listener heard the answer.
4. **Server and client disagree for about 6 s after every answer** (1.5 s server resume vs 6 s client
   quiet). A barge-in in that window is treated as a brief interrupt at the resume sentence. That's
   correct today only because both happen to use the same sentence id.
5. **A bare "sure" with nothing open** goes to the model without context (`is_bare_reply` is log-only),
   so expect odd answers ("Sure, what would you like?") or a repeat of the last offer.
6. **Two tools in one round with `navigate`**: anything spoken after the navigate call is lost
   (`if nav: break`), and a `quick_search` in the same round runs before the resume while the listener
   waits.
7. **Client/server resume lists drifting**: harmless today because the server catches what the client
   misses. But the next phrase added on one side will behave differently on voice and on typed input.

## Process note

`docs/feedback/PROCESS.md` asks for the smallest change, in the place where the failure showed up, one
feedback item at a time. That is good discipline for brief content. For conversation control it is
what produced the accretion above, because the place where the failure shows up (a phrasing) is never
where the cause is (missing state). Suggested addition: when a fix adds a regex or a prompt rule that
names a phrasing, check first whether a structured state or tool change would remove the whole class,
and add a T4 scenario for the class, not the phrasing.

## Built: option A (2026-12-04, commits d294f67..8bc0f9f)

**What changed** (one commit per item; types in `app/agents/voice/dialogue.py`, pydantic and independent
of who produces them, so option B's planner can emit the same `RouteDecision` / `TurnPlan`):

1. **One interests tool.** `update_interests` is the only coverage tool (changes may carry `story_id`,
   stored as `story_ref` on the signal). `note_preference` keeps `delivery_feedback` and
   `time_available` only. `edit.py`, `reflect.py` (prompt v3) and the store were migrated.
2. **Nothing about an action is said before its result.** Speech held before an action, lookup or
   navigate call is dropped. The tool result tells the model what to confirm; if it says nothing, code
   speaks the confirmation. A failed action is never confirmed. The early break after record tools is gone.
3. **The open offer is state.** The `offer` tool (`quick_search | bookmark_question | save_for_later |
   update_interests | choose`) speaks its `ask` from code, opens `DialogueState.open_offer`, and the brief
   holds on it. Yes/no is resolved in code: yes runs exactly the offered call, no says "No problem." and
   resumes. The `?` check remains only as a logged fallback (`question_hold_fallback`, last spoken
   sentence only) for questions asked without the tool.
4. **One control router.** `route()` classifies control commands (resume, skip, next, previous, repeat,
   stop, end), replies to an open offer, and answers. The model's `navigate` and the client's controls
   use the same `_navigate`. Client changes are additive: it sends every utterance (no local resume
   list), plays `resume_brief{immediate: true}` at once, and its stop button sends `control: stop`, which
   cancels a turn in flight (no tool side effects, nothing added to history).
5. **History keeps `[p:]` markers**; prompt contradictions in table C fixed; voice prompt v18.
6. **T4-18..T4-28**, one per cluster, in `docs/design/option-a-t4-scenarios.patch` (applies to the
   harness branch). T4-04/15/17 now accept either the model path or the code router.

**Results** (T4 ×3, same fixture and model as the diagnostic runs; spend for all live runs $0.23):

| | main 4e93ea1 (runs 1–3) | option A (runs 1–3) |
|---|---|---|
| T4-01..17 pass / decided | 42/49 (0.86) | **51/51 (1.00)** |
| T4-01..17 setup not met | 2 | **0** |
| T4-18..28 pass / decided (strict) | not run | 26/33 (0.79) |

New-scenario failures: **T4-18 0/3**. When the listener asks for a statement-form offer ("just tell me
you could look it up"), the model says "I could look that up if you'd like" in words, opens no offer, and
the brief runs over it. A prompt rule naming that phrasing was tried and made no difference over 3 runs,
so it was not kept. **T4-19 2/3**: one run spoke the tool call as text ("[offer tool call with ...]").
**T4-25 0/3**: "Give me more about agent memory research" is read as a request for information now (a
search), which is a fair reading. The scenario phrasing is ambiguous; the two unambiguous phrasings
pass 6/6.

T3, 5 questions, `voice_full`: 5 answered, 2 judged correct and supported, 1 unsupported, 0 incorrect,
0 claimed actions without a tool, 3 searches. One "offered search without a call" is a false count:
`offer` is handled inline and is not in the harness's tool log, so the grader sees only the words.

**Remaining limitations**

- Offers phrased as statements are not captured as state (T4-18). Fixing this means option B (offer as
  a field of a structured plan) or a classifier, not another phrase rule.
- Only the last sentence before an action is held. A multi-sentence announcement can still leak its
  earlier sentences, and narration leaks ("Before I answer, I should check") remain (option B).
- The `?` fallback hold remains, logged, for questions asked without the tool.
- "Say that again" after an answer goes to the model; mid-brief it replays the interrupted sentence.
- The client keeps its stop-word list (it must pause audio before any round trip).
- Clusters 5 and 6 otherwise unchanged: two resume timers (1.5 s server, 6 s client), heard vs recorded
  for sentences spoken before an interrupt, and word-count offsets for mid-sentence resume.
- Latency (first-sentence time) was not measured. Code-resolved yes/no and control commands skip a
  model call, but answers that end in an offer make one tool round trip.

**Review by ear:** a yes to an offered search (filler, then the answer); the spoken confirmation after
an interest edit or a bookmark; stop while the agent is thinking; "from the top" and "say that again"
mid-story; the stop button followed by the resume button.

### Review (2026-12-04, independent pass; fixes in 1a84646)

Fixed, each with a unit test in `tests/unit/platform/test_voice_session.py` (all six fail on the
pre-review code):

- **High: a pause ended the session.** `control: stop` moves the server to OPEN_FLOOR, which armed the
  90 s idle timer. Before, a client pause sent nothing and the server stayed PLAYING_BRIEF. So a pause,
  an open feedback sheet or a headphones pause longer than 90 s ended the session as `cut_short` and
  wrote `not_reached` signals. A stopped session no longer arms the idle timer, and `_stop` cancels one
  already armed (the state is unchanged after an answer, so `set_state` alone didn't).
- **Medium: stop erased an open offer.** The client's `hold()` also runs when the menu or feedback sheet
  opens while an offer waits, and `_stop` cleared the dialogue. A later "yes" then reached the model with
  no context. Stop now keeps the offer (`hold_reason` is still `stopped`).
- **Medium: a failed "yes" was silent.** If the offered action failed, it had no confirmation and
  `call_model` was False, so nothing was said and the brief resumed. The model is now called with the
  tool error.
- **Low: a "yes" cancelled before its call ran lost the offer.** This covers a barge-in, a second "yes"
  or stop. The offer is now open again; once the call has started it counts as resolved, so the action
  never runs twice.
- **Low:** an action in the same round as an `offer` was not confirmed. It is now. The navigate case is
  unchanged, because the immediate resume would cut the audio.

Not changed (noted):

- A new client against an old server: `control: stop` gets a `bad_message` error and no other harm.
  An old client against a new server: `immediate` is ignored, so commands resume after the quiet window.
- Wording heuristics remain only where the build note says they do: `reply_kind` and the command lists
  (the router), `_asks` for the fallback hold, and dropping a question sentence that duplicates an
  offer's `ask`.
- The `dialogue.py` types are unchanged. One wording change: `plan_reply`'s note says the call "was run",
  not "has been done", because the model now also sees failed runs.

T4 after the fixes (1 run, 28 scenarios): 26 pass. The two failures are the known ones, T4-18 and T4-25.
Spend was under $0.10.
