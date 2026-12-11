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
| **T2 Grounding** | `full` vs `b5_naive`; `full` before vs after its claim check C8 (same runs, paired) | unsupported / partial claims per story; stories repaired or dropped by C8 | story-level judge (`faithfulness_story`), two judges (inter-judge κ reported) | 60 sampled stories per arm × 3 (full final, full pre-C8, b5) |
| **T3 Spoken answers** | current voice agent vs a brief-plus-search baseline, both run now on the same fixed context | answer grounded in its sources; answered vs deflected ("I can search…" without searching); claimed an action with no tool call | judge (`qa`, agreement with a second judge reported) + code | ~35 of Kate's real questions |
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
  with the corrected rule (`eval/tasks/coverage_labels.py` rule v2,
  `eval/labels/coverage_ai_2026-11-16_2026-12-01_v2.jsonl`: important if ≥ 2 **independent publishers**
  within 48 h; syndicator hosts such as Yahoo / MSN don't count, near-identical titles on different
  hosts count once, clustering needs ≥ 2 shared distinctive words); topic diversity. **Human check**
  (`compare_arms --kate-labels`, in the T1 table): recall of Kate's Top and of her Top + Worth stories
  (118 tiered stories, Nov 24–29) among the stories each user's briefs carried within 2 days, matched by
  shared source URL, else the same coverage-label story, else headline match (token-set ratio ≥ 80 and
  ≥ 2 shared distinctive words). Limitation: both label sets come from the rebuilt days' pool (116 of
  118 tiered stories are Google News keyword hits), which is thin on real news; Kate's Top has 8
  stories (none on Nov 28–29), so its recall is a coarse check.
- **Importance labels validated by Kate:** per-day ranking of the T1 days: each day's coverage-important
  stories plus as many sampled 1-outlet stories (16–30 a day, blind, shuffled), each sorted into Top /
  Worth hearing / Skip; `eval/analysis/importance_agreement.py` reports precision / recall and rank
  correlation of outlet count against her tiers per day and pooled, and the k (or top-N rule) that best
  matches her Top tier, which justifies k = 2 or replaces it.
- **Result (2026-12-06, all 6 days ranked; `eval/labels/final/importance_agreement.md`,
  `importance_skip_analysis.md`):** Top 8 / Worth 34 / Skip 76 (Top empty on Nov 28–29). Outlet count vs
  tier: Spearman ρ 0.19 pooled (−0.38 to 0.43 per day). vs Top: k = 2 P 0.09 / R 0.62 / F1 0.16;
  k = 3 P 0.38 / R 0.62 / F1 0.48 (best; top-N rules ≤ 0.33). vs Top+Worth: k = 2 P 0.40 / R 0.52.
  60 % of k = 2 stories were skipped, mostly Motley Fool stock-picking counted twice via its
  syndication on Yahoo Finance / Globe and Mail, and opinion / blog posts. Scoring unchanged for now
  (k = 3 leaves 0–6 stories a day; Top has 8 stories). **Recommendations for Kate:** report importance
  recall at k = 2 with k = 3 as a sensitivity row, plus recall of her Top+Worth on the 118 labelled
  stories as the human check; optionally count syndicated copies as one outlet in
  `coverage_labels.py` (labels only, no agent rerun). Caveat: the rebuilt days' pool is mostly Google
  News keyword hits, so it is thin on real news (Kate: "none of these really feel like top news").
  (Superseded by the fixed rule below.)
