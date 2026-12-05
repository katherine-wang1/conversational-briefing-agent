# Voice agent, option B: planner / speaker (2026-12-04)

Status: **built, v3 (code-selected evidence) measured, off by default** (`voice.architecture: single`
in `config/agent.yaml`; B is `planner_speaker`, with `voice.planner_evidence: retrieve` for v3 or `plan`
for v2; see [v3](#v3-code-selected-evidence-coverage-verdict-code-decides-the-search-2026-12-05) for the
decision). Branch `claude/voice-planner-speaker-1796426798`, on top of option A
(`docs/design/agent-root-causes.md`).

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

(v1. In v2 the speaker waits for the answer plan's evidence, so point 3 applies only to plans that
need no evidence, and the planner writes its answer before its actions, so point 2's head is the
whole plan. See v2 below.)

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

## v3: code-selected evidence, coverage verdict, code decides the search (2026-12-05)

v2 left one trade-off. A model step (the planner) picked the evidence, so the speaker couldn't start
until the planner had finished. The search decision was also the planner's free choice. v3 removes both
by design. It was one bounded attempt, with a hard stop if the numbers came out clearly off.

### Design

```
utterance ─► route() (A) ─► control / yes / no ─► code
                │ answer
                ▼
   code: EvidenceRetriever.retrieve(utterance, last 2 turns, focus story)   ~1 ms
                │
       ┌────────┴──────────────────────────────┐
       ▼                                       ▼
 speaker (voice.speak v2) on the        planner (voice.cover.md, v5) over the same items:
 retrieved EVIDENCE, from t = 0          {intent, control, answer, offer, coverage, search, also, actions}
 sentences queued, NOT said             head = control, answer, offer, coverage (streamed first)
       │                                       │
       └──────────► code: coverage_step(verdict) ◄┘
            yes / none_needed     → say the held sentences now; actions and offer after
            partly                → say them, then offer quick_search(search) as state
            asked-first offer     → say them, then ask that offer
            no + `also` resolves  → drop them unheard; new speaker on evidence + named CORPUS items
            no                    → drop them unheard; filler, quick_search now, new speaker on evidence + results
            control / no answer   → drop them; navigate, or run the actions and confirm
```

- **Retrieval** (`app/agents/voice/retrieval.py`). BM25 with light stemming runs over CORPUS facts and
  reactions, passages, the stored set's summaries (`stored:<story>`), story notes (`note:<story>:<n>`,
  loaded in the background at `hello`, at most 0.3 s wait on the first turn) and earlier search hits.
  - The query is the utterance (weight 1) plus the last two turns (0.4 if the utterance has fewer than
    two content words, else 0.1).
  - The story in focus gets a bonus: the last answer's story, or the story playing.
  - At most 8 facts, 3 passages, 2 stored and 4 web items are kept; anything under 20 % of the top
    score is cut. That is about 13 items.
  - Retrieval takes 0.2–5 ms.
  - The local embedding model (fastembed bge-small, `newsroom` extra) was measured: 4 ms per query, but
    0.7 s to embed 300 items and 1–5 s to load, in the web process. That doesn't fit a per-session start
    (or T3's one-question sessions), so it isn't used.
- **Coverage verdict, then a rule in code** (`dialogue.CoveragePlan`, `coverage_head`, `coverage_step`).
  - The planner answers one narrow question over the retrieved items: `yes | partly | no |
    none_needed`. It also returns a search query, `also` (CORPUS ids for what retrieval missed),
    actions (never a lookup) and an offer.
  - The step and its reason are logged (`coverage: … -> step (why)`), and `timings` records `coverage`,
    `step`, `verdict_ms`, `hold_ms` and `retrieve_ms`.
- **Hold.** The speaker's sentences stay in its queue until the verdict head has streamed.
  - On the answer paths they are said at once. The rest of the plan (query, actions) streams meanwhile;
    actions are confirmed and the offer is asked after the answer.
  - On `no`, control or no answer, they are dropped unheard.
  - `hold_ms` measures how long a ready first sentence waited. In practice it was 0 on most turns: the
    verdict (0.9–1.4 s) arrived before the speaker's first sentence.
- **Kept from v2.** Evidence ids with short aliases, speaker prompt v2 (cite every factual sentence,
  nothing between the facts), the guard, retry, then fact fallback (never silence). One addition:
  `speaker_form` says "the evidence I have…" as "what I have…".
- **Config.** `voice.planner_evidence: retrieve` (v3, the default for B) or `plan` (v2), overridden by
  env `VOICE_PLANNER_EVIDENCE`. A yes to an offer still takes v2's code path: it runs the offered
  action and speaks from the result.
- **Tests.** `tests/unit/platform/test_voice_retrieved.py` (fake models) covers:
  - retrieval: ranking, focus, conversation weight, stored, notes and web items;
  - the coverage rule table and the parser;
  - the speaker started before the planner, on the retrieved evidence;
  - held output dropped on search;
  - `hold_ms`;
  - release on the verdict head before the rest of the plan;
  - partly → offer → yes runs it;
  - expand without search;
  - asked-first offer, action-only, control, unreadable verdict, empty search → bookmark offer.

### Results: A vs B v1 vs B v2 vs B v3

The setup was the same as v2:
- OpenRouter only, Haiku 5.5 for every voice role, harness from `claude/compassionate-cori-qf0wif`
  (not committed).
- T3: `voice_full`, first 30 questions, judge `openai/gpt-6.2-sol`. A and B v3 were rerun on one shared
  search cache, seeded from v2's A cache.
- T4: 28 scenarios × 3, A and B v3 interleaved.
- Latency: T4 pooled over 3 runs (69 model turns per arm). T3 is from `t3 compare`.

A's v3-day column is this run. Its v2-day numbers are in brackets.

| | A (single) | B v1 | B v2 (planner v4) | **B v3** |
|---|---|---|---|---|
| T3 correct, supported | **17** [17] | 3 of 10 | 17 | 11 |
| T3 unsupported | 7 [10] | 6 of 10 | 6 | 12 |
| T3 incorrect / abstained | 2 / 4 [2 / 1] | 1 / 0 | 3 / 4 | 6 / 1 |
| paired vs A (both / A only / B only / neither), McNemar p | | | 10 / 7 / 7 / 6, p = 1.0 | 7 / 10 / 4 / 9, p = 0.18 |
| T3 quick_search / offers opened as state | 16 / 0 | 9 / – | 10 / 11 | 4 / 19 |
| T3 first sentence, median (p90) | 1.42 s (2.04) | – | 2.31 s (4.16) | **1.20 s (1.66)** |
| T3 first non-filler, median (p90) | 1.90 s (7.43) | – | 2.76 s (6.96) | **1.25 s (4.80)** |
| T4 passed / decided (3 runs) | 81 / 84 | 83 / 84 | 83 / 84 | 77 / 77 (+7 setup not met) |
| T4 first sentence, median (p90) | 1.82 s (2.35) | 1.19 s* | 2.45 s (3.10) | **1.21 s (1.69)** |
| T4 first non-filler, median (p90) | 1.84 s (2.46) | 1.24 s* | 2.48 s (3.14) | **1.25 s (2.47)** |

\* v1 was measured with a scratch script on 2026-12-04.

On T4, A failed T4-18 (statement offer) in all 3 runs. B v3 failed nothing it was graded on, but 7
scenario-runs didn't meet their setup, so they weren't graded:
- T4-01 ×1 and T4-02 ×3 expect a closed answer, and B v3 ended them with "Want me to look up the
  rest?";
- T4-21 ×3 is a rhetorical-question answer that also ended on that offer.

That is the `partly → offer` rule firing on closed factual questions.

### Diagnosis

**Latency is solved by design.** Retrieval takes about 1 ms. The speaker starts at t = 0. The verdict
head arrives at 0.9–1.4 s, usually before the speaker's first sentence (`hold_ms` 0). B v3's first
sentence is 0.6 s faster than A on T4 and 0.2 s faster on T3. First non-filler is also faster, because
"partly" answers don't search.

**Grounding is clearly worse: 11 vs 17 correct-supported, 12 vs 7 unsupported, 6 vs 2 incorrect.**
The judge's reasons show two causes, both from the design rather than the wording.

1. **Absence claims from a retrieved subset.** The speaker is told to say first when the evidence
   doesn't answer. With a retrieved subset, "the evidence" is not "what the brief has". So it says
   "Amazon gives no comparison with OpenAI or Anthropic" (t3-001, t3-013), or "nothing on OpenAI's
   valuation" (t3-016, a bare "Open AI" follow-up where the conversation context pulled the Amazon
   items). Each time the CORPUS had the fact, and the judge marked it *incorrect*.
   - BM25 ranked passages and the stored line above the one fact that answered.
   - The planner, which sees the whole CORPUS in its prefix, could have named the fact in `also`, but
     never did.

   In v2 the planner cited the facts with the whole CORPUS in view, so this failure couldn't happen.
   It is the cost of selecting evidence without a model.
