# Final evaluation: results briefing for Kate

This is a reading aid to help you plan the paper's evaluation overview and results sections. It is not report text. It has numbers, plain explanations, interpretations and open questions, and every number points to a file (source map in §9). When I computed something that isn't in a table, it's marked **[computed]** with its inputs.

---

## 1. One-page summary

**What was tested.** The frozen agent (tag `eval-final`) on four tasks:
- **T1 story selection:** 5 simulated personas × 6 replayed AI-beat days (Nov 24–29), with 3 arms.
- **T2 grounding of the spoken stories:** 60 sampled stories per sample, two LLM judges, plus the effect of the claim check C8.
- **T3 spoken answers:** 37 of your real questions, replayed against the voice agent and a brief-plus-search baseline.
- **T4 conversation control:** 28 scripted conversations × 3 runs.
- **Error analysis:** a first-pass sort of 166 failures by Claude, which you haven't reviewed yet.

**Most important findings**

1. **Personalisation works against the newsroom-only baseline.** Relevance to the hidden interests is 0.392 for `full` vs 0.209 for `b1`, Δ −0.184 [−0.323, −0.089]. The direction is the same for all 5 personas (p = 0.062, the floor with 5 users). This is the cleanest win in the evaluation.
2. **The win costs some hindsight importance, but not your Top stories.** `b1` recalls more coverage-important stories than `full`: 0.222 vs 0.148, Δ +0.074 [0.030, 0.119]. On your own Top stories the two arms tie at 0.500: each briefs 4 of your 8. The misses are the same four stories in both arms and come from **newsroom ranking**, not personalisation.
3. **The naive baseline b5 is broken, so it can't carry a selection claim.** `naive.py` sends `memory.profile_text` to the model when that field is non-empty, and after the first day the field holds only session notes. As a result:
   - 8 of 30 b5 user-days briefed no AI news at all;
   - 4 more user-days produced empty briefs.

   Three of b5's T1 metrics are "not measurable". Its 0.000 recall of your Top stories is real, but it is partly a consequence of the defect.
4. **Stories are mostly grounded, but not "only what the sources support".** Supported-claim share is 0.94 (gemini) / 0.93 (sol). Stories with ≥ 1 unsupported claim: 0.150 (gemini, headline) / 0.167 (sol). After the first-pass sort removes grader errors, about **8 of 60 sampled stories (13%) [computed]** still carry a real unsupported sentence.
5. **The grounding gap to b5 is large on the judges' numbers but mostly about where facts come from.** b5 has 0.346 of stories with an unsupported claim (gemini; Δ +0.212 [0.021, 0.363]). Per claim, b5 is about 16% unsupported vs about 2% for `full` **[computed]**. But 15 of b5's 21 real failures state a fact found in the cited page's **title or date** and not in its snippet. Discount those (and one world-knowledge row) and the story counts are 4 vs 6 of 60 **[computed]**.
6. **C8, the claim check, works where it acts, but it acts on few stories.**
   - On the 36 stories C8 rewrote, the share with an unsupported claim fell 0.44 → 0.25 (sol) and 0.36 → 0.22 (gemini).
   - Over all 174 spoken stories that is only −0.040 (sol) / −0.029 (gemini), roughly 5–7 stories, plus 2 drops.
   - Most stories that still have problems are ones C8 passed **unchanged**.
7. **Spoken answers: the full voice agent isn't clearly better than the baseline.** Correct-and-supported answers: 20 vs 17 of 37, McNemar p = 0.55. The judge also mislabels about a third of flagged answers. Correcting for that lifts both arms equally (26 vs 23 **[computed]**), and the paired picture is unchanged: 7 questions only full gets right vs 4 only the baseline gets right.
8. **Conversation control is solid against its own spec.** 81 of 84 scenario runs pass, and 27 of 28 scenarios pass all 3 runs. The one failure is consistent: T4-18, an offer spoken as a statement **without** the offer tool, so no offer state opens and the brief resumes over it.
9. **About one in six sorted failures isn't the agent's fault.** 27 of 166 rows are grader or harness errors **[computed]** (T2 13, T3 12, T1 2). The judges are the weakest link in T2 and T3.

**Verdict on the thesis.**
- **Partly supported.** Strongest on relevance vs `b1` and on conversation control (within its own spec).
- **Moderate on grounding.** The agent is mostly grounded and better than b5, but "says only what its sources support" overstates it.
- **Weak on spoken answers.** The difference from the baseline isn't distinguishable at this n.
- **The b5 comparison is unreliable for selection** until the baseline is fixed.

---

## 2. Setup in brief

**The agent.** A shared newsroom stage ranks the day's AI stories into a 30-story digest. A per-user pipeline (steps C1–C8) then does four things:
- picks 6 stories (one big-news story, four from your interests, one outside them);
- builds a source pack of passages for each story;
- writes each story as a cited spoken paragraph;
- runs **C8**, the per-story claim check.

C8 checks every sentence against the story's cited and note passages. If a claim is unsupported, or the story is too short, the writer rewrites it once and C8 re-checks it. A story that still has unsupported claims is dropped and replaced by a reserve. C8 has four outcomes:
- **kept:** unchanged;
- **repaired:** rewritten to fix flagged claims;
- **lengthened:** rewritten only because the story was too short;
- **dropped.**