- **Label rule fixed (2026-12-06, `eval/labels/final/importance_agreement_v2.md`):** the second "outlet"
  of most skipped 2-outlet stories was a syndicated copy or a false title merge, so the rule now counts
  independent publishers (v2 above; fixed rules from that evidence, not fitted to Kate's tiers; v1 file
  kept). Against Kate's tiers, before → after, pooled: Spearman ρ 0.19 → 0.41; k = 2 vs Top+Worth
  P 0.40 → 0.70, R 0.52 → 0.38, F1 0.45 → 0.49; vs Top P 0.09 → 0.22, R 0.62 → 0.62, F1 0.16 → 0.32;
  k = 3 vs Top F1 0.48 → 0.62. Important stories / day at k = 2: T1 days 4, 2, 8, 9, 4, 0 (27 in all,
  was 60), other rebuilt days 5.8, live Dec 1 25; k = 3: 1.7 / 1.9 / 7. **k = 2 kept**: best F1 vs
  Top+Worth among k ≥ 2 (k = 1 marks every story with any outlet) with ≥ ~5 stories a day on the live
  day; k = 3 (best vs Top, but 0 stories on 3 of 6 T1 days) is the sensitivity row. Precision and rank
  agreement improved clearly; recall of Top+Worth fell (some Worth stories were only a copy, e.g. Axios
  on Yahoo), and Nov 29 has no coverage-important story, so the importance-recall pool is small (27).
