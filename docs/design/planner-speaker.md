# Voice agent, option B: planner / speaker (2026-12-04)

Status: **built, off by default** (`voice.architecture: single` in `config/agent.yaml`). Branch
`claude/voice-planner-speaker-1796426798`, on top of option A (`docs/design/agent-root-causes.md`).

## Why

Option A gave the conversation explicit state (open offer, one router, yes/no in code, one interests tool),
but one streamed model call still answers, picks actions and speaks. Its remaining failures all come from
that: speech can still carry a decision. An offer said as a statement opens no state (T4-18, 0/3 on A), a
tool call can be spoken as text (T4-19, 1 of 3 runs on A), plans get narrated, and only the last sentence
before a tool call is held, so earlier ones leak.

Option B separates the decision from the words. A model that decides never speaks; a model that speaks
can't decide.

## Design

```
utterance ─► route() (A, unchanged) ─► control / yes / no ─► code (no model call)
                │
                ▼ answer
   ┌──── planner (voice.plan, Haiku 5.5) ── JSON only: PlannerDecision ────┐
   │      {intent, control, actions[], offer, answer{story_id, say, cite, length}}
   │      streamed: control, actions, offer arrive first ("head")         │
   │                                                                       ▼
   │   code: control → _navigate / stop   actions → the session's tool code (filler, confirmations
   │         from results)   offer → DialogueState.open_offer (asked by code, brief holds)
   │                                                                       │
   └─ speculative speaker (started with the planner) ── kept if the head has nothing to do
                                                                           ▼
                     speaker (voice.speak, no tools): plan + material + RESULTS → sentences, streamed
```

- **Types** (`app/agents/voice/dialogue.py`): `PlannerDecision`, `PlannedCall`, `ControlPlan`,
  `AnswerPlan`, `parse_plan` (lenient about fences and unknown keys/tools, strict about types), and
  `plan_head` (the decision without its answer plan, parsed from the partial stream once control,
  actions and offer are complete). Offers reuse A's `offer_from_args` / `Offer`; control reuses A's
  `ControlAction`; actions reuse A's tool code, confirmations (`merge_confirmations`) and `ActionOutcome`.
- **Prompts**: `prompts/voice.plan.md` v2 (decision rules: when to search, interests by intent, when to
  offer, control in longer remarks) and `prompts/voice.speak.md` v1 (the narrative and citation rules of
  voice v18, minus everything about tools, offers and control; it is told what was done and what the
  session asks after it). Both use the same cached context message as A (brief, stored set, corpus).
- **Session** (`session.py`, `run_planned()` inside `_run_turn`): everything around the model is shared with
  A: router, dialogue state, yes/no resolution (`plan_reply`), tool execution, filler, TTS grouping,
  history with `[p:]` markers, hold/resume, cancel on stop. B replaces only the model loop.
- **Speaker guard** (`planner.speaker_violation`): the speaker has no tools and is told never to offer or
  ask; a sentence that does anyway (tool text, "I could look that up…", "I can look up…") is not said,
  and a question that *ends* the answer is not said (a question inside it is). These enforce the
  speaker's contract; no state is ever inferred from them (B has no `?` fallback hold).
- **Code-owned follow-ups**: a search with no hits (or a timeout) opens a bookmark offer in code; a
  `get_story` with no stored note and no planned search triggers a search for the story's headline.
- **Config**: `voice.architecture: single | planner_speaker` (env `VOICE_ARCHITECTURE` overrides),
  `voice.planner_speculate: true`, `budgets.voice_turn.input_tokens_planner_speaker: 200000` (three calls
  over ~40k cached tokens; 100k refused the third call in the first live smoke). Model roles `voice.plan`
  (Haiku 5.5, reasoning off) and `voice.speak` (TBD → dev_default, the same model as `voice.turn`).
- **Protocol**: unchanged. The client sees the same `transcript`, `state`, `resume_brief`, `tts_chunk`
  messages; debug events add `plan:` and `planner output:` lines.

### Latency design

The planner is a whole extra model call before any answer word, so three things keep it off the
critical path:

1. **Fast paths** (from A): control commands, yes/no to an open offer and "go on" never call the planner.
   A yes to an offered search runs it and calls only the speaker.
2. **Head streaming**: the planner writes control, actions and offer before the answer plan. Code acts on
   them as soon as they've streamed (a search starts, with its filler, before the answer plan is written).
3. **Speculative speaker**: the speaker starts at the same time as the planner. If the head has nothing to
   do (an answer-only turn, most turns) its sentences are released as soon as the head is in; otherwise it
   is cancelled and the speaker runs after the actions with the full plan and results. Cost: one extra
   speaker call (~$0.0005, cached prefix) on turns that act. With speculation the answer plan (gist,
   cites) is only used when the speaker runs after the plan.