2. **The coverage verdict collapses to "partly".** 19 of 30 T3 answers ended with a search offer and
   only 4 searched (A: 16). On questions where A's search found the answer (news about a category,
   stories beyond the brief, what something means), B v3 answered from the subset, filled in around
   it, and offered to look up "the rest". The judge marked these *unsupported*: added details, wrong
   attributions (t3-006/010/017/018/024/025). The verdict was meant to make the search decision
   principled. In practice it moved v2's "offers instead of searching" into a code rule that the
   planner triggers with "partly". The same rule also breaks closed answers in T4.

Neither fix fits this attempt's scope.
- The first needs retrieval whose recall matches the planner's view of the CORPUS: dense retrieval
  warmed at session start, or always including every fact of the story in focus. It also needs a
  speaker that never asserts absence.
- The second needs a better-calibrated coverage judge, or a rule that searches on "partly" too. That
  undoes the offer half of the spec.

Both are more prompt and rule tuning on the same trade-off, so per the hard stop v3 ends here.

### Decision

**Keep `voice.architecture: single` (A) as the default.** B v3 meets the latency condition by a wide
margin: T4 first sentence 1.21 s vs 1.82 s. It fails the grounding conditions:
- T3 correct-supported is 11 vs 17 (needed ≥ 17, or ≥ 16 with p > 0.5; McNemar p = 0.18);
- unsupported is 12 vs 7 (needed ≤ 8).