- **Out-of-sample check, Dec 1 (2026-12-06, `importance_agreement_v2.md`, section "In-sample vs
  out-of-sample"):** Kate ranked the live day (30 rows: all 25 v2-important clusters as 18 rows + 12
  sampled 1-outlet; Top 4 / Worth 14 / Skip 12). Dec 1 alone, v1 → v2: k = 2 identical (vs Top
  P 0.22 / R 1.00 / F1 0.36; vs Top+Worth P 0.94 / R 0.94 / F1 0.94); k = 3 vs Top P 0.33 → 0.50,
  F1 0.46 → 0.60 (R 0.75), vs Top+Worth R 0.50 → 0.33 (F1 0.67 → 0.50); ρ 0.82 → 0.84. v2 dropped no
  shown Top/Worth story below k = 2; it moved three Worth stories from 3 to 2 publishers (Anthropic
  encryption flaw: NDTV title = LA Times title + suffix; Rep. Moran AI caucus: Yahoo copy of CBS19;
  EU ministers' AI pact: ua.news "… — Politico" rewrite). Skip share: 40 % on Dec 1 vs 64 % on the
  rebuilt days; of v2-important rows 1 of 18 skipped (an Nvidia-VP gossip story) vs 7 of 23 on T1 days.
  Pooled over 7 days, v1 → v2: ρ 0.37 → 0.56; k = 2 vs Top+Worth P 0.53 → 0.80, R 0.65 → 0.55,
  F1 0.59 → 0.65; vs Top F1 0.21 → 0.34; k = 3 vs Top F1 0.47 → 0.62. **Verdict: v2 holds up out of
  sample, no sign of overcorrection at k = 2; no metric change (v2, k = 2; k = 3 sensitivity row).**
  Limit: Dec 1 rows were chosen with v2, so the 21 v1-only clusters that day (mostly wire / press-release
  copies, e.g. four AP copies of the encryption story on local TV sites, which v2 counts as one) were not
  shown, and Dec 1's v1 recall is optimistic. The T1 table's human check stays on Nov 24–29 (run days).
- **Caveat for the report:** if a persona's onboarding text restates its hidden weights, relevance
  partly measures onboarding extraction.

### T2 Grounding
- **Arms:** `full` and `b5_naive`. The claim check's effect is measured inside the `full` runs: the harness
  (`eval/runner/real.py`) wraps the C8 entry point the pipeline calls (`settle_stories`, no `app/`
  change) and keeps every story's pre-C8 draft and source pack in the day record (`cos.c8_pre`). T2 judges
  each sampled story slot before C8 and as spoken (the same story repaired or kept, the reserve that
  replaced a dropped one, or nothing), so the comparison is paired on the same passages. The
  `full_no_claim_check` arm is dropped (it cost a fourth arm, ~$3, and compared different drafts).
- **Sample:** a stratified random sample per arm (persona × day, fixed seed, `--per-arm 60`): `full`
  final, `full` pre-C8 (the same 60 slots) and `b5_naive` final, of ~180 stories per arm. Rates with
  bootstrap CIs over stories (`judge_runs.py`) and cluster-bootstrap CIs over users (`compare_arms.py`,
  `final-full:pre_c8` as its own row); paired C8 effect by C8 status in `judged/c8_effect.json`.
- **Judge:** story-level `faithfulness_story` (the narrative brief's sentences can't be judged alone).
- **Judge models, validated by two independent judges, not human labels:** `openai/gpt-6.2-sol` and
  `google/gemini-4-hydrogen` (OpenRouter, structured output), different families from each other and
  from the agent (writer and repair Sonnet 5.5, claim check Haiku 5.5; Anthropic and Tinker judges are
  refused). `eval/analysis/select_judge.py` grades Kate's 30 export stories and 15 answers with both
  and reports agreement. Rule: collapsed κ ≥ 0.6 → the cheaper judge grades everything and κ is
  reported; otherwise both grade and both are reported.
- **Calibration result (2026-12-04, `eval/labels/final/judge_calibration.md`):** story sentences
  (n = 140) agree 0.76, κ 0.42 (4 labels) / 0.40 (supported vs not): sol flags far more sentences
  partial (28% vs 13%). Answers (n = 13; gemini failed 2) agree 0.85, κ 0.76 / 0.70 → **T3 uses one
  judge, sol.**
- **Cause and rubric fix (`eval/labels/final/judge_disagreement_analysis.md`):** the 34 story
  disagreements were the v1 rubric, not the models: 14 a claim charged to a neighbouring sentence (the
  rubric told judges to list the sentence that names "it"), 12 faithful paraphrase flagged under "must
  match exactly" (stricter than C8's own standard), 8 classes the rubric didn't cover (interpretation,
  news found only in background, attribution to the outlet's voice, listener framing, severity). None
  came from truncation (gemini hit its output cap on 5 of 30 stories at default reasoning effort, all
  repaired by the retry; now run at effort medium, `JUDGE_PARAMS` in `eval/analysis/judge_runs.py`).
  Prompt `faithfulness_story` **v2** states the C8 standard: sids name only the sentence that states the
  fact; meaning-preserving paraphrase is supported; what changes the meaning is listed; interpretation,
  background-only news (partial) and listener framing (no claim) have rules; generic examples only.
- **Rerun with v2** (`judge_calibration_v2.md`, `_v2b.md`; $1.93): agreement 0.76 → 0.89 and flag rates
  halved (sol 34% → 14% of sentences, gemini 15% → 4%), but κ (collapsed) 0.40 → 0.36 on all 30 stories
  (0.43 on a 23-story subset with gemini at effort medium): with ~6% of sentences flagged, κ rests on ~15
  sentences, all "sol flags, gemini doesn't". Of those 15, 11 are sol reading wording strictly, 4 are
  gemini misses (2 recovered at medium effort), ~6 are genuinely ambiguous. Still below 0.6, so **T2 is
  graded by both judges** (`t2_grounding.md`, `t2_grounding_judge2.md`). **Headline: gemini-4-hydrogen
  (v2, effort medium)**: no false flags against Claude's adjudicated reference (κ 0.70 low / 0.85 medium
  vs sol 0.58; `judge_reference_claude.jsonl`, not human gold) and it applies C8's paraphrase standard;
  **sol is reported alongside as the strict reading** (it misses nothing but half its flags are wording
  nits). The true story rate lies between the two (reference 30% of stories with any unsupported
  sentence; gemini 17–26%, sol 63–78%). `config/models.yaml` (frozen) keeps sol in the role and the
  suite passes gemini as second judge; both are graded, only the report's headline changes.
- **Kate (optional, ~15 min):** adjudicate the 15 v2 disagreements in
  `eval/labels/final/judge_disagreements_v2.md` (~1 min each; the 6 ambiguous ones alone ~6 min). Her
  calls confirm or overturn the headline choice.

### T3 Spoken answers
- **Questions:** Kate's real questions from the session exports in `docs/feedback/` (the run folders of
  Dec 1–3; `2026-12-02-ab` and `2026-12-02-narrative-days` are brief experiments, not conversations).
- **Fixed context per question:** that export's brief, source packs, stored set and story notes, and the
  conversation up to the question.