## Results (live, 2026-12-04, post-merge code)

All runs used OpenRouter only (`env -u CLAUDE_API_KEY -u ANTHROPIC_API_KEY`), Haiku 5.5 for every voice role,
with the architecture selected by `VOICE_ARCHITECTURE`. The A and B runs were interleaved (A1, B1, A2, B2, A3,
B3) so that search and model drift hit both arms alike.

### T4 (28 scenarios × 3 runs each)

| | A (single) | B (planner_speaker) |
|---|---|---|
| scenario-runs passed / decided | 77 / 84 (0.92) | **83 / 84 (0.99)** |
| scenarios passing every run | 25 / 28 | **27 / 28** |
| setup not met | 0 | 0 |
| T4-18 offer as a statement holds the brief | 0 / 3 | **3 / 3** |
| T4-19 question followed by more sentences holds | 3 / 3 | 3 / 3 |
| T4-20 "yes" runs exactly the offered search | 2 / 3 | 3 / 3 |
| T4-25 interest edit, phrasing 1, one tool | 0 / 3 | **3 / 3** |
| T4-01 interrupt → answer → resume | 3 / 3 | 2 / 3 |

Every other scenario passed 3 / 3 on both. B's one failure, T4-01 run 2, was an empty answer. The
speculative speaker was kept (answer-only head), produced 90 output tokens, and no sentence was said. Most
likely its single sentence was dropped by the guard or held as a closing question. It did not reproduce
in 5 diagnostic reruns, all of which passed. The debug log wasn't on for that run, so this cause is not
confirmed. The reruns did show the speaker's meta talk ("the material answers it directly"); see the
limitations below. In earlier runs before the fixes, B's T4-28 did not meet its setup 2 of 3 times. The
cause was a bookmark offer carrying its question under `question`, which was rejected. The planner prompt
v2 and the `question` alias fixed it.

### Latency (T4 turns that call a model, measured from the `say` step to the first agent transcript)

| | A median | A mean | A p90 | B median | B mean | B p90 |
|---|---|---|---|---|---|---|
| first agent sentence | 1.80 s | 1.70 s | 2.34 s | **1.19 s** | **1.20 s** | **1.72 s** |
| first non-filler sentence | 1.89 s | | | **1.24 s** | | |
| answer after a search (from search end) | 1.15 s | | | 0.95 s | | |

B is about 0.6 s faster, not slower. Two reasons:
- A holds each sentence until the next sentence or tool call arrives, so that a sentence followed by a
  tool call can be dropped. B's speaker can't call tools, so its sentences are released at once.
- The speculative speaker runs alongside the planner. The planner head takes about 1.1–1.6 s; the
  speaker's first token comes at about 0.8–1.0 s and waits only for the head.

Turns that act cost one more serial call (planner, then the action, then the speaker). In "yes" turns
that run a search, the search time dominates for both architectures.

### T3 (10 questions, `voice_full` arm, shared search cache, judge `openai/gpt-6.2-sol`, compact evidence)

| | A | B |
|---|---|---|
| correct, supported | **6** | 3 |
| unsupported | 2 | 6 |
| incorrect | 1 | 1 |
| abstained | 1 | 0 |
| answered / partial | 9 / 1 | 7 / 3 |
| quick_search calls | 7 | 9 |
| claimed an action without a tool / offered a search without a call | 0 / 0 | 0 / 0 |

**Diagnosis of B's lower grounding score.** Search behaviour was nearly the same as A's: same questions,
near-identical queries. The differences:
- B searched on t3-005, where A answered from the corpus.
- B ran two narrower searches on t3-010.

Search use is not the cause. In the six questions B got "unsupported", the judge's reasons are inferences
the speaker added *between* supported facts:
- t3-001: "means sending your data to their services"
- t3-003: "a reviewer's tests were still underway"
- t3-005: "sources disagree on how much has been raised", from the extra search, whose results
  conflicted with the corpus figure
- t3-010: "multiple engineering hires", "dozens of deployments"

These are rounding and connective claims, not invented facts. Two things in the speaker setup explain them:
1. The speaker prompt keeps v18's narrative rules ("connect sentences: That matters because…"). The speaker
   has no tool loop and no "did I just search for this" grounding moment, so it writes the connections
   itself and fills them with inference.
2. With speculation, the speaker starts before the planner's answer plan (gist plus cites) exists, so
   the narrow `say` gist never constrains it. After an action, the speaker sees the results as a text
   block (`RESULTS`, at most 6,000 characters per result) instead of a tool result in the conversation.