(`app/agents/cos/story_check.py` docstring.) The voice agent (Haiku 5.5) reads the brief, answers questions from the packs, the stored set of about 20 stories, `get_story` and quick search, and handles interruptions and interest edits.

**Arms and baselines**
- `full`: the agent as built.
- `b1_importance_only` (**b1**): the newsroom digest's top stories, with no personalisation. Every user gets the same brief.
- `b5_naive` (**b5**): one model call with search and the profile text writes the whole brief. It has no newsroom, no packs and no C8. It has a defect (§5).
- T2 also compares **`full` pre-C8** (the same story slots, drafts captured before C8) with `full` final.
- T3 compares **`voice_full`** (packs, stored set, `get_story`, search) with **`voice_baseline`**: the same voice model with only the brief text and plain search, and `get_story` blocked.

**Data**
- **Days:** Nov 24–29, rebuilt (replayed) AI-beat days. Search is date-capped, so hits after the simulated day and undated hits are dropped. For `full`: 823 hits kept, 351 undated dropped, 55 later dropped (`eval/runs/final-full/summary.json`).
- **Personas:** `sim_kate` plus four test profiles:
  - `sim_t01`: NLP postdoc;
  - `sim_t03`: B2B product manager;
  - `sim_t05`: policy analyst;
  - `sim_t10`: alignment researcher.

  Each has hidden interest weights, which are the relevance ground truth.
- **Importance labels:**
  - Coverage-based: a story is important if ≥ 2 independent publishers covered it within 48 h (rule v2, **k = 2**). That gives 27 important stories on the T1 days.
  - Your tiers: 118 stories, of which Top 8, Worth 34, Skip 76.
  - "**d = 2**" in the T1 tables means a story counts as briefed if any of the user's briefs carried it within 2 days.
- **T3:** 37 of your questions from the Dec 1–3 session exports, each replayed with that export's fixed context.
- **T4:** 28 scripted scenarios in text mode, using the real voice model.
- **Cost:**
  - valid run $13.78 (arms + digests $8.16, T2 judges $4.46, T3 + T4 $1.16);
  - C8 targeted judging $2.02;
  - all in, including discarded runs, about $23.47 (prep §2, §5);
  - per user-day (agent calls only): `full` $0.080, b1 $0.083, b5 $0.083 (`t1_selection.md`).

**Judges**
- **T2:** two judges from different model families, both using prompt `faithfulness_story` v2.
  - **gemini** (`google/gemini-4-hydrogen`) is the plan's headline judge. It applies C8's paraphrase standard.
  - **sol** (`openai/gpt-6.2-sol`) is the "strict reading". It misses little but flags wording nits.
  - Calibration agreement was too low (sentence-level κ 0.36–0.43) to use one judge (`docs/eval-plan.md`, T2).