- **Arms, both run now on the frozen tag:**
  - `voice_full`: the voice agent as built (packs, stored set, `get_story`, quick search).
  - `voice_baseline`: same voice model, the brief's text plus plain search only; no packs, stored set
    or `get_story`. `get_story` is blocked at the session on both architectures: hidden from the voice
    model's tool list (single) and refused by the session's tool executor (a tool error; Option B's
    planner has no tool list to hide it from). The agent has no session-level tool switch, so the
    harness does this (`RecordingSession.blocked_tools`); refused calls are recorded per answer.
- **The logged answers are not a comparison.** They came from several agent versions with different
  briefs and live search. They're used only in the error analysis, labelled with the date and commit.
- **Code checks:** offered to search but didn't; claimed an action (saved, bookmarked, updated) with no
  matching tool call.
  An offer opened with the agent's `offer` tool (Option A: the brief waits, "yes" runs the offered
  search in code) is not a deflection; it is counted as `offered_via_tool`.
- **Offer checks read state where the agent has it:** after the turn, the session's
  `dialogue.open_offer` (Option A / B) decides `offered_via_state` and whether the offer was a search;
  the offer's question, said by code, is left out of the word checks. A spoken offer with no state
  behind it is still found by words. Main's agent has no offer state: the word checks are the fallback.
  `offer_check` (`state` / `words`) records which was used.
- **Recorded per answer:** the voice architecture (`--voice-architecture single|planner_speaker`, or
  `$VOICE_EVAL_ARCHITECTURE`, else the agent's `$VOICE_ARCHITECTURE`; only on an agent with
  `voice.architecture`; the harness sets `$VOICE_ARCHITECTURE` and the config value for the run), the
  model that served each voice role (`voice.turn`; `voice.plan`, `voice.speak` on B; configured models
  in the run meta), and, in text mode, the time from the question to the first spoken sentence and to the
  first non-filler sentence (median and p90 per arm).
- **Filler rule:** a sentence of at most 6 words whose comma/dash-separated parts are all acknowledgement
  or stall phrases ("Sure.", "Okay, one moment.", "Let me check.", "Good question."; list in
  `harness.FILLER_PHRASES`), or the session's configured filler. "Sure, it raised $5 billion." is not filler.
- **A vs B:** run each architecture on the same questions with one search cache, grade both with the
  same judge, then `t3 compare --a RUN_A --b RUN_B` gives judge labels, code checks and latency per run
  and an exact McNemar test on correct_supported over the answers both judges labelled.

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

