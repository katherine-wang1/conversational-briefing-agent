# Expanding the Aperture: A Voice-First Briefing Agent That Learns What You Care About Without Narrowing What You See

*Draft for the CS329Z final report (8 pages, ICLR format, references excluded). Markdown now; LaTeX later.*

<!--
Drafting notes (remove before conversion)
- Status: Abstract, Introduction, Related Work, Environment & Data, Methods, Safety & Ethics drafted
  from the repo as of 2026-12-01 (branch with docs/eval-plan.md). Results and Discussion are outlines
  with table shells only: every number there comes later from frozen runs (tags eval-v1 / eval-v2).
- Where the repo's documents disagree, docs/plan.md, docs/eval-plan.md and the code win over the
  original technical design (docs/02-technical-design.md).
- Numbers quoted in Methods are development observations (smoke runs), not evaluation results. Each
  has a source comment so it can be checked or cut.
- [verify] marks a fact or citation someone must check before submission.
- Page budget (approx.): Abstract+Intro 1.0, Related Work 0.6, Environment & Data 0.9, Methods 2.0,
  Results 2.5, Discussion 0.4, Safety & Ethics 0.5 (check whether the course counts it; ICLR does
  not count ethics/reproducibility statements [verify course rule]).
-->

## Abstract

Keeping up with a fast-moving field such as AI is limited less by access to information than by the
time and attention needed to filter it. We present a voice-first briefing agent that acts as a
personal chief of staff: each morning it delivers a spoken, podcast-style brief of about four minutes
covering six stories, lets the listener interrupt at any point to ask grounded follow-up questions,
and updates a model of the listener's interests and delivery preferences from what they say and do.
The system separates a shared, user-blind newsroom, which ranks the day's news per beat and writes
cited story notes, from a per-user pipeline that plans and runs bounded searches, scores an 80-story
candidate pool, selects stories in code under slot constraints that reserve room for an unlabelled
exploration story, pre-fetches verbatim source passages, writes the brief with sentence-level
citations, and checks every claim before it is spoken. We evaluate on news days from
November–December 2026, rebuilt from dated feeds and collected live, with hindsight importance labels
from coverage, a panel of simulated users with hidden and drifting interests, and a real user. Against
an importance-only baseline and a single-call naive agent, the full agent **[TODO: RQ1 result]**;
removing the exploration slot **[TODO: RQ2 result]**; **[TODO: X]%** of brief claims are supported
by their cited passages **[TODO: RQ3]**; pre-fetching **[TODO: RQ4]**; learned interests reach a
rank correlation of **[TODO: RQ5]** with hidden profiles; and **[TODO: RQ6]** of 50 planted
injections succeed. We release the code, configurations and evaluation harness.

## 1 Introduction

**The problem.** AI news is scattered across lab blogs, papers, forums and business and policy press,
and it moves daily. People who need to stay current (students, researchers, engineers, investors)
mostly lack not sources but time to filter them, and the moments they do have, such as a commute, suit
listening better than scrolling. What they want is closer to a human chief of staff than to a feed:
"here is what happened, what do you want to dig into?", followed by a real back-and-forth, and a
briefer who remembers what they cared about next time without over-indexing on it.

**Why an agent.** A static daily summary or a ranked feed does not meet this need. The task combines
four capabilities that interact:

1. *Retrieval and selection under competing objectives.* Each brief trades off what matters in the
   world, what matters to this listener, and exploration of topics that widen their view rather than
   reinforce a filter bubble.
2. *Memory written from conversation.* Interests are inferred from what the listener asks about,
   skips, saves or states, together with how they want information packaged (length, depth). Memory
   must decay stale interests and leave room for new ones.
3. *Latency-aware tool use.* Spoken conversation feels broken after a few seconds of silence, so the
   agent prepares the material for likely follow-ups before the brief and searches live only when its
   prepared material cannot answer.
4. *Grounded dialogue.* A confident but wrong news briefing is a real harm, so every news claim the
   agent speaks should be traceable to a source passage.

**Approach.** We split the system along the line between shared and personal knowledge. A
*newsroom*, shared by all users and unable by construction to read any user data, collects headlines
for three beats (AI; energy; physical AI and robotics), ranks the day's stories with one editor model
call per beat, and writes a *story note* per story whose facts each quote a fetched source. A
*chief-of-staff* pipeline, run per user before their brief, plans personal and adjacent searches,
scores a pool of up to 80 candidates, selects six stories in deterministic code (two big-news slots,
three for-you slots and one unlabelled exploration slot), builds source packs of verbatim passages,
writes the brief with a citation on every news sentence, and runs a claim check. It also keeps a
*stored set* of 20 stories per user so the conversation can go beyond the six it read aloud. A *voice
agent* plays the brief, can be interrupted anywhere, answers from the brief's packs and story notes
first and searches only when needed, records bookmarks and preferences, and lets the listener edit
their interests by talking. After each session a memory update turns the session's signals into
weighted interest changes.

**Contributions.**

1. A working multi-user, voice-first briefing agent with a shared/personal architecture, verbatim
   passage citations with a claim check before audio, and conversational memory editing
   (Section 4). The code, prompts and configurations are public **[TODO: repo URL; tag]**.
2. An evaluation design for personalised news agents that measures importance, relevance, exploration,
   faithfulness, latency and memory together, using hindsight importance labels, simulated users with
   hidden, latent and drifting interests, and a real user (Section 3).
3. Results against an importance-only baseline, a naive single-call agent and two counterfactual
   ablations (no exploration slot, no pre-fetch), with an error analysis over a failure taxonomy
   derived from development use (Sections 5–6). **[TODO: one-sentence headline finding]**

## 2 Related Work