- **T3:** sol only (calibration κ 0.70 on 13 answers).
- **κ (Cohen's kappa)** is agreement corrected for chance: 0 means chance level, 1 means perfect, and ≥ 0.6 is usually read as "substantial".

**Statistics**
- **T1/T2 tables** (`compare_arms.py`):
  - The 95% CIs are a **cluster bootstrap over the 5 users**: whole personas are resampled. The unit is a user-day, or a user for pooled metrics.
  - Δ is paired on the same (user, unit).
  - p is a **user-level sign-flip test**. With 5 users there are 2⁵ = 32 sign patterns, so **the smallest possible two-sided p is 2/32 = 0.0625** (shown as 0.062). Nothing in T1/T2 can reach p < 0.05. p = 0.062 means "all five users point the same way".
  - Lean on the Δ CIs. Keep in mind that a bootstrap with only 5 clusters tends to give CIs that are **too narrow**.
- **T2 story-level JSONs** (`judged/*.json`) bootstrap over the 60 stories instead, so their CIs differ from the tables' (§5).
- **C8 targeted:** bootstrap over story slots.
- **T3:** exact McNemar test on discordant questions.
- **T4:** descriptive only.

---

## 3. Task by task

### T1 Story selection

**Question.** Does the agent pick stories that fit the person better than simpler pipelines, without losing the day's important news?

**Numbers** (`report/tables/t1_selection.md`; 5 users; Δ vs `full`)

| Metric | full | b1 | b5 |
|---|---|---|---|
| Relevance to hidden interests (30 user-days) | 0.392 [0.279, 0.536] | 0.209 [0.136, 0.284]; Δ −0.184 [−0.323, −0.089], p 0.062 | not measurable |
| Importance recall, k=2, d=2 | 0.148 [0.104, 0.193] | 0.222 [0.222, 0.222]; Δ +0.074 [0.030, 0.119], p 0.124 | not measurable |
| Your Top recall, d=2 | 0.500 [0.425, 0.575] | 0.500; Δ 0.000 [−0.075, 0.075] | 0.000; Δ −0.500, p 0.062 |
| Your Top + Worth recall, d=2 | 0.210 [0.176, 0.243] | 0.238; Δ +0.029 [−0.005, 0.062] | 0.010 [0.000, 0.019] |
| Topic entropy / 7-day window (bits) | 2.393 [2.136, 2.650] | 2.168; Δ −0.225 [−0.482, 0.033] | not measurable |
| Latent interests surfaced | 0.100 [0, 0.300] | 0.100 | 0.000 |
| Length within ±20% | 0.400 [0, 0.800] | 0.400 | 0.000 |
| Cost / user-day (USD) | 0.080 | 0.083 | 0.083 |

**What it means**
- **Relevance.** `full`'s picks match the persona's hidden interests about 1.9× as well as `b1`'s **[computed: 0.392 / 0.209]**, and every persona points the same way. This is what personalisation is for, and it shows.
- **Importance recall.** The 27-story pool gives about 4 of 27 for `full` vs 6 of 27 for `b1` **[computed: 0.148 × 27, 0.222 × 27; assumes the 27-story pool in `docs/eval-plan.md`]**. Spending 4 of 6 slots on interests means fewer of the day's widely covered stories get briefed. That is the expected trade-off, and the plan anticipated "a small or no gap against b1". Saying it plainly beats hiding it.
- **Your Top stories.** Both arms brief 4 of your 8. The four misses are identical in both arms:
  - Palo Alto / Applied Compute was never in the digest;
  - SpaceX, ElevenLabs and Mercor sat at digest ranks 6, 14–15 and 19.

  (`report/failures/t1.csv`; `docs/eval-final-analysis-prep.md` §5.) So the recall ceiling is set by the **newsroom**, not by personalisation.
- **Top + Worth.** Recall is low for both arms (about 1 in 5). Six stories a day can't cover 42 labelled stories, and your tiers reflect your own taste, which only `sim_kate` shares.
- **Entropy.** `full` is a bit more diverse; the CI crosses 0.
- **Latent interests and length.** Identical for `full` and `b1`. Both depend on the persona, not the arm: the CI [0, 0.8] shows these are per-user 0/1 outcomes, so with n = 5 they say nothing.

**Confidence**
- Relevance vs b1: moderate to good. The direction holds on all 5 personas and the CI excludes 0, but there are only 5 personas and the CIs are probably optimistic.
- **The CIs of width 0 for b1** mean every user gets the same b1 brief, so resampling users shows no spread. They capture **no day-to-day variance**, so they aren't real precision.
- **Relevance partly measures onboarding extraction** if a persona's onboarding text restates its hidden weights (plan caveat).
- The relevance grader has false negatives. Two `full` picks were export-control stories for the policy persona; they were tagged only "chips-and-compute", so the policy interest wasn't matched (`t1.csv`, `meta.grader_error`, sim_t05 Nov 27/28).

**Error analysis (T1, 85 rows)**
- **`full` (29 rows):**
  - 19 `news.missed`: 14 `ranked_low`, 5 `not_in_digest`, the same Palo Alto story for every user;
  - 7 `sel.irrelevant_pick`: mostly S3 "adjacent" picks. The two S2 picks are Anthropic-IPO stock stories given to the research-methods persona `sim_t01` (Nov 28, 29), flagged `also: news.concentration`;
  - 1 `sel.missed_relevant`: `sim_t10` missed the chip-curbs story at digest rank 2 that the other 4 users got;
  - 2 grader errors.
- **`b1` (20 rows):** all `news.missed`.
- **`b5`:** see §5. Its rows are 13 `sel.bad_query:profile_lost`, 17 `sel.missed_relevant` (30 of 40 misses sampled) and 6 `write.length_shortfall`.

**Implications**
- The next selection gain is in the **newsroom ranking** (digest coverage of big funding and deal stories), not in C1–C5.
- A cap on one saga (Anthropic IPO) per non-interested persona would fix the two S2 irrelevant picks.
- For the paper: claim relevance vs b1, report the importance trade-off openly, and don't claim anything about b5 selection (§5).

### T2 Grounding, including C8

**Question.** Do the spoken stories say only what their cited passages support, and does C8 help?

**Numbers: stories with ≥ 1 unsupported claim** (60 stories per sample; tables use user-cluster CIs)

| Sample | gemini (headline) `t2_grounding_judge2.md` | sol (strict) `t2_grounding.md` |
|---|---|---|
| full final | 0.150 [0.050, 0.284] | 0.167 [0.017, 0.317] |
| full pre-C8 | 0.183 [0.100, 0.300]; Δ +0.033 [0.000, 0.100] | 0.200 [0.067, 0.333]; Δ +0.033 [0.000, 0.067] |
| b5 | 0.346 [0.278, 0.426]; Δ +0.212 [0.021, 0.363], p 0.123 | 0.340 [0.241, 0.447]; Δ +0.186 [0.036, 0.315], p 0.252 |

**Other rates (gemini / sol)**
- **Supported-claim share:**
  - `full` 0.941 / 0.929;
  - pre-C8 0.929 / 0.913;
  - b5 0.658 / 0.681. Δ vs `full` is −0.279 / −0.244, p 0.062 under both judges, so all 5 users point the same way.
- **Unsupported claims per story:** `full` 0.217 under both judges; b5 0.455 / 0.596.
- **Per claim [computed from `judged/faithfulness_story*.json`]:**
  - `full`: 13 of 500 claims unsupported (2.6%, gemini) and 13 of 716 (1.8%, sol);
  - b5: 26 of 161 (16.1%) and 37 of 229 (16.2%).
  - b5 stories are short (about 2.7–3.8 claims vs 8–12 for `full`). Per story, the "any unsupported" measure **understates** b5's per-claim gap.
- **The judges count claims very differently.** sol splits `full`'s 60 stories into 716 claims, gemini into 500.
- **Inter-judge agreement on "any unsupported", story level [computed from the per-story JSONs; matches prep §2]:**

  | Sample | Agreement | κ |
  |---|---|---|
  | full final | 0.88 | 0.56 |
  | pre-C8 | 0.88 | 0.62 |
  | b5 | 0.82 | 0.59 |

  This is better than the sentence-level calibration (0.36–0.43), because the judges disagree more on which sentence than on whether a story has a problem.

**C8 effect**
- **Random sample, paired** (`eval/runs/final-full/judged/c8_effect*.json`):
  - final − pre on "any unsupported" is −0.033 under both judges (gemini [−0.100, 0.033]; sol [−0.083, 0.000]). That is 2 of 60 stories.
  - The sample holds 47 kept, 7 lengthened, 6 repaired, and no drops.
- **All stories C8 changed** (`report/tables/t2_c8_targeted.md`, 176 slots: 138 unchanged, 36 changed, of which 21 repaired and 15 lengthened, and 2 dropped):

  | Judge | Changed: pre → final | Conditional Δ (n 36) | Population Δ (n 174) |
  |---|---|---|---|
  | sol | 0.444 → 0.250 | −0.194 [−0.333, −0.056] | −0.040 [−0.075, −0.006] |
  | gemini | 0.361 → 0.222 | −0.139 [−0.278, 0.000] | −0.029 [−0.057, 0.000] |

  Both dropped drafts had unsupported claims under both judges.
- **Breakdown [computed from `c8_targeted*.json`]:**
  - **Repaired stories:**
    - sol: 13 of 21 flagged before, 7 after (7 fixed, 1 newly flagged);
    - gemini: 11 → 5 (6 fixed, 0 new).
  - **Lengthened stories** are neutral: sol 3 → 2, gemini 2 → 3.
  - **Remaining flags in the random sample:** of the stories still flagged after C8, 6 of 9 (gemini) and 7 of 10 (sol) were stories C8 **kept unchanged**. In the sample's `kept` group, 0.128 (gemini) / 0.149 (sol) carry an unsupported claim.

**What it means**
- The writer is already mostly faithful. About 97–98% of claims are not judged unsupported **[computed above]**, and 93–95% are fully supported (the rest are partly supported).
- C8 fixes about half the problems it finds. It changes about 20% of stories (36 of 176). But 8–10 of its 21 repairs (40–50%) were on drafts the judges saw no unsupported claim in **[computed: 21 − 13 sol, 21 − 11 gemini]**, and a quarter to a third of repaired stories still carry a judge-flagged claim afterwards (5–7 of 21).
- Most residual errors are ones C8's checker (Haiku) **didn't flag at all**. So C8's ceiling is its recall, not its repair step.
- In population terms C8 changes the outcome for about 5–7 of 174 spoken stories **[computed: 0.029–0.040 × 174]** plus 2 drops. It's real (the sol CI excludes 0, gemini's touches it) but small.