T4 is mixed. B v3 passes 77 of 77 graded scenario-runs against A's 81 of 84. But 7 runs weren't
graded, because its "partly" offers turned closed answers into open ones. That doesn't count as ≥ A.

B v3 stays in the code behind the flag (`planner_speaker` with `planner_evidence: retrieve`; `plan`
gives v2).

What this round shows: speed comes from starting the speaker on code-selected evidence, and grounding
comes from evidence chosen with the whole corpus in view. v3 has the first without the second. A next
attempt would be:
- retrieval with the planner's recall (all facts of the named or focused story plus dense ranking,
  warmed at `hello`);
- a speaker that answers what the items say and never claims what they lack;
- `partly` treated as `no` (search) unless they asked to be asked.

### Spend (v3)

About $1.59 of live spend, under the $4 cap:

| item | cost |
|---|---|
| T3 judge (two runs of 30) | $1.23 |
| T3 voice (A and B v3, 30 each) | $0.14 |
| T4 (3 runs of A, 3 runs of B v3) | $0.13 |
| smokes and probes | $0.10 |

The embedding probe ran locally at no cost.

## v2: a grounded speaker (2026-12-05)

v1 lost on spoken-answer grounding (T3, 10 questions: 3 correct-supported vs A's 6; see the v1
results below). v2 treats that as a design problem, not a wording problem.

### Root causes (confirmed)

1. **The speaker spoke before it knew its evidence.** The speculative speaker started with the
   planner, before the answer plan (story, cites) existed, and its words were kept on every
   answer-only turn. The plan's cites were only logged. So on most answer turns, nothing told the
   speaker which facts the answer rests on.
2. **Search results reached the speaker without citable ids.** They came as a `RESULTS` text block,
   and the prompt said "search results have no ids: attribute them to the outlet". Nothing tied a
   sentence about a search result to the result.
3. **The prompt asked for connective narration.** Prompt v1 kept v18's "connect sentences ('That
   matters because…')". With no item behind them, those connections were inference: "means sending
   your data to their services", "sources disagree".
4. **The guard could leave silence.** `say_from_speaker` dropped offers, tool text and a closing
   question. Nothing checked that anything was left, which is the likely cause of T4-01 run 2's empty
   answer.

Confirmation: in v2's T3 run, on questions where neither arm searched, B v2 is as good as A (7 vs 7
correct-supported of 14). In v1 the same kind of question failed on the added inferences.

### What changed

- **An explicit evidence set.** `EvidenceIndex` (`planner.py`) maps each citation id to its text:
  - CORPUS facts and passages, from the source packs;
  - note facts, stored summaries and search hits (by doc id), registered as `get_story` and
    `quick_search` return them, so later turns can cite them too.

  The speaker's tail now carries an `EVIDENCE` block: the items the plan cites, plus this turn's
  lookups with their ids. A plan with no cites but a story gets that story's facts. Unknown ids are
  logged.