T4-18..28 add one scenario per dialogue-state cluster for Option A (explicit dialogue state,
`docs/design/agent-root-causes.md` on that branch): an offer phrased as a statement or followed by more
sentences holds; "yes" runs exactly the offered search / bookmark in code; a rhetorical question inside a
closed answer resumes; "stop" while thinking has no side effects; "say that again" / "from the top" are
routed without a model call; "more of X" uses one interests tool (three phrasings, each a standing
interest change). The harness grades main's agent and Option A's (detected from the agent's tools),
logs `offer` / `offer_reply` events, and records the architecture, the configured and served model of
each voice role, and per-utterance time to the first spoken sentence and to the first non-filler
sentence (filler rule as in T3; median and p90 in the tables) in each run.

### Error analysis
- Sources: failures from T1–T4 on the frozen tag, plus Kate's real sessions (labelled by version).
- Claude sorts failures into `docs/failure-taxonomy.md` with counts per category; Kate reviews and picks
  2–3 worked examples. For a failure seen in a real session, say whether the frozen agent still fails
  the matching T4 script.

## Out of scope (state in the report)

Option B (planner/speaker voice, branch `claude/voice-planner-speaker-1796426798`; its design doc keeps
the single-model voice), memory learning against hidden weights (circular with a simulator that states preferences; T4 covers
voice edits instead), prompt injection, follow-up research, ablations `a1`–`a3`, `b2`, `b3`, `b4`,
voice latency arms (real latency is quoted from Kate's live logs, descriptively), multiple seeds,
model bake-off, the Aug–Oct Wayback replay, energy and physical-AI beats.

## Human labels (Kate, ~40 min)

| Batch | Items | Used for | Time |
|---|---|---|---|
| L-importance | per-day ranking of the T1 days (Nov 24–29; 16–30 stories a day, 118 in all) plus the live day Dec 1 (30 stories, out-of-sample check of rule v2): all coverage-important stories plus as many sampled 1-outlet ones, blind and shuffled; each sorted Top (~5) / Worth hearing / Skip, Top optionally ordered. At least 3 days: start with Nov 27, 26, 28 | validating the T1 importance labels and choosing k (or a top-N rule) | ~10 min a day, ~30 min |
| Judge disagreements (optional) | the 15 sentences the two T2 judges still disagree on with prompt v2 (`judge_disagreements_v2.md`) | confirms which judge is the T2 headline | ~15 min |
| Examples | 2–3 worked examples from the sorted failures | error analysis | ~5 min |

Kate does not hand-label grounding: the T2/T3 judges are validated by agreement between two independent
judges (T2 above). The L-story / L-answer batch and its page stay as the judges' calibration set and an
optional human path (`select_judge.py` compares with `labels_kate.jsonl` if it exists).
Importance page: claude.ai artifact "Importance labels"
(https://claude.ai/artifact/GPWt7n4ShiCkFHqH2HuGUo, private to Kate; `eval/labels/final/README.md`).

## Statistics

- T1: 30 paired user-days per arm; paired cluster bootstrap over personas (`eval/analysis/compare_arms.py`).
  A gap against `b5_naive` should show; a small gap against `b1` may not. Say so.
- T2: per-story rates on 60 sampled stories per arm with bootstrap CIs; pre- vs post-C8 paired on the
  same story slots; `full` vs `b5` paired on the same user-days. 60 stories give a CI of about ±0.12 on
  a share near 0.4 (e.g. stories with any unsupported claim); state the sample sizes in the report.
- T3, T4: descriptive at n ≈ 35 and 15.

## Reproducibility

- `scripts/eval_quickstart.sh grade`: grades the committed frozen run, no API key.
- `scripts/eval_quickstart.sh run`: one persona on one committed day, `full` arm, then grading (~$0.15).
- README § Reproducing the evaluation, checked from a clean clone.

## Cost (OpenRouter)

From the 2026-12-04 quick check and judge calibration (per user-day: full $0.12, b1 $0.10, b5 $0.18;
per judged story with prompt v2: sol $0.017, gemini $0.031 at effort medium).

| Item | Estimate |
|---|---|
| Newsroom + notes, AI beat, 6 days (shared by arms) | ~$0.7 |
| T1/T2 briefs: `full`, `b1`, `b5` (30 user-days each) | ~$12 |
| T2 judges: 3 samples × 60 stories × 2 judges (sol $3.1, gemini $5.5) | ~$8.7 |
| T3 replay + `qa` judge, T4 scripts | ~$1.2 |
| **Final suite (`scripts/eval_suite.sh`)** | **~$23** |
| Spent so far: quick checks, judge calibration (2026-12-04: $2.05), rubric v2 rerun ($1.93) | ~$5 |

The T2 judge figure is an upper bound: pre-C8 drafts C8 left unchanged reuse the final story's grade
(about 2 in 3 stories kept in the 2026-12-04 check), and `b5_naive` stories are 1–2 sentences. Measure it
first: `EVAL_STAGE=pilot scripts/eval_suite.sh` runs the arms, judges 10 stories per arm with both judges,
prints the measured spend projected to 40 and 60 per arm, and stops; the full run reuses the pilot's calls.
With one T2 judge (the role's, sol) the suite is ~$17.5; `EVAL_T2_PER_ARM=40` cuts the T2 judges to ~$5.8.

## Freeze

- Kate's last agent change: **Sat Dec 5, evening.** Then merge to `main` and tag `eval-final`.
- Frozen: `app/` (agents, prompts, tools, llm, contracts), `config/` agent and model roles,
  `eval/runner/real.py`, `eval/runner/replay_tools.py`, `eval/sim`. Not frozen: `web/`, docs,
  `eval/graders`, `eval/analysis` (changing a grader means regrading, never rerunning the agent).
- If something must change after the tag: fix, tag `eval-final.1`, rerun every arm it touches.
- Until then, `scripts/eval_check.sh` (~$0.55, ~5 min; also checks the pre-C8 capture) confirms the harness still runs on the current
  agent after a change. Tell Claude about changes to the agent's entry points (newsroom run, per-user
  pipeline, voice session) or to hold/resume behaviour.

## Tracker

| ID | Task | Owner | Status |
|---|---|---|---|
| F-1 | This plan | Claude | done |
| F-2 | Labelling batch (L-story, L-answer) and labelling page | Claude | done (now the judges' calibration set) |
| F-2b | Importance batch (L-importance), page, `importance_agreement.py`; reworked 2026-12-06 as per-day tier ranking | Claude | done (`eval/labels/final/README.md`) |
| F-3 | Bring the eval tooling from `claude/determined-mendel-wh00ev` onto current `main`; resolve conflicts (`specs.py`, `from_run.py`, `models.yaml`) | Claude | done (`eval/runner/real.py`: held briefs, story-level C8 in traces) |
| F-4 | Judges: story-level faithfulness wired into grading; OpenAI judge candidates; judge selection script | Claude | done (`eval/analysis/judge_runs.py`, `select_judge.py`) |
| F-5 | T1/T2 manifests (5 personas × Nov 24–29) | Claude | done (`eval/runner/manifests/final-*.yaml`; the `full_no_claim_check` arm was dropped for the pre-C8 capture, F-13) |
| F-13 | Pre-C8 capture in the harness; T2 on a stratified 60-story sample per arm | Claude | done (`eval/runner/real.py`, `eval/analysis/judge_runs.py`); live one-day check of the capture still to run |
| F-6 | T3 question replay (`voice_full` vs `voice_baseline`) from the exports, plus code checks | Claude | open |
| F-7 | T4 scripted conversation suite | Claude | open |
| F-8 | One command for the whole suite (`scripts/eval_suite.sh`) and the quick check (`scripts/eval_check.sh`); trial run on the current agent | Claude | done (`docs/smoke/2026-12-04/eval_check/results.md`) |
| K-1 | Rank L-importance, at least Nov 27, 26, 28 (~10 min a day); optionally adjudicate the 15 v2 judge disagreements (~15 min) | Kate | done: all 6 days + Dec 1 ranked (`labels_importance_kate.jsonl`); optional judge adjudication not in the repo |
| K-2 | Last agent change, merge, tag `eval-final` | Kate | done 2026-12-08 (Option A; Option B's branch not merged) |
| F-14 | T2 judge savings: reuse the final grade for pre-C8 drafts C8 left unchanged; pilot stage (`EVAL_STAGE=pilot`) measures judge cost on 10 stories per arm before choosing the sample size | Claude | done |
| F-9 | Two-judge calibration (sol + gemini-4-hydrogen) | Claude | done: T2 both judges (κ 0.40), T3 sol (κ 0.70) |
| F-9c | T2 judge disagreements: causes, rubric v2, rerun | Claude | done: agreement 0.89, κ 0.36; both judges, gemini headline (`judge_disagreement_analysis.md`) |
| F-9b | Importance agreement and k from Kate's tiers | Claude | done: k = 3 best vs Top (F1 0.48), k = 2 kept pending Kate's call (`importance_agreement.md`, `importance_skip_analysis.md`) |
| F-9d | Importance label rule: independent publishers (v2), agreement rerun, k chosen, human check in the T1 table | Claude | done: ρ 0.19 → 0.41, k = 2 (`importance_agreement_v2.md`; scripts use the v2 labels) |
| F-10 | Full suite on `eval-final`, grading, tables and figures | Claude | after K-2 |
| F-11 | Error analysis first pass | Claude | after F-10 |
| K-3 | Pick 2–3 worked examples (~5 min) | Kate | after F-11 |
| F-12 | Quick-start pointed at the frozen run; README checked from a clean clone | Claude | after F-10 |

Report: Kate writes it (course rule: AI may not write project reports). Claude supplies numbers,
tables, figures and evidence on request; the AI-use disclosure says so.