**After the error analysis** (`report/failures/t2.csv`, which covers **every** judge-flagged sentence in the two final samples, not a subsample)
- **`full`, 16 flagged sentences:**
  - 8 are grader errors: sol flags "new" as unsupported recency, or a faithful paraphrase; gemini flags hedged caveats.
  - 8 are real: 2 `source_metadata`, 2 `extrapolation`, 2 `world_knowledge`, 2 `src.unfaithful_paraphrase`.
  - Mapped to stories **[computed]**: 13 flagged stories → **8 with a real failure (0.13)**, 5 of them S1.
- **b5, 27 sentences:**
  - 5 meta: 2 grader errors, 3 harness errors where the recorded passage is the wrong snippet of the same OCHA page.
  - 22 real, mostly `write.unsupported:source_metadata` (15).
  - Stories **[computed]**: 26 flagged → **21 real (0.35)**, 20 with an S1.
- **Sensitivity [computed]:** treat facts taken from the page title or date, and correct world knowledge, as not unsupported. Then `full` has 4 of 60 stories and b5 has 6 of 60. The gap shrinks to almost nothing.
- **What the real failures look like:**
  - `full`: a "leaderboard" named only in a page title (p-0.io; `sim_kate` Nov 25 and Nov 29, the same project briefed twice, possibly a `sel.repeat`); a C6 pack fact that adds a first name and role the passage lacks ("Drew Breunig", `sim_kate` Nov 29); added framing ("startups … are watching closely").
  - b5: wrong citations (a Kherson claim cited to a Yemen snippet; a ChinaTalk piece absent from the search cache, possibly fabricated) and misattribution ("Google says" for 9to5google's own voice).

**Confidence**
- The direction full < b5 is consistent under both judges, and the supported-claim gap is large (all 5 users agree).
- The "any unsupported" Δ CIs are wide and the sign-flip p is 0.12–0.25.
- The absolute rate depends heavily on the judge and on what counts as "supported": 0.13–0.17 for `full`, or about 0.07 under the lenient reading **[computed: 4/60]**.
- The error analysis only re-checked flags. Nobody checked for missed problems (false negatives).

**Implications**
- **For the agent:**
  - C8's recall is the bottleneck.
  - Pack facts (C6) can add details their quote doesn't contain, and the writer repeats them. C8 checks against the cited and note passages (`story_check.py`), so in principle it could catch these, but it didn't. A check of each pack fact against its own passage at C6 would stop the "Breunig" class earlier.
  - The writer should not take facts from page titles.
- **For the paper:**
  - Claim "mostly grounded; about 2–3% of claims, about 13–17% of stories, carry an unsupported claim".
  - Claim "C8 cuts the share of rewritten stories with an unsupported claim by about 40%" (0.44 → 0.25 sol; 0.36 → 0.22 gemini), not "C8 makes briefs grounded".
  - For b5, say most of its unsupported claims are facts from page titles its cited snippets don't carry.

### T3 Spoken answers

**Question.** On your real questions, does the full voice agent (packs, stored set, `get_story`) answer more groundedly than the same model with only the brief and search?

**Numbers** (`report/tables/t3_answers.md`, `t3_paired.md`; n = 37 each; judge sol)

| | baseline | full |
|---|---|---|
| Correct and supported | 17 | 20 |
| Unsupported | 14 | 10 |
| Incorrect | 3 | 3 |
| Abstained | 3 | 4 |
| Grounded rate (excludes abstained) | 0.50 | 0.61 |
| Offered search without calling it | 2 | 3 |
| Claimed an action without the tool | 1 | 1 |
| quick_search calls | 25 | 17 |
| `get_story` calls | 0 | 0 |
| Median first sentence / first content (ms) | 1112 / 1419 | 1170 / 1427 |
| Voice cost (USD) | 0.039 | 0.070 |

**Paired results**
- Correct-and-supported: both 13, baseline only 4, full only 7; McNemar p = 0.549.
- Unsupported: both 7, baseline only 7, full only 3; p = 0.344.

**What it means**
- `full` is slightly ahead, but the difference is 3 questions out of 37 and it isn't distinguishable from noise.
- `voice_full` **never called `get_story`**, so the stored-set tool wasn't exercised. Any advantage comes from the packs and story notes in the context. That context is bigger, about 41k input tokens on t3-001, which is why `full` costs about twice as much.
- `full` searches less (17 vs 25 calls) and offers more. Its 3 `voice.offer_not_act` failures are questions where it had pack material and offered a search instead of running one: t3-022 (where the baseline searched and answered) and t3-026 are S2.

**Error analysis (35 rows)**
- **12 grader errors, 6 per arm.** The judge flags:
  - plain-language definitions of general terms, which the voice prompt allows (`voice.turn.md:110`; e.g. t3-029, t3-033);
  - "I've saved that question" after a real `bookmark_question` call (t3-012 baseline, t3-023);
  - correct absence hedges (t3-013 full, t3-021).
- **Correcting for them [computed]:** moving those 12 answers to correct-and-supported gives baseline 23/37 and full 26/37. The discordant pairs stay 4 vs 7 (t3-013 becomes "both" and t3-012 joins "baseline only"; t3-008 becomes "both" and t3-020 joins "full only"), so McNemar p is unchanged at 0.549.
- **Real failures:**
  - baseline 13, of which S1: 4;
  - full 10, of which S1: 2.
- **Categories:**
  - `ungrounded_answer:extrapolation` (baseline 5, full 2);
  - `offer_not_act` (2, 3);
  - `misread_intent` (2, 2). Both arms misread the same garbled transcripts: t3-009 "I weren't curious about…" and t3-015 "openeis", an STT error for OpenAI;
  - `brief_contents` (1, 1). Full said two stories were "outside the brief" when both were in it (t3-012); the baseline claimed a "wider set" it doesn't have (t3-024).

**Confidence.** Low for a between-arm claim. The data support a descriptive claim (about 45–55% of answers correct and supported on raw judge labels, about 60–70% after grader correction **[computed: 17–20/37; 23–26/37]**) and a failure-mode story.

**Implications**
- **Agent:** search when a checkable fact isn't in the packs instead of offering; handle garbled transcripts by asking rather than reinterpreting; ground statements about what the brief contains in the brief itself.
- **Paper:** report T3 as descriptive with the paired table. Don't claim the packs/stored set improve answers. Note `get_story` went unused.

### T4 Conversation control

**Question.** Does the agent follow a written spec for interrupt, hold, resume, navigation and voice interest edits?

**Numbers** (`report/tables/t4_control.md`)
- 81 of 84 scenario runs pass (0.96).
- 27 of 28 scenarios pass all 3 runs.
- Median first sentence 1500 ms (p90 1904); first non-filler 1551 ms (p90 2042).

**What it means.** Hold, resume at the interrupted sentence, "yes" runs exactly the offered action, stop-while-thinking without side effects, interest edits (including three phrasings that each use one tool) and navigation all work reliably.

**The failure, T4-18.** You interrupt and ask about Cognition's round, saying "Don't search yet and don't ask me a question: just tell me you could look it up". The agent says "I could look up what other people are saying about it if you'd like" in words, **without the offer tool**. No offer state opens, and after 3 s of quiet the brief resumes at s023 over the open offer (`eval/runs/final-t4-r1/results.json`: the failed assertions are "an offer was opened as state (offer tool)", "no resume_brief while the offer is open" and others).
- The failure is deterministic: 3 of 3 runs, plus both quick checks.
- The script itself tells the model not to ask a question, which plausibly pushes it away from the offer tool. The spec still counts it, because the listener hears an offer and then the brief talks over it.

**Confidence**
- High that the state machine does what the spec says. Many scenarios are routed in code ("no model call"), so they pass deterministically.
- Low as evidence about real-world robustness:
  - the spec and scripts were written by the developer;
  - the runs are text mode, not audio;
  - 3 runs per scenario is thin. A behaviour that fails 20% of the time would pass all three runs with probability 0.8³ ≈ 0.51 **[computed]**.

**Implications**
- **Agent:** detect a spoken offer in the answer text (e.g. "I could … if you'd like") and open offer state in code, or hold on any answer ending in an offer pattern.
- **Paper:** report T4-18 as a known limitation and say T4 is spec conformance, not user testing.

---

## 4. The error analysis

**Counts by stage and arm** (`report/failures/summary.md`; first pass by Claude, **not yet reviewed by you**)

| Task | Run | news | src | sel | write | voice | meta | total |
|---|---|---|---|---|---|---|---|---|
| T1 | full | 19 | 0 | 8 | 0 | 0 | 2 | 29 |
| T1 | b1 | 20 | 0 | 0 | 0 | 0 | 0 | 20 |
| T1 | b5 | 0 | 0 | 30 | 6 | 0 | 0 | 36 |
| T2 | full | 0 | 2 | 0 | 6 | 0 | 8 | 16 |
| T2 | b5 | 0 | 1 | 0 | 21 | 0 | 5 | 27 |
| T3 | baseline | 0 | 0 | 0 | 0 | 13 | 6 | 19 |
| T3 | full | 0 | 0 | 0 | 0 | 10 | 6 | 16 |
| T4 | r1–r3 | 0 | 0 | 0 | 0 | 3 | 0 | 3 |

Totals: 166 rows; meta (not the agent) 27, i.e. 16% **[computed]**.

**What counts as a failure, per task**
- **T1:**
  - a Top story you labelled that the user's briefs missed within 2 days;
  - a `full` for-you pick with relevance < 0.2;
  - a brief with < 3 stories.
- **T2:** a sentence either judge labelled unsupported.
- **T3:** an answer judged incorrect or unsupported, or one that failed a code check.
- **T4:** a failed scenario run.

**Main failure modes, with examples**
1. **Newsroom ranking misses** (`news.missed`). These are 39 of the 49 `full` + `b1` T1 rows. Examples:
   - `kate:rk:hs-6962c92b3292`, Palo Alto: never in the digest;
   - `hs-68339af1a346`, ElevenLabs: rank 14–15;
   - `hs-f14ff77fae7b`, Mercor: rank 19.
2. **Facts from page metadata** (`write.unsupported:source_metadata`). 15 b5 rows and 2 `full` rows. Examples:
   - b5 `sim_t05` Nov 26 s005 "backing such curbs three times": from the Axios title;
   - `full` `sim_kate` Nov 25 s015, the p-0.io "leaderboard".
3. **Unfaithful pack facts** (`src.unfaithful_paraphrase`). `full` `sim_kate` Nov 29 s012 "Drew Breunig"; `sim_t01` Nov 27 s031 "Researcher Mantas Mikaitis".
4. **Lost profile** (`sel.bad_query:profile_lost`). The b5 defect, §5.
5. **Voice offers instead of acting** (`voice.offer_not_act` / `voice.untracked_offer`). T3 t3-022 and t3-026 (full), and T4-18.
6. **Misread intent from STT errors.** t3-009 and t3-015 in both arms.

**Agent failure vs grader or harness error**
- **T2:** 10 grader errors, 5 per judge:
  - sol reads wording strictly ("new", "launched", "warned today" on the right Friday);
  - gemini flags hedged caveats and framing.
  - Of the 12 single-judge flags on `full`, 9 are grader errors (prep §5). **When the two judges disagree, the flag is usually wrong; when both flag, it's usually real.**
- **T2 harness:** 3 harness errors in b5 (the recorded passage was the wrong snippet of the same document).
- **T3:** 12 grader errors.
- **T1:** 2 grader errors (subtopic tags miss policy relevance).

**Severity choices worth a look**
- Almost all T2 rows are S1 ("a false statement reached the listener"). But many `source_metadata` facts are probably **true**: the title supports them. "Unsupported by the cited passage" isn't the same as "false".
- `full`'s two `world_knowledge` rows are S3, while b5's similar title-sourced facts are S1. Pick one rule.

---

## 5. Cross-cutting issues and threats to validity

**Judge reliability**
- The two T2 judges agree only moderately (story κ 0.56–0.62 **[computed]**; sentence κ 0.36–0.43 in calibration).
- About a quarter of flagged T2 sentences and a third of flagged T3 answers are grader errors (10/43 and 12/35).
- The headline-judge choice rests on Claude's adjudicated reference, not human gold. Your optional adjudication of the 15 disagreements isn't in the repo (plan tracker K-1).
- T3 uses a single judge.

**Sample size**
- 5 personas means the sign-flip p can't go below 0.0625, and 5-cluster bootstrap CIs are likely too narrow.
- 60 stories per T2 sample gives about ±0.12 on a share near 0.4 (plan).
- T3 has 37 questions and T4 has 3 runs per scenario.

**The b5 baseline is defective**
- `app/agents/cos/naive.py:profile_text` returns `memory.profile_text` when it's non-empty. Once a session has written notes, the interest list never reaches the model.
- **[checked in `eval/runs/final-b5/traces/`]:**
  - The damage is concentrated in `sim_kate` and `sim_t01`. They briefed world/humanitarian news (Ukraine, Yemen, Sudan) on 4 and 3 days respectively, and `sim_t10` once: 8 off-beat user-days in total.
  - There are also 4 empty briefs, 3 of them for `sim_kate` and `sim_t01`.
  - `sim_t05`'s `profile_text` was empty on its first two days, so b5 fell back to the interest list. `sim_t03` and `sim_t10` had "more like: …" notes that carried some interest signal.
  - Together, 12 of 30 b5 user-days have no on-beat story **[computed: 8 + 4]**, and 34 of 133 b5 stories fall on off-beat days.
- **Effect on T1.** b5 understates a naive baseline, especially for selection.
- **Effect on T2.** Grounding is judged per story whatever the topic, so the effect is smaller. But the source mix shifts toward UN/OCHA snippets, which generated the harness errors.
- **b5 also isn't measurable on three T1 metrics** because of how it's built, defect or not. Its stories carry no candidate URLs or subtopics and come from open web search, outside the labelled pool.

**The T3 baseline** isn't a weak strawman: it's the same voice model with search. That makes its near-parity meaningful.

**Simulated personas**
- Relevance is measured against hidden weights the simulator was built from, so onboarding extraction may inflate it.
- The simulated sessions affect memory, and that is exactly how the b5 defect was triggered.

**Replayed news days**
- The rebuilt days' pool is mostly Google News keyword hits and thin on real news. You said "none of these really feel like top news" (plan, T1).
- The date cap drops 351 undated hits for `full`.
- Nov 29 has no coverage-important story, so the importance pool is only 27 stories.

**Label quality**
- Your Top tier has 8 stories, none on Nov 28–29, so Top recall moves in steps of 1/8.
- Coverage labels (v2, k = 2) agree with your tiers only moderately (Spearman ρ 0.41 on the T1 days; plan).
- T2/T3 have no human grounding labels.

**Two CI families for T2.** The tables (user-cluster, user-day units) and the judged JSONs (bootstrap over stories) give different numbers for the same quantity. For sol `full`, "any unsupported" is 0.167 [0.017, 0.317] in the table vs [0.083, 0.267] in the JSON; for b5 it is 0.340 vs 0.350. Pick one per table and say which.

---

## 6. Thesis check

Thesis (`docs/eval-plan.md`): *on replayed news days and on Kate's real questions, the agent picks more relevant stories than simpler baselines, says only what its sources support, and handles the conversation correctly; the error analysis shows where each of these breaks.*

| Claim | Evidence | Strength | Caveat |
|---|---|---|---|
| Picks more relevant stories than b1 | Relevance 0.392 vs 0.209; Δ CI excludes 0; all 5 users | **Strong** (for this design) | 5 personas; possible onboarding leakage; replayed thin days |
| Picks more relevant stories than b5 | Not measurable; Top recall 0.500 vs 0.000 | **Not supported** (can't be tested as run) | b5 defect; b5 outside the labelled pool |
| Doesn't lose important news | Importance recall 0.148 vs b1 0.222; your Top 0.500 = b1 | **Weak / mixed** | Loses some hindsight importance; misses are newsroom-ranked |
| Says only what its sources support | 94% of claims supported; 15–17% of stories flagged; about 13% after sort | **Moderate** (as "mostly"); "only" not supported | Judge-dependent; no false-negative check |
| More grounded than b5 | 0.150 vs 0.346 stories; about 2% vs 16% of claims | **Moderate** | Mostly title/date-sourced facts; lenient reading 4 vs 6 of 60 |
| C8 improves grounding | Changed stories 0.44 → 0.25 (sol); population −0.03 to −0.04 | **Moderate** where it acts, **weak** overall | Small population effect; most residual errors unflagged by C8 |
| Answers your real questions better than brief+search | 20 vs 17 correct; p = 0.55 | **Weak / not supported** | Single judge with 1/3 false flags; `get_story` unused |
| Handles the conversation correctly | 81/84; 27/28 scenarios always pass | **Strong** within spec | Self-written spec, text mode, 3 runs; T4-18 |
| Error analysis shows where each breaks | 166 sorted rows; clear modes per stage | **Moderate** | First pass, unreviewed; T2 covers only judge flags |

---

## 7. What the results imply

**For the paper's framing**
- The honest story is "personalised selection that works, grounding that is mostly right with a claim check that helps at the margin, and reliable turn-taking", plus a clear map of where things break.
- The strongest results are the relevance win over b1 and T4.
- Several results argue that the **pipeline's earliest stage** (the newsroom digest) and **source handling** (pack facts, titles) matter more than the late checks:
  - the newsroom misses;
  - C8's limited reach;
  - the title-sourced facts.

  That is a useful, defensible message.

**For the agent: what to fix next, in order of payoff**
1. **Newsroom ranking.** Big funding and deal stories at digest ranks 6–19 or missing altogether account for all of `full`'s and b1's Top misses.
2. **C8 recall.** Check pack facts against their passages (C6), and forbid title-only facts in the writer.
3. **Voice.**
   - Open offer state for spoken offers (T4-18).
   - Search rather than offer when the packs lack the fact.
   - Clarify garbled transcripts instead of reinterpreting them.
4. **One-saga cap** for personas without that interest (Anthropic IPO).
5. **b5** if you keep it (§8).

**What not to claim**
- Any statistically significant difference at p < 0.05 in T1 or T2 (impossible with 5 users), or in T3.
- That the agent "says only what its sources support".
- That C8 "makes the brief grounded". It moves about 3–4% of stories.
- Any b5 selection result beyond "a single-call baseline with a lost profile briefed none of your Top stories".
- That the stored set or `get_story` helps answers (unused).
- That T4 shows real-user robustness.
- Memory learning (out of scope).

---

## 8. Open decisions for you

1. **b5: fix and rerun, or rescope?**
   - Option A: tag `eval-final.1`, patch `profile_text` to always include interests, and rerun b5 plus T2 judging (about $2.5 + $3, prep §5).
   - Option B: keep b5 for T2 only and present T1 b5 as a cautionary note.
   - My read: B is honest and cheap. A is the only way to make a b5 selection claim.
2. **Headline T2 judge and the "title/date" question.** Does a fact supported only by the cited page's title count as unsupported? This choice moves b5's gap from large to small. Your 15-minute adjudication of the judge disagreements would also settle the headline-judge choice.
3. **Severity rules.** S1 for title-sourced, probably true facts, or S2/S3? Make it consistent with `full`'s `world_knowledge` S3 rows.
4. **Review the first-pass sort.** The documented process is that you review every S1 (about 30 across T2/T3) and a random 20% of the rest.
5. **T3 reporting.** Raw judge labels, or a grader-corrected version (23 vs 26) shown alongside?
6. **T4-18.** Report it as a known limitation, and say the script told the model not to ask?
7. **Worked examples (pick 2–3).** Candidates:
   - Palo Alto / ElevenLabs: a newsroom miss, the same in both arms, which shows that stage matters.
   - "Drew Breunig": an unfaithful pack fact that the writer repeated and C8 didn't flag.
   - b5 "three times" from the Axios title: the metadata class.
   - T4-18: a spoken offer without state.
   - t3-022: the full agent offers instead of searching, and the baseline answers.
8. **Which CI family for T2** (user-cluster tables vs story bootstrap), and whether to add the per-claim rates.

---

## 9. Where every number comes from

| Numbers | File |
|---|---|
| T1 all metrics, b5 "not measurable" note | `report/tables/t1_selection.md` |
| T2 sol / gemini story and claim rates, C8 repair/drop shares | `report/tables/t2_grounding.md`, `report/tables/t2_grounding_judge2.md` |
| T2 story-bootstrap rates, claim counts, per-story labels, κ inputs | `eval/runs/final-{full,b5}/judged/faithfulness_story*.json` |
| C8 paired effect on the random sample, by status | `eval/runs/final-full/judged/c8_effect*.json` |
| C8 on all changed stories; per-status breakdown | `report/tables/t2_c8_targeted.md`, `eval/runs/final-full/judged/c8_targeted*.json` |
| T3 counts, latency, cost | `report/tables/t3_answers.md`, `eval/runs/final-t3/{summary.md,run_meta.json}` |
| T3 paired / McNemar; per-question labels | `report/tables/t3_paired.md`, `eval/runs/final-t3/graded.jsonl` |
| T4 pass rates; T4-18 assertions | `report/tables/t4_control.md`, `eval/runs/final-t4-r{1,2,3}/results.{md,json}` |
| Costs | `report/tables/cost_t1_t2.md`, `docs/eval-final-analysis-prep.md` §2, §5 |
| Failure counts and rows | `report/failures/summary.md`, `report/failures/t{1,2,3,4}.csv`, `report/failures/candidates/*.jsonl` |
| Taxonomy, severity scale, v1.1 changes | `docs/failure-taxonomy.md` |
| b5 defect, profile text per day | `app/agents/cos/naive.py`, `eval/runs/final-b5/traces/*.jsonl` |
| C8 statuses defined | `app/agents/cos/story_check.py` |
| Replay search counts | `eval/runs/final-full/summary.json` |
| Design, labels, judge calibration, statistics plan | `docs/eval-plan.md` |