- **Evidence-gated start.** The speaker starts once the answer plan has closed in the planner's
  stream (`plan_complete`), not when the stream ends; with actions, after they run. The speculative
  early start is kept only when `PlannerDecision.needs_evidence` is false: no action, no cited item
  and no story (a general term, their interests, chit-chat). Control and yes/no never reach the
  speaker anyway.
- **Speaker prompt v2.** Every sentence that states something about the world ends with markers from
  the EVIDENCE (or from a CORPUS / STORED line it names). Only framing goes uncited: naming the story,
  "it isn't clear yet", a general-term explanation. The prompt also bans:
  - implications, consequences and judgements of the sources;
  - rounding ("dozens", "several");
  - characterisation that no item makes.

  When two items give different figures, the speaker gives both, each with its outlet. "That matters
  because" is gone.
- **Planner prompt v3 → v4.** `cite` is the answer's evidence set. CORPUS facts carry short labels in
  the B prefixes (`- fact f12: …`), and the planner cites those. v4 writes the answer, with its
  evidence, *before* the actions, and searches only for what the cited items leave open (see the
  diagnosis below).
- **Short handles.** A passage id is about 20 tokens. The planner cites fact labels, and the speaker
  sees the evidence ids as `e1`, `e2`, …; `unalias` maps them back before anything is spoken,
  recorded or resolved to a source. In a live probe, the plan time dropped from 1.4–2.1 s to
  1.25–1.6 s.
- **Never silence.** If nothing the speaker wrote could be said:
  1. it is asked once more, and told why (`retry_note`);
  2. if that also fails, the session says the first evidence fact as written, or failing that,
     "Sorry, I don't have a clear answer to that from what I have."
- **Diagnostics per turn** (`timings`): `speaker_sentences`, `speaker_uncited`,
  `speaker_cites_outside` (cites outside the evidence), `speaker_retry`, `speaker_fallback`,
  `evidence_items`, `plan_ms`.
- **Unit tests** (`tests/unit/platform/test_voice_planner_speaker.py`, fake models), one for each:
  - the speaker waits for the plan and sees its evidence;
  - the speaker starts when the object closes, not at the stream's end;
  - speculation is kept only for no-evidence plans;
  - a story's facts are used when there are no cites;
  - the evidence index (corpus, search, note);
  - aliases and fact labels round-trip;
  - the retry, then the fact fallback, then the plain line;
  - v4 key order with a search.

### Results: A vs B v1 vs B v2