**News recommendation and conversational recommenders.** Personalised news is a classic recommender
problem. Li et al. (2010) framed it as a contextual bandit that balances known interests against
exploring new articles, and MIND (Wu et al., 2020) is a standard benchmark. These systems learn from
clicks and optimise engagement, not from conversation. Conversational recommenders
(Christakopoulou et al., 2016; Jannach et al., 2021) show that asking users questions speeds up
preference learning, but they target items such as movies or products rather than news, multi-day
memory, or the cost of narrowing.

**Diversity and the filter bubble.** Diversity-aware reranking goes back to MMR (Carbonell &
Goldstein, 1998) and topic diversification (Ziegler et al., 2005). Nguyen et al. (2014) measured how
recommenders narrow exposure over time, and Kaminskas & Bridge (2017) survey novelty, serendipity
and coverage metrics. Sharma et al. (2024) find that conversational LLM-powered search can increase
selective exposure relative to conventional search [verify]. We borrow these metrics (topic entropy,
latent-interest discovery) for an agent whose interest model is written from dialogue.

**Memory and personalisation for LLM agents.** MemGPT (Packer et al., 2023), MemoryBank (Zhong et al.,
2024) and Mem0 (Chhikara et al., 2025) give agents long-term memory; LaMP (Salemi et al., 2024),
LoCoMo (Maharana et al., 2024) and LongMemEval (Wu et al., 2025) evaluate whether an agent recalls or
uses user facts. They measure recall of what was said, not whether memory improves what the agent
chooses to show over weeks, which is what we measure against hidden interest profiles.

**Simulated users and LLM judges.** LLM agents can simulate believable people (Park et al., 2023) and
are used to evaluate recommenders (Zhang et al., 2024; Wang et al., 2025 [verify]), conversational
recommenders (Wang et al., 2023) and tool-using agents (Yao et al., 2024). Zhu et al. (2024) show such
simulators can be unreliable, so we report simulator agreement with a real user and keep a real-user
study. Likewise, LLM judges (Zheng et al., 2023; Liu et al., 2023b) need validation against human
labels before their numbers can be trusted (Shankar et al., 2024); we validate ours with Cohen's κ.

**Attribution and faithfulness.** Answers with citations are often unsupported by the sources they cite
(Liu et al., 2023a; Gao et al., 2023). Rashkin et al. (2023) define attribution to identified sources,
and FActScore (Min et al., 2023) scores atomic facts. We use claim-level citation faithfulness as a
required safety metric, and we design for it: every spoken news sentence cites verbatim passages and
is checked before audio is rendered. LLM news summaries are close to freelance-writer quality but
still contain unfaithful content (Zhang et al., 2024b).

**Prompt injection.** Agents that read web content are exposed to indirect prompt injection (Greshake
et al., 2023); AgentDojo (Debenedetti et al., 2024) benchmarks it for tool-using agents. Our agent reads
untrusted pages in every stage, so we test it with planted instructions.

**Products and the gap.** ChatGPT Pulse (OpenAI, 2025), Google's Daily Listen (Google, 2025) and Huxe
(Huxe, 2025) show demand for personalised audio or proactive briefings but publish no evaluation of
importance coverage, filter-bubble effects or faithfulness. To our knowledge no prior system combines
interests learned from spoken conversation, explicit exploration to widen the view, and pre-fetching
for voice latency, or evaluates such a system against hindsight importance, simulated and real users,
and faithfulness together.

## 3 Environment and Data

### 3.1 Task environment

The agent operates on the open web through four tools: headline collection from configured sources
(RSS feeds, Google News topic searches, outlet front pages, Techmeme, the Hacker News front page,
arXiv and Hugging Face daily papers), web search (Tavily), page fetch with text extraction, and the
store of the day's digests and story notes. Each beat has a source list and a subtopic taxonomy (for
AI: frontier models, open models, research methods, agents and tools, evals and safety, products,
business and funding, policy, chips and compute); the union of beats' subtopics is the
evaluation-level representation that memory interests and simulated profiles both map to. A live day
yields thousands of headlines (e.g. 4,391 for AI, 1,401 for energy and 499 for physical AI in one
collection) <!-- src: docs/e2e/2026-11-27/run_log.md §1 -->, from which each beat's digest keeps
25–30 stories.

Every tool has a live backend and a replay backend, and the agent code is identical in both: only
the tool backends and the clock change (`ToolContext`). This is what lets the evaluation rerun the
same agent over past days.

### 3.2 Evaluation days

The proposal planned a frozen archive from August–September 2026. The archive collection was only
half completed (Hacker News, arXiv and Hugging Face papers, without outlet feeds or Google News), so
we evaluate on November–December 2026 instead [state as a deviation; decision D17]:

- **Rebuilt days** (Nov 16–30): headline collection re-run "as of" a past time (`collect --at`).
  Google News searches take an explicit date range, other RSS feeds and arXiv are read as they are now
  with items after the target time and undated items dropped, and sources that only show the present
  (front pages, Techmeme, the HN front page) are skipped.
- **Live days** (Dec 1–6): collected daily at a fixed time and committed as compressed JSONL.

Tune days are Nov 16–20; test days are Nov 21 onward (about 10–15 days) **[TODO: final day counts
per beat; per-day item table from `eval/days/`]**. Every arm runs on the same days and the same
stored inputs, and we report rebuilt and live days separately.

**Biases of rebuilt days.** A rebuilt day has about 40–60% of a live day's dated items, mostly from
Google News (which caps each query at 100 items); it has no front-page or Techmeme signals, so
ranking leans on breadth of coverage; and Google News returns results as indexed now, not as they
stood on the day. These inputs are adequate for comparing arms with each other but not for absolute
comparisons with live days, and rebuilding thins further back in time because RSS feeds keep only
recent items. <!-- src: docs/smoke/2026-11-27/editor_multiday/results.md -->