t3-002, t3-008 and t3-009 failed the same way on both arms: an over-broad conclusion, "can't run it in
the background", and a misread clarification. With n = 10 and one run, 6 vs 3 is not statistically
significant (Fisher exact, p ≈ 0.37). It is still a consistent direction, so it is treated as a real
regression until a larger run says otherwise.

### Spend

About $0.80 in total live spend, under the $4 cap:

| item | cost |
|---|---|
| development smokes and diagnostics | about $0.17 |
| final T4 (6 runs) | about $0.10 |
| T3 voice (both arms) | about $0.04 |
| T3 judge | $0.49 |
| T4-01 reruns | about $0.003 |

## Limitations

- **Grounding of the speaker (T3).** See the diagnosis above. The likely fixes are:
  - a speaker prompt rule against connective claims not in the material;
  - running the speaker after the full plan when the plan cites search results;
  - giving the speaker the results as tool messages.
  None of these was tried here.
- **Meta talk.** The speaker sometimes says "the material says", "the search turned up" or "good
  question", against its prompt. The guard is phrase-based and catches only tool text and offers. A
  rule broad enough to drop these sentences would also drop answers that contain them.
- **The guard is phrase-based.** `speaker_violation` catches the phrasings that were seen (tool names,
  brackets, "I could…", "want me to…", "I'll keep an eye…"). A new way of offering in words would be
  said. No state is ever opened from it, so the worst case is a spoken offer with nothing behind it,
  not a stuck brief.
- **Speculation discards the answer plan.** On answer-only turns, `answer.say` and `cite` are only
  logged. The speaker decides what to say from the same context the planner had.
- **Cost per acting turn.** An acting turn makes three calls (planner, a speculative speaker that is
  cancelled, then the speaker), each over the ~40k-token cached prefix. That is why B has a separate
  200k-token turn budget. The dollar cost is small at about $0.0005 a call, cached.
- **T3 offer checks see words, not state.** B's offers are asked by code, after the speaker, from
  `open_offer`. T3's word-based "offered a search" check still counts them correctly, because the ask
  text is spoken. A check that reads `dialogue.open_offer` would be exact on both arms.
- **The T3 baseline arm can't hide `get_story` from the planner.** `RecordingModel.hide_tools` filters
  the tool list of a tool-calling request, and the planner has no tool list. See the harness changes
  below.

## Harness changes (eval/voice_eval, not committed here)

1. **Architecture selection: no code change needed.** `make_session` builds `VoiceConfig.from_agent_config`,
   which reads `VOICE_ARCHITECTURE`. All the runs above used `VOICE_ARCHITECTURE=… python -m
   eval.voice_eval.t4 run …` and `… t3 run …`. Recommended additions:
   - an `--architecture single|planner_speaker` flag on `t4 run` and `t3 run` that sets the variable,
     or passes a config override to `make_session`;
   - recording `meta.voice_architecture` and the `voice.plan` and `voice.speak` model ids in
     `run_meta.json` and `results.json`.

   Without these, a results file doesn't say which architecture produced it.
2. **First-sentence latency in T4 results.** Per turn that made a model request, record:
   - the time from the `say` step to the first agent transcript of that turn;
   - the time to the first non-filler agent transcript.

   Report the median, mean and p90 per run. This is how the latency table above was computed
   (scratch script `latency.py`).
3. **T3 baseline arm under B.** Disable `get_story` at the session level instead of in the model request,
   e.g. a `RecordingSession._run_voice_tool` override that returns a tool error for `get_story` (the
   planner would then fall back to search). Otherwise the baseline arm under B is not a baseline.
4. **T3 offer checks.** Read `session.dialogue.open_offer` (and the accepted offer) at the end of the turn
   instead of matching offer wording.

## Recommendation

**Keep `single` (A) as the default for now. Switch to `planner_speaker` (B) once its speaker grounding
matches A on a larger T3 run.**

B does what it was built for:
- It fixes every remaining T4 failure of A: statement offers (T4-18), interest edits (T4-25) and
  yes-runs-exactly-the-offer (T4-20). It goes from 0.92 to 0.99 at 3× runs.
- It makes a spoken decision structurally impossible, rather than merely detected.
- It is about 0.6 s faster to the first sentence, well inside the +0.7 s allowance.

But on T3, B's answers had more unsupported connective claims (3 vs 6 correct-supported; small n, not
significant). Grounding is the product's core promise, so B should not ship as the default until that
is fixed and measured.

Suggested next step: a speaker prompt v2 with a "no claims between the facts" rule, and the speaker
always run after the plan when the plan cites search results. Then rerun T3 on 30 questions ×2 per arm
(about $3 with this judge) and switch the default if B is at least equal to A.