All runs: OpenRouter only, Haiku 5.5 for every voice role, eval harness from
`claude/compassionate-cori-qf0wif` at 3ba6f3c (not committed here). T3 used the `voice_full` arm on the
first 30 questions, one shared search cache (from the A run), and judge `openai/gpt-6.2-sol` (passed
with `--judge-model`, since this branch's `judge.qa` role is stale). T4 used 28 scenarios × 3 runs,
with A and B interleaved. B v1's T3 numbers are from 10 questions (v1 results below), so they are a
proportion, not a paired comparison.

| | A (single) | B v1 | B v2, planner v3 (actions first) | **B v2, planner v4 (evidence first)** |
|---|---|---|---|---|
| T3 n | 30 | 10 | 30 | 30 |
| correct, supported | **17** | 3 (of 10) | 13 | **17** |
| unsupported | 10 | 6 (of 10) | 11 | **6** |
| incorrect | 2 | 1 | 4 | 3 |
| abstained | 1 | 0 | 2 | 4 |
| answered / partial / deflected | 22 / 7 / 1 | 7 / 3 / 0 | 20 / 10 / 0 | 18 / 12 / 0 |
| paired vs A (both / A only / B only / neither), McNemar p | | | 9 / 8 / 4 / 9, p = 0.39 | 10 / 7 / 7 / 6, p = 1.0 |
| quick_search calls / offers opened as state | 15 / 1 | 9 / – | 21 / 0 | 10 / 11 |
| T3 first sentence, median (p90) | 1.44 s (2.52) | – | 1.34 s (2.81) | 2.31 s (4.16) |
| T3 first non-filler, median (p90) | 2.31 s (8.06) | – | 4.45 s (6.25) | 2.76 s (6.96) |
| T4 passed / decided (3 runs) | 81 / 84 | 83 / 84 | 28 / 28 (1 run) | **83 / 84** |
| T4 first sentence, median (p90) | **1.76 s (2.39)** | 1.19 s (1.72)* | 2.73 s (3.56) (1 run) | 2.45 s (3.10) |
| T4 first non-filler, median (p90) | **1.81 s (2.59)** | 1.24 s* | – | 2.48 s (3.14) |

\* v1's latency was measured on 2026-12-04 with a scratch script. In this run, A measured 1.76 s with
the harness, against 1.80 s with the script, so the two are comparable.

On T4, A failed T4-18 (a statement offer) in all 3 runs. B v2 failed it once: the planner opened no
offer and the speaker said it couldn't tell. Every other scenario passed 3 / 3 on both.

### Diagnosis of what is left

**The speaker is grounded now.** Under v4, B's unsupported answers fall from A's 10 to 6. Most of
those 6 are attribution slips (an outlet named for a figure that came from another snippet) or the
judge refusing the session's own bookmark confirmation, which A gets too. They are not added
inferences.

**What still separates B from A is the planner's search decision.** It is made in one pass, before any
answer is drafted:
- **Actions first (v3):** the planner over-searched. It ran 21 searches to A's 15, including on six
  questions the corpus answers. On those six, A got 6 right and B got 3, as web snippets displaced
  better corpus facts.
- **Evidence first (v4):** grounding matches A (17 vs 17). But the planner now *offers* the search
  in 9 answers instead of running it, against its prompt ("never offer what you can just do now").
  That is the "offering instead of acting" pattern from cluster 2, moved into the plan. It explains
  the extra partial answers and abstentions.

A decides to search while drafting its answer, which is a better-informed moment than either planner
ordering. Two rounds of reordering moved the error rather than removing it, so v2 stops here instead
of adding prompt rules for it.

**The latency gain is gone.** v1's speed came from the speculative speaker running alongside the
planner, and that early start is exactly what spoke without evidence. Gating the speaker on the
evidence puts planner and speaker in series:
- the planner takes about 1.3 s to a closed object;
- the speaker takes about 0.7–1.0 s to its first token, and about 1.1 s to its first sentence.

So B v2 is about 0.7 s *slower* than A to the first sentence on T4 (2.45 s vs 1.76 s), where v1 was
0.6 s faster.

### Decision

**Keep `voice.architecture: single` (A) as the default.** B v2 now matches A on grounding (T3 17 vs 17
correct-supported, fewer unsupported) and keeps its conversation-control lead (T4 83 vs 81 of 84). But
it fails the other condition: it loses its latency gain and is about 0.7 s slower than A. Its
evidence-first planner also offers searches it should run. B stays in the code, off by default, with
planner v4 and speaker v2.

What B would need to become the default:
1. **Evidence available at t = 0, without the planner.** Code could select the evidence (lexical or
   embedding retrieval over the labelled CORPUS facts, the story at the POSITION line, and the stored
   notes), so the speaker can start in parallel with the planner *and* know its evidence. The planner
   would then decide only actions, offers and control. This removes the serial planner → speaker
   step, which is v2's whole latency cost.
2. **A search decision made with sight of the evidence.** For example, the planner returns
   `covered: full | partial | none` over the retrieved items, and code turns `partial` or `none` into
   a search. Offers for a search would then come only from an explicit `ask_first` flag. That keeps
   both "search when needed" and "never offer what you can do" in code.
3. A re-run of T3 (30 questions, ideally two seeds per arm) and T4 3× against these targets: no
   significant T3 drop, a point estimate within 1–2 answers of A, and a first sentence at or below
   A's.

### Spend (v2)

About $2.44 in total, under the $5 cap:

| item | cost |
|---|---|
| T3 voice runs (A, B v2 with v3, B v2 with v4; 30 questions each) | about $0.21 |
| T3 judge (`openai/gpt-6.2-sol`, three runs of 30) | $1.84 |
| T4: 3 runs of A, 3 runs of B v2, plus two smoke runs | about $0.36 |
| latency probes | about $0.03 |

## v1 results (live, 2026-12-04, post-merge code)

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

- **Grounding of the speaker (T3), v1.** Addressed in v2 (evidence set, citations, gated start).
  v1's candidate fixes were:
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

(v1 notes. Items 1, 2 and 4 are now in the eval harness on `claude/compassionate-cori-qf0wif`
(`--voice-architecture`, first-sentence and first-non-filler latency, offers read from state), with
`t3 compare` for paired A-vs-B tables; v2's runs used it.)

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

## Recommendation (v1, superseded by the v2 decision above)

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