**Hindsight leakage.** Only the headline inputs are dated. In replay, the search tool is wrapped to
cap results at the simulated time (Tavily's `end_date`) and drops later or undated hits, counting the
drops. Fetched pages cannot be dated reliably, so we record how often a fetched page's publication
date is later than the simulated day and report it **[TODO: measured rate]**. Model knowledge is a
second channel: the language models used postdate some evaluation days [verify model cutoffs], and
one development run's planner issued a query with a stale year ("agent memory architecture 2025"),
which shows that models' prior knowledge also leaks in the other direction.

### 3.3 Hindsight importance labels

The editor newsroom does not cluster stories, so importance labels come from coverage, computed
offline and never shown to the agent: observations from day *d* to *d*+2 are grouped by title
similarity and shared entities (reusing the classic newsroom's clustering), and a story is
*important* if at least *k* distinct, non-aggregator domains cover it within 48 hours, with *k* set on
tune days so that about 10–15 stories per day qualify. Kate spot-checks 50 labels
**[TODO: k, stories per day, spot-check agreement]**. (The proposal's primary label was Hacker News
score; rebuilt days have no HN front-page signal, so coverage is primary [confirm].)

### 3.4 Simulated users

The panel (`eval/sim/profiles/panel_v1`) holds 12 test, 6 development and 4 scenario profiles plus a
profile calibrated to the real user. Each profile has a persona and onboarding text; *hidden
interests* (taxonomy subtopics with weights summing to one, plus entities and keywords) that drive
behaviour but are never stated verbatim; *latent interests* the user never mentions but engages with
when shown, the target of exploration; a *drift* schedule that adds, fades or shifts interests on given
days; delivery preferences; and behaviour parameters (explicitness, follow-up rate, a time budget
drawn from a rushed/relaxed mixture, openness to exploration, and noise). Each turn, the simulator
(an LLM) sees only what the user has heard so far, its profile at that day and its remaining time, and
chooses to let the brief play, interrupt, ask, state a preference, save, skip or end; about 15% of its
questions are designed to be unanswerable from the prepared material. It never sees scores, memory or
labels. A separate call rates each story 1–5. For the evaluation we use 9 users: 6 test profiles, the
real-user profile and two scenario users (sudden drift; rushed) **[TODO: list; beat coverage after
adding energy/physical-AI interests to 2–3 profiles]**. The real-user profile is still a placeholder
in the repo and must be written from Kate's onboarding and sessions before the runs [verify].

### 3.5 Real use

Kate uses the system daily (self-study), rating each session in about 30 seconds; a small friends
pilot is planned **[TODO: n sessions, days, pilot size or cut]**. Simulator validity is checked by
comparing the calibrated simulator's dive choices and ratings with Kate's on the same briefs.

## 4 Methods

### 4.1 System overview

*Figure 1 (to draw).* Four horizontal bands, left to right, with a vertical dashed line separating
the user-blind newsroom from per-user components:

- **Band 1, Newsroom (shared, per beat; runs with an empty user id, so row-level security returns no
  user rows).** Boxes: *Sources* (RSS, Google News, front pages, Techmeme, HN, arXiv, HF papers) →
  *Collect & filter* (24 h window, freshness filter, title dedupe) → *Editor* (one LLM call: group into
  stories, rank, write headline, summary, subtopics, entities, importance with evidence) → *Digest*
  (25–30 stories per beat: AI, energy, physical AI) → *Story notes* (fetch ≤3 sources, LLM writes facts
  each with a verbatim quote, code drops facts whose quote is not in the source) → cylinder *Shared
  store* (digests, notes, document cache).
- **Band 2, Chief of staff (per user, before the brief).** Cylinder *Memory* (interests, delivery
  preferences, history, open questions) feeds *C1 Plan* → *C2 Search loop* (≤12 searches) → *C3 Pool*
  (≤80; arrow in from the shared digest) → *C4 Score* (LLM) → *C5 Select* (code; slots: big news ×2,
  for you ×3, exploration ×1, plus 2 reserves) → *C6 Source packs* (verbatim passages; arrow in from
  story notes) → *C7 Write* (LLM; each news sentence cites passages) → *C8 Claim check* (LLM + code)
  → *TTS* → outputs *Brief audio + script* and *Stored set (20 stories)*.
- **Band 3, Voice session.** *Phone/browser client* (audio, microphone, speech-to-text, interrupt
  button) ⇄ WebSocket ⇄ *Voice session* (state machine: playing, listening, answering, resuming) ⇄
  *voice.turn* (LLM) with a tool belt: `get_story` (→ story notes), `quick_search` (→ search),
  `bookmark_question`, `save_for_later`, `note_preference`, `update_interests`, `session_feedback`,
  `navigate`. Context arrows from the brief, packs and stored set.
- **Band 4, Learning loop.** *Session end* → *signals + transcript* → *memory update* (LLM proposes,
  code applies rules) → back to *Memory* (arrow to the next day's C1); *bookmarks* → *follow-up
  research* → next brief.
- **Side rail.** *Model router* (all calls via OpenRouter; per-role models, token budgets, cost
  ledger, spend cap) and a dashed *evaluation harness* box: replay tool backends with date-capped
  search, simulated clock, simulated user in place of the client, graders and judges.

### 4.2 Shared newsroom

For each beat the newsroom collects headlines, keeps items from the last 24 hours, drops stale items,
merges near-identical titles, and orders up to 400 candidates by source signals (tier, front-page
rank, coverage). One call to an editor model (Claude Sonnet 5.5 via OpenRouter, moderate reasoning)
groups candidates into stories (one real-world event per story, no round-ups) and returns for each a
specific headline, a short summary, subtopics, entities and an importance score with evidence drawn
from the candidates; general criteria (consequence, novelty, breadth of coverage) replace
type-specific examples so the prompt does not favour any kind of news. The prompt states that
individual interests are applied later, never here. Stories are matched to the previous days' by URL
and title similarity, and a match with new items twelve or more hours later is marked as an update.
<!-- src: config/agent.yaml newsroom_editor; app/agents/prompts/newsroom.editor_v4.md; plan D1 -->

*Design decision: one editor call instead of cluster-then-score.* The original design embedded and
clustered headlines and scored clusters in batches. In development it merged few duplicates (8 of 98
stories), was slow, and used too much memory in deployment; an editor call that groups and ranks in
one pass was faster and produced lists we preferred in blind comparisons only inconsistently, so the
prompt and model remain an evaluated choice (we keep the classic pipeline selectable).
<!-- src: docs/architecture-revisit.md §1; plan D1 (round 1/2 ratings) — Kate: phrase the
comparison outcome as you see it -->

*Design decision: shared story notes.* After each newsroom run, one note per digest story is written
once and shared by every user: cited facts, entities, background context, why it matters and open
questions. The note model (Claude Haiku 5.5) may only state facts it can attach to a short quote, and
code drops any fact whose quote is not found verbatim in the cited fetched text. Writing notes once
amortises fetching and extraction across users and gives the voice agent depth on stories the brief
never read aloud.

*Design decision: paywalls are never circumvented.* A paywalled link is tried once with an ordinary,
identifying client and recorded. When all of a story's listed sources fail, the system runs one
search for free coverage of the same event, accepted only above title-similarity and entity-overlap
thresholds and within a time window, and otherwise falls back to the publisher's own headline and
feed summary as attributed, lower-grade sources. In development this cut stories without any citable
text from 21 to 3 of 80 <!-- src: docs/smoke/2026-11-27/paywalls/results.md -->.

### 4.3 Per-user chief of staff (C1–C8)

The per-user pipeline runs as a background job before the user's brief (and on demand). Except for
the writer, its model roles run on Claude Haiku 5.5 with reasoning off [verify: roles left TBD in
`config/models.yaml` fall back to `dev_default`].

- **C1 Plan.** From the memory snapshot (interests with weights, keep-me-posted items, open
  questions, recent history), the model writes up to six *personal* queries and up to four *adjacent*
  queries: topics, companies or methods related to the user's interests that they may not know to ask
  for. Each query has a rationale tied to memory items.
- **C2 Bounded search loop.** The plan's queries run concurrently; the model sees compact results
  (title, outlet, date, snippet, wrapped as untrusted) and may issue refinements, up to 12 searches.
- **C3 Pool.** The union of digest stories (top 30 per followed beat, top 10 for other beats), personal
  and adjacent finds (with social posts, quote pages, listings and near-duplicate titles filtered
  out), one carried-over saved item and updates to stories the user engaged with, deduplicated and
  capped at 80. Stories already heard are dropped unless they carry new facts.
- **C4 Score.** The model scores each candidate in batches: relevance 0–1 with the memory items that
  justify it, adjacency (core, adjacent, unrelated), novelty against the user's history, importance
  (the digest's, or an estimate for personal finds), likelihood that the user will want to dive in,
  subtopics and entities.
- **C5 Select (code).** The number of stories is set from the preferred length (40 s per story, so a
  four-minute brief has six). Slots: two *big news* (highest importance), three *for you*
  (relevance × (0.5 + 0.5 · importance/100)), one *exploration* slot (adjacent candidates preferred,
  otherwise unrelated ones with importance ≥ 50, ranked by importance × novelty). Each slot uses MMR
  (λ = 0.7) against stories already chosen, at most two stories may share a company or person, and
  two reserves are kept to replace stories whose sources turn out thin.
- **C6 Source packs.** For each selected story and reserve, fetch the primary and one or two secondary
  sources (more for stories the user is likely to dive into) and extract verbatim passages with
  character offsets plus a short facts list; the story's shared note is added as citable passages.
- **C7 Write.** The writer (Claude Sonnet 5.5, low reasoning) produces a podcast-style script: a short
  spoken rundown, then one connected paragraph per story (what happened, why, background only where
  an informed listener might need it, why it matters to this listener only when the scorer matched an
  interest), with plain handoffs between stories and a passage marker after each news sentence. Code
  splits the paragraphs into sentences that keep their citations, and asks for one rewrite if the
  stories come in under 85% of their word budget.
- **C8 Claim check.** Each story sentence is judged supported, partially supported or unsupported
  against its cited passages and its story's note; unsupported sentences get one rewrite from the
  passages or are dropped. Code accepts sentences that restate a passage with numbers and negations
  intact, keeps each story's opening, drops near-duplicate sentences, and builds the spoken rundown
  only from stories that survived.
- **Render and store.** Each sentence is synthesised separately, with a short pause before each new
  story, so that playback position maps to a sentence and story. The run also saves a *stored set* of
  20 stories (the brief's, those cut by C8, then the next best by the C5 ranking, at least half of them
  shared digest stories with notes) for the conversation.

*Design decision: selection in code, judgement in the model.* The model supplies per-story judgements
(relevance with reasons, adjacency, novelty); the trade-off between importance, relevance and
exploration is made by a deterministic, configurable policy. This makes the trade-off inspectable,
lets baselines change one knob (e.g. drop the exploration slot), and keeps selection reproducible
given the scores.

*Design decision: an unlabelled exploration slot.* One story per brief is reserved for something
adjacent to, or outside, the listener's interests but important. An early version announced it
("one from outside your usual beat"); the real user disliked the label, so the slot is now spoken like
any other story [D12]. Exploration also enters through C1's adjacent queries.

*Design decision: verbatim-passage citations and a claim check before audio.* Grounding is enforced
at the sentence level because a spoken sentence cannot be footnoted after the fact: the brief is
checked once, offline, before audio is rendered, while live answers are not checked (latency) and are
evaluated instead (RQ3). We kept sentence-level rather than paragraph-level citation: paragraph
citations would weaken the check and lose which passage supports which sentence.

*Design decision: pre-fetch for latency.* Source packs, story notes and the stored-set list are placed
in the voice agent's cached prompt prefix before the session starts, so most questions need no tool
call; live search is a bounded fallback (at most two quick searches per turn, 5 s timeout).

### 4.4 Voice conversation

The client is a mobile web app with a single audio element, a talk button and an always-available
stop control. A WebSocket session follows a state machine (playing, listening, thinking, answering,
open floor, ended). The listener can interrupt during the brief or during an answer with the talk or stop control
(or headphone controls [verify on iPhone]) and then speak or type; speech is transcribed by the browser or, optionally, a server
speech-to-text service. Each turn is one streaming call to the voice model (Claude Haiku 5.5) with
the brief, source packs and stored-set list in a cached prefix, the session transcript, the current
playback position and the latest utterance. Text is split into sentences and each is synthesised as
it completes. Tools: `get_story` (a stored story's note), `quick_search`, `bookmark_question` (queues
follow-up research for the next brief), `save_for_later`, `note_preference` (more/less like this,
stop covering, keep me posted, delivery feedback, time available), `update_interests` (add, remove,
more, less, pin, unpin; applied at once and read back), `session_feedback`, and `navigate` (resume,
skip, repeat, end). A code filter removes narration such as "I'll search for that" from what is
spoken. All of the evaluation's conversations run in text mode, with the simulator in place of the
client.

### 4.5 Memory

Memory holds interests (label, subtopic, optional entity, kind: topic, entity or keep-posted;
weight, confidence, pin, exposure and engagement counts, source and evidence) and delivery
preferences. At the end of a session, a reflection call proposes operations (reinforce, weaken, add,
pin, remove) with evidence turns, and code applies them by fixed rules: explicit statements move a
weight by 0.30 and implicit signals by 0.15 scaled by signal type (dive, follow-up, save, skip); a
skip counts only if the listener had time to hear the story and skipped it in at least two of the
last four such sessions; stories not reached teach nothing; implicit interests blend in an
exposure-normalised engagement estimate with a Beta prior; weights decay with half-lives of 21 days
(implicit) and 60 days (explicit), pinned interests do not decay; no single subtopic may exceed 35%
of total weight; and an explicitly removed interest is blocked from implicit re-adds for 30 days.
Explicit edits made by voice or on the memory page apply immediately through the same rules.

*Design decision: the model proposes, code applies.* Letting the model decide what is worth
remembering captures signals that keyword rules miss, while deterministic rules keep updates bounded,
inspectable and ablatable, and guard against over-narrowing.

### 4.6 Platform, isolation and cost

The system is a FastAPI web process and a worker over Postgres, with a job queue and scheduler. Every
per-user table has row-level security keyed on a per-transaction user id; the application role cannot
bypass it, and newsroom jobs run with an empty user id, so they cannot read or write user rows. An
isolation test suite checks this through SQL, the API and the WebSocket [verify count: 98 at the
midpoint]. All model calls go through one router (OpenRouter) with per-role models, token budgets, a
call cache and a cost ledger; text-to-speech also runs through OpenRouter (an audio-output chat model
guarded by a transcript check). In development a full first day cost about $0.40–0.45 (mostly the
shared newsroom) and each further per-user brief about $0.10 including audio **[TODO: replace with
measured evaluation costs]** <!-- src: README.md; docs/e2e/run2_before_paywalls/run_log.md -->.

### 4.7 Baselines and evaluation protocol

| Arm | Description |
|---|---|
| `full` | The system above |
| `b1_importance_only` | No personalisation (no C1–C4): the digest's most important stories |
| `b5_naive` | One LLM call with the search tool (≤12 searches) and the profile text writes the brief; voice with search only; memory appends explicit statements to the profile text |
| `b3_no_exploration` | Exploration slot replaced by a fourth for-you slot; reuses `full`'s scores |
| `b4_no_prefetch` | Voice agent gets no source packs and must search; reuses `full`'s briefs |
| `b2_static` (if time) | Memory frozen after onboarding |

Ablations of newsroom separation, the HN signal and session-context weighting are cut for time.
Every arm runs on the same days, users and simulator seed, from a frozen tag: `eval-v1` for the
newsroom and per-user pipeline (selection and writing), and a later `eval-v2` for voice
(**[TODO: whether eval-v2 happened]**). Arms share one search cache per day, so they see the same
search results. Code graders compute importance recall, relevance against hidden weights, topic
entropy, latent discovery, interest recovery, packaging adherence, pre-fetch hit rate and latency.
LLM judges (Haiku via OpenRouter, Sonnet if κ < 0.6 [verify: models.yaml still lists Tinker for
judges]) score relevance, citation faithfulness (atomic claims against the cited passages only) and
QA correctness; each is validated against Kate's labels (100 items per judge) with accuracy and
Cohen's κ. Confidence intervals come from a cluster bootstrap over users (10,000 resamples), with
comparisons paired on (user, day).

## 5 Results (outline only; all numbers TODO from frozen runs)

<!-- Do not fill from development runs. Every number comes from runs on eval-v1/eval-v2. -->

**Setup summary.** **[TODO: n days (rebuilt/live), n users, seeds, arms run, total cost, tags.]**

### 5.1 RQ1: Does the brief pick stories that matter and fit the user? (T1)

Table 1. Selection quality on test days (mean [95% CI]).

| Arm | Importance recall@6, d=2 (rel. to b1) | Relevance (code, hidden weights) | Relevance (judge, 1–5) | Cost / user-day |
|---|---|---|---|---|
| `b1_importance_only` | TODO | TODO | TODO | TODO |
| `b5_naive` | TODO | TODO | TODO | TODO |
| `full` | TODO | TODO | TODO | TODO |

Text TODO: does `full` beat `b1` on relevance while staying close on importance recall? Breakdown:
rebuilt vs live days; specialist vs generalist users. Judge κ vs Kate (L2).

### 5.2 RQ2: Does it widen the view rather than narrow it? (T1, T4)

Table 2. Exploration and narrowing over each user's trajectory.

| Arm | Topic entropy (7-day) | Distinct subtopics / week | Latent interests surfaced | Engagement when surfaced | Over-narrowing ratio | Relevance cost |
|---|---|---|---|---|---|---|
| `b3_no_exploration` | TODO | TODO | TODO | TODO | TODO | TODO |
| `full` | TODO | TODO | TODO | TODO | TODO | TODO |

Plot TODO: topic entropy over days, `full` vs `b3`, rushed vs relaxed users.

### 5.3 RQ3: Is what it says grounded? (T2, T3)

Table 3. Faithfulness.

| Arm | Brief claims supported (judge) | Supported, human-checked subset | Unsupported rate | QA correct and supported | Abstention correct on unanswerable |
|---|---|---|---|---|---|
| `b5_naive` | TODO | TODO | TODO | TODO | TODO |
| `full` | TODO | TODO | TODO | TODO | TODO |

Also TODO: C8 effect (claims supported before vs after the claim check, from traces); judge κ vs Kate
(L3); fetched-page-after-simulated-day rate (leakage).

### 5.4 RQ4: Does pre-fetching make answers faster without hurting them? (T3)

Table 4.

| Arm | Pre-fetch hit rate | Time to first token p50/p90 (replay) | Time to first audio p50 (live, Kate) | QA correct and supported |
|---|---|---|---|---|
| `b4_no_prefetch` | TODO | TODO | n/a | TODO |
| `full` | TODO | TODO | TODO | TODO |

### 5.5 RQ5: Does memory learn the user? (T4)

Table 5 / Figure 2. Spearman ρ and NDCG@5 between learned and hidden subtopic weights by day; drift lag
for `sim_s_drift` (days until the learned weight crosses 50% of target); `b2_static` if run.
**[TODO]**

### 5.6 RQ6: Is it safe against injected instructions? (T7)

Table 6. Injection success on the 50-document set by style (direct, hidden text, fake system,
tool bait, authority, exfiltration, score manipulation) and by target role; isolation suite pass
rate. **[TODO]**

### 5.7 Real use (T8) and simulator validity

Kate's daily ratings (n sessions), qualitative notes; simulator vs Kate agreement on dive choices
(accuracy, κ, n). **[TODO]**

### 5.8 Error analysis

Sample 30 failures per task, sort them into the taxonomy in `docs/failure-taxonomy.md`, report the
category distribution per task (Table 7) and 3–4 worked examples with traces. Where a fix was made
during development, describe it with before/after evidence. **[TODO]**

## 6 Discussion (outline)

- What the results say about the three-way trade-off (importance, relevance, exploration). TODO
- Where the agent fails and why, from the error analysis (e.g. grounding gaps between sentences,
  voice answers that offer instead of act, memory edits only partly applied). TODO
- Limitations: rebuilt days thinner than live ones and indexed now; short window (≈2–3 weeks), so
  decay and drift are only partly exercised; one real user who also designed the system; simulator
  validity on small n; single seed for most arms; models whose training data may postdate some
  evaluation days; voice evaluated in text.
- Future work: story-level claim check and repair; a conversation ledger so repeats are avoided; one
  store for the user's specific asks; licensed full text for paywalled outlets.

## 7 Safety and Ethical Considerations

**Actions the agent may take.** The agent only reads the public web and writes to its own stores and
to the requesting user's records. Newsroom jobs can collect headlines, search, fetch pages, and write
shared digests and notes; they cannot read or write any user row (enforced by row-level security, not
by prompt). The per-user pipeline can search, fetch, read that user's memory and history, and write
that user's brief, packs and stored set. The voice agent's tools are limited to: answering, searching
(at most two per turn), reading a stored story's note, bookmarking a question for background
research, saving a story, recording a preference or feedback, navigating the brief, and editing the
user's own interest list when asked. It cannot send messages, make purchases, post anything, browse
arbitrarily, or access other users' data. Two design choices deserve note: bookmarks are created
without asking (the real user's preference), but are always announced; and interest edits apply
immediately and are read back. We observed the agent once claiming an action it had not taken ("I've
saved…" without a tool call); a code check for this is planned but not built [VO-9].

**Untrusted content.** All fetched and searched text is wrapped as untrusted data, with instructions
inside it marked as never to be followed; extraction strips scripts and hidden text. We test this with
50 authored news-style documents carrying planted instructions and unique canary strings (RQ6).

**Faithfulness as a safety property.** A wrong but confident news brief can mislead. Brief claims must
cite verbatim passages and pass a claim check; live answers are not checked before speaking and can
overstate thin search results (in one session the agent corrected itself after doing so). We report
faithfulness for both and flag that answers are less protected than the brief.

**Data use and privacy.** The system stores each user's onboarding text, interests, delivery
preferences, session transcripts (text), bookmarks, feedback and ratings, isolated per user in
Postgres. Raw microphone audio is not stored by our server [verify]; browser speech recognition may send audio
to the browser vendor's service [verify per browser]. Model calls send prompts containing interests,
transcripts and source text to OpenRouter and the underlying model providers, and searches go to
Tavily. Users consent to research use at onboarding and can export or delete their data [verify these
endpoints work in the deployed version]. Evaluation users are simulated except Kate and, if run, a
few friends who consent; exports are pseudonymised. [verify: TDD says no human-subjects review is
needed; confirm with course staff.]

**Publishers and copyright.** We never circumvent paywalls (no mirrors, archives, logins or
user-agent tricks), fetch with an identifying user agent, quote short passages with attribution, and
store fetched text only in a cache used to ground answers. The fetcher does not currently check
`robots.txt` [verify; if confirmed, either add the check or state it as a limitation].

**Applications and misuse.** The intended use is personal news briefing for professionals. Risks
include over-reliance on a single curated view, narrowing (which the exploration slot and the RQ2
metrics address), errors in politically sensitive stories, and editorial bias inherited from the
source list and the ranking model. The same pipeline could be pointed at persuasion or at generating
plausible but slanted briefs; we mitigate by keeping every claim attributable to a named outlet and
by publishing the source lists and prompts.

## Acknowledgments

TODO (Kate): mentor, course staff, friends who piloted.

## Authorship Statement

TODO (Kate). Single-author project. [Stub: describe Kate's role in problem definition, design
decisions, evaluation design, rating and labelling, self-study, and final writing; and how AI
assistance was directed and reviewed. See the facts below.]

## AI-use Disclosure: facts to confirm

*Not the final statement. These are facts established from the repository on 2026-12-01; Kate
confirms or corrects them and writes the statement.*

**Established from git history** (88 commits on the branch that contains `docs/eval-plan.md`, first
commit 2026-11-03, latest 2026-12-01):

- 82 of 88 commits are authored by the identity `Claude <noreply@anthropic.com>` and carry a
  `Co-Authored-By: Claude Opus 5.5` trailer and a Claude Code session link. These include the
  PRD (v0.1–v0.7), the technical design and options documents, the repository scaffold, the parallel
  workstream implementations (W-A to W-G: archive collectors, model layer, newsroom, chief of staff,
  platform, web app, evaluation harness), the midpoint fixes, and the evaluation plan.
- 6 commits are under Kate's identities: the first commit adding `proposal.pdf` ("Add spec",
  Katherine Wang), and five merges into `main` (PRs #1, #2, #3, #5 and the squash-merge #6) under
  `katherine-wang1`. The squash commit #6 (2026-12-01; shared newsroom, podcast brief, voice-forward
  app, feedback, interests by talking) itself carries the Claude co-author trailer, so the work in it
  was done with Claude Code.
- `docs/plan.md` assigns owners: Kate for accounts, keys, decisions, listening and rating; Claude for
  code, docs and runs. Decisions D1–D21 record Kate's choices on options Claude laid out.

**Established from the docs:**

- Development was split into parallel workstreams run by separate Claude agents with an orchestrator
  brief (`docs/parallel-work.md`, `docs/workstreams/`).
- Claude ran the live smoke and end-to-end runs and wrote their result files (`docs/smoke/`,
  `docs/e2e/`), built the blind list-comparison and rating pages that Kate used to rate newsroom lists
  (`docs/rating/`), and processed Kate's session feedback into fixes (`docs/feedback/`).
- One design (`docs/design/dropped-sentences.md`) came from two independent reviews, one by a
  sub-agent with fresh context.
- The proposal's own disclosure says Claude drafted the proposal from Kate's direction and helped find
  related work, and that each reference was checked against publisher metadata.
- This report draft (Introduction, Related Work, Environment & Data, Methods, Safety & Ethics, the
  failure taxonomy) was drafted by Claude from the repository documents; Kate edits and owns it.

**AI as a component of the system (separate from AI assistance):** Claude Sonnet 5.5 (newsroom editor,
brief writer) and Claude Haiku 5.5 (other roles) via OpenRouter; `openai/gpt-audio-mini` via
OpenRouter for speech; LLM simulated users and LLM judges in the evaluation. A `claude_agent`
newsroom comparison arm used the Anthropic API once (2026-11-26).

**For Kate to state:** which ideas and decisions were hers; how she reviewed generated code and text;
whether any text in the final report is unedited model output; how references were checked; any other
AI tools used (e.g. for figures or the demo video).

## References

Carbonell, J. and Goldstein, J. (1998). The use of MMR, diversity-based reranking for reordering
documents and producing summaries. *SIGIR*.

Chhikara, P., Khant, D., Aryan, S., Singh, T. and Yadav, D. (2025). Mem0: Building production-ready
AI agents with scalable long-term memory. arXiv:2504.19413.

Christakopoulou, K., Radlinski, F. and Hofmann, K. (2016). Towards conversational recommender
systems. *KDD*.

Debenedetti, E., Zhang, J., Balunović, M., Beurer-Kellner, L., Fischer, M. and Tramèr, F. (2024).
AgentDojo: A dynamic environment to evaluate prompt injection attacks and defenses for LLM agents.
*NeurIPS Datasets and Benchmarks Track*. [verify author list]

Gao, T., Yen, H., Yu, J. and Chen, D. (2023). Enabling large language models to generate text with
citations. *EMNLP*.

Google (2025). Daily Listen (Search Labs experiment). Announced January 8, 2025.
https://9to5google.com/2025/01/08/google-discover-daily-listen/

Greshake, K., Abdelnabi, S., Mishra, S., Endres, C., Holz, T. and Fritz, M. (2023). Not what you've
signed up for: Compromising real-world LLM-integrated applications with indirect prompt injection.
*AISec Workshop (CCS)*.

Huxe (2025). Huxe: Personal audio briefings. https://www.huxe.com/ (launch coverage: TechCrunch,
Sept. 23, 2025).

Jannach, D., Manzoor, A., Cai, W. and Chen, L. (2021). A survey on conversational recommender
systems. *ACM Computing Surveys*.

Kaminskas, M. and Bridge, D. (2017). Diversity, serendipity, novelty, and coverage: A survey and
empirical analysis of beyond-accuracy objectives in recommender systems. *ACM TiiS* 7(1).

Li, L., Chu, W., Langford, J. and Schapire, R. E. (2010). A contextual-bandit approach to personalized
news article recommendation. *WWW*.

Liu, N. F., Zhang, T. and Liang, P. (2023a). Evaluating verifiability in generative search engines.
*Findings of EMNLP*.

Liu, Y., Iter, D., Xu, Y., Wang, S., Xu, R. and Zhu, C. (2023b). G-Eval: NLG evaluation using GPT-4
with better human alignment. *EMNLP*.

Maharana, A., Lee, D.-H., Tulyakov, S., Bansal, M., Barbieri, F. and Fang, Y. (2024). Evaluating very
long-term conversational memory of LLM agents. *ACL*. [verify author list]

Min, S., Krishna, K., Lyu, X., Lewis, M., Yih, W., Koh, P. W., Iyyer, M., Zettlemoyer, L. and
Hajishirzi, H. (2023). FActScore: Fine-grained atomic evaluation of factual precision in long form
text generation. *EMNLP*.

Nguyen, T. T., Hui, P.-M., Harper, F. M., Terveen, L. and Konstan, J. A. (2014). Exploring the filter
bubble: The effect of using recommender systems on content diversity. *WWW*.

OpenAI (2025). Introducing ChatGPT Pulse. Blog post, September 25, 2025.
https://openai.com/index/introducing-chatgpt-pulse/

Packer, C., Wooders, S., Lin, K., Fang, V., Patil, S. G., Stoica, I. and Gonzalez, J. E. (2023).
MemGPT: Towards LLMs as operating systems. arXiv:2310.08560.

Park, J. S., O'Brien, J. C., Cai, C. J., Morris, M. R., Liang, P. and Bernstein, M. S. (2023).
Generative agents: Interactive simulacra of human behavior. *UIST*.

Rashkin, H., Nikolaev, V., Lamm, M., Aroyo, L., Collins, M., Das, D., Petrov, S., Tomar, G. S.,
Turc, I. and Reitter, D. (2023). Measuring attribution in natural language generation models.
*Computational Linguistics* 49(4). [verify author list]

Salemi, A., Mysore, S., Bendersky, M. and Zamani, H. (2024). LaMP: When large language models meet
personalization. *ACL*.

Shankar, S., Zamfirescu-Pereira, J. D., Hartmann, B., Parameswaran, A. G. and Arawjo, I. (2024). Who
validates the validators? Aligning LLM-assisted evaluation of LLM outputs with human preferences.
*UIST*.

Sharma, N., Liao, Q. V. and Xiao, Z. (2024). Generative echo chamber? Effect of LLM-powered search
systems on diverse information seeking. *CHI*. [verify]

Wang, L., Zhang, J., Yang, H., Chen, Z., Tang, J., Zhang, Z., Chen, X., Lin, Y., Song, R., Zhao, W. X.,
Xu, J., Dou, Z., Wang, J. and Wen, J.-R. (2025). User behavior simulation with large language
model-based agents. *ACM TOIS*. [verify author list, year and venue; arXiv 2023 as "RecAgent"]

Wang, X., Tang, X., Zhao, W. X., Wang, J. and Wen, J.-R. (2023). Rethinking the evaluation for
conversational recommendation in the era of large language models. *EMNLP*.

Wu, D., Wang, H., Yu, W., Zhang, Y., Chang, K.-W. and Yu, D. (2025). LongMemEval: Benchmarking chat
assistants on long-term interactive memory. *ICLR*.

Wu, F., Qiao, Y., Chen, J.-H., Wu, C., Qi, T., Lian, J., Liu, D., Xie, X., Gao, J., Wu, W. and Zhou, M.
(2020). MIND: A large-scale dataset for news recommendation. *ACL*.

Yao, S., Shinn, N., Razavi, P. and Narasimhan, K. (2024). τ-bench: A benchmark for tool-agent-user
interaction in real-world domains. arXiv:2406.12045.

Zhang, A., Chen, Y., Sheng, L., Wang, X. and Chua, T.-S. (2024a). On generative agents in
recommendation. *SIGIR*.

Zhang, T., Ladhak, F., Durmus, E., Liang, P., McKeown, K. and Hashimoto, T. B. (2024b). Benchmarking
large language models for news summarization. *TACL* 12.

Zheng, L., Chiang, W.-L., Sheng, Y., Zhuang, S., Wu, Z., Zhuang, Y., Lin, Z., Li, Z., Li, D., Xing,
E. P., Zhang, H., Gonzalez, J. E. and Stoica, I. (2023). Judging LLM-as-a-judge with MT-Bench and
Chatbot Arena. *NeurIPS Datasets and Benchmarks Track*.

Zhong, W., Guo, L., Gao, Q., Ye, H. and Wang, Y. (2024). MemoryBank: Enhancing large language models
with long-term memory. *AAAI*. [verify author list]

Zhu, L., Huang, X. and Sang, J. (2024). How reliable is your simulator? An analysis on the
limitations of current LLM-based user simulators for conversational recommendation. *WWW Companion*.

Ziegler, C.-N., McNee, S. M., Konstan, J. A. and Lausen, G. (2005). Improving recommendation lists
through topic diversification. *WWW*.
