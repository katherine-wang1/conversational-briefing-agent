# Final evaluation: results briefing for Kate

This is a reading aid for planning the paper's evaluation overview and results sections. It is not report text: it gives numbers, plain explanations, interpretations and open questions.

- Every number points to a file (source map in §9).
- Anything I worked out that isn't in a table is marked **[computed]**, with its inputs.
- **Δ always means arm − `full`.** So "b1 Δ −0.184" means b1 is lower than `full`.

Revised 2026-12-11 after an independent review (`docs/eval-final-overview-review.md`).

---

## 1. One-page summary

**What was tested.** The frozen agent (tag `eval-final`) on four tasks:
- **T1 story selection:** 5 simulated personas × 6 replayed AI-beat days (Nov 24–29), 3 arms.
- **T2 grounding:** 60 sampled spoken stories per sample, two LLM judges, and the effect of the claim check C8.
- **T3 spoken answers:** 37 of your real questions, against the voice agent and a brief-plus-search baseline.
- **T4 conversation control:** 28 scripted conversations × 3 runs.
- **Error analysis:** a first-pass sort of 166 failures by Claude, not yet reviewed by you.

Every T1/T2 arm ran once (seed 1).

**Most important findings**

1. **The selector reliably steers toward the stated interests.**
   - Relevance to hidden interests: `full` 0.392 vs `b1` (newsroom only) 0.209; Δ −0.184 [−0.323, −0.089].
   - All 5 personas point the same way (p = 0.062, the floor with 5 users).
   - Partly built in: `full` scores stories against interests from onboarding, and b1 has no interest signal at all.
   - Whether this is the relevance a listener would perceive is untested.
2. **Importance: a small trade-off against b1, and the same Top-story misses.**
   - b1 briefs about 2 more of the 27 widely covered stories (0.222 vs 0.148, p 0.124). This is expected, since b1 ranks by coverage and `full` gives 4 of 6 slots to interests.
   - On your Top stories, both arms brief 20 of 40 (user, story) pairs, and 19 of `full`'s 20 misses are the same newsroom misses as b1's.
   - Personalisation gained one (SpaceX for `sim_t03`) and lost one (chip curbs for `sim_t10`).
3. **The naive baseline b5 has a defect.** `naive.py` sends `memory.profile_text` when it is non-empty, and for `sim_kate` and `sim_t01` that field held only session notes.
   - 8 user-days briefed off-beat world news because of this.
   - Separately, 4 briefs came out empty (cause not recorded; 3 on Nov 26).
   - Three b5 T1 metrics can't be measured by design.
   - One b5 selection result is still usable. Even the two personas whose profile reached b5 got none of your Top stories, and its Top + Worth recall is 0.010 vs 0.210 (all 5 users agree).
4. **Stories are mostly grounded, not "only what the sources support".**
   - Pooled, 0.948 (gemini) / 0.934 (sol) of claims are supported.
   - 0.150 / 0.167 of stories have ≥ 1 unsupported claim.
   - The first-pass sort judged some flags to be grader errors. Removing them leaves 8 of 60 stories (13%) with a real unsupported sentence **[computed]**. Missed problems weren't looked for, so treat that as a floor.
   - Under sol, 57% of stories have at least one claim that isn't fully supported (partly supported or unsupported).
5. **b5 is clearly less grounded per claim, and only b5 mis-cites.**
   - Stories with an unsupported claim: 0.346 vs 0.150 (gemini).
   - Unsupported claims: about 16% of b5's vs about 2% of `full`'s **[computed]**.
   - 15 of b5's 22 real failing sentences (14 of 21 failing stories) state facts found only in the cited page's title or date.
   - Treating those, and the 3 world-knowledge rows, as supported narrows the story count to 4 vs 6 of 60, too few to compare. Per claim, b5 still has about 4× more unsupported content **[computed]**, and all the wrong citations.
6. **C8, the claim check, helps where it acts and acts on few stories.**
   - Of the 36 stories it rewrote, judge-flagged stories fell 16 → 9 (sol) and 13 → 8 (gemini).
   - Over all 174 spoken stories the change is −0.040 (sol) / −0.029 (gemini).
   - Every real residual failure in the sample sits in a story C8 kept or only lengthened.
7. **Spoken answers: `full` is directionally better, and T3 can't tell.**
   - Correct and supported: 20 vs 17 of 37 (McNemar p 0.55).
   - `full` also answers more fully (23 vs 17) and faster (mean 3.7 s vs 4.8 s), with fewer searches (17 vs 25).
   - With 11 discordant questions, only a 10:1 split would be significant.
   - `full`'s main failure is offering a search instead of answering, which the judge scores as abstention.
8. **Conversation control conforms to its spec.**
   - 81 of 84 runs pass.
   - The one failure, T4-18, is deterministic: an offer spoken without the offer tool, so the brief resumes over it.
   - The spec was written around the agent's behaviour.
9. **About 1 in 6 sorted failures isn't the agent's fault.** 27 of 166 rows are grader or harness errors **[computed]**, so the judges are a weak link in T2 and T3.

**Verdict on the thesis.** Partly supported.
- Strong on steering toward interests vs b1 and on spec conformance.
- Moderate on grounding: mostly grounded, clearly better than b5 per claim.
- Weak on spoken answers: no detectable difference at n = 37.
- b5 selection results are limited by the defect.

---

## 2. Setup in brief

**The agent.** A shared newsroom stage ranks the day's AI stories into a 30-story digest. A per-user pipeline (steps C1–C8) then:
- picks 6 stories (1 big-news, 4 from interests, 1 outside them);
- builds a source pack of passages per story;
- writes each story as a cited spoken paragraph;
- runs **C8**.

C8 checks every sentence against the story's cited and note passages. If a sentence is unsupported, or the story is too short, the writer rewrites the story and C8 re-checks it, **up to two rewrites** (`MAX_REPAIRS = 2` in `app/agents/cos/story_check.py`; that file's docstring says one). A story that still has unsupported claims is dropped and replaced by a reserve. C8's outcomes are:
- **kept:** unchanged;
- **repaired:** rewritten to fix flagged claims;
- **lengthened:** rewritten only because it was too short;
- **dropped.**

The voice agent (Haiku 5.5) reads the brief, answers from the packs, the stored set (about 20 stories), `get_story` and quick search, and handles interruptions and interest edits.

**Arms**
- `full`: the agent as built.
- **b1** (`b1_importance_only`): the digest's top stories, no personalisation. All users get one story list per day (two on Nov 25).
- **b5** (`b5_naive`): one model call with search and the profile text writes the brief. No newsroom, packs or C8.
- **T2 pre-C8:** the same `full` story slots, captured before C8.
- **T3:** `voice_full` vs `voice_baseline`. The baseline is the same voice model with the brief text and plain search only; `get_story` is blocked.

**Data**
- **Days:** Nov 24–29, rebuilt. Search is date-capped.
  - `full` kept 823 hits and dropped 351 undated and 55 later ones; that is 29% of about 1,229 dropped as undated **[computed]**.
  - b5 was capped the same way: 443 kept, 115 undated and 68 later dropped (`eval/runs/final-*/summary.json`).
- **Personas:**
  - `sim_kate`;
  - `sim_t01`, NLP postdoc;
  - `sim_t03`, B2B product manager;
  - `sim_t05`, policy analyst;
  - `sim_t10`, alignment researcher.

  Their hidden interest weights are the relevance ground truth.
- **Labels:**
  - Coverage: a story is important if ≥ 2 independent publishers covered it within 48 h (rule v2, **k = 2**). That gives 27 important stories on the T1 days.
  - Your tiers: 118 stories (Top 8, Worth 34, Skip 76).
  - **d = 2:** a story counts as briefed if any brief carried it within 2 days.
- **T3:** 37 questions from your Dec 1–3 exports, each with that export's fixed context.
- **T4:** 28 scripted text-mode scenarios against the real voice model.

**Judges**
- **T2:** two judges with prompt v2.
  - **gemini** (`google/gemini-4-hydrogen`) is the plan's headline judge.
  - **sol** (`openai/gpt-6.2-sol`) is the strict reading.
  - Calibration κ was 0.36–0.43 at sentence level, too low to use one judge.
- **T3:** sol only (κ 0.70 on 13 answers).
- **κ** is chance-corrected agreement: 0 means chance, 1 means perfect, ≥ 0.6 is usually "substantial".

**Statistics**
- **T1/T2 tables:**
  - CIs are a cluster bootstrap over the 5 users. Units are user-days, or users for pooled metrics.
  - p is a user-level sign-flip test; with 5 users it can't go below 2/32 = 0.0625.
  - A 5-cluster bootstrap tends to give CIs that are too narrow, and no CI includes run-to-run randomness (one seed).
- **T2 story-level JSONs:** bootstrap over the 60 stories. These are sometimes *narrower* still: sol `full` [0.083, 0.267] vs [0.017, 0.317] in the table.
- **C8 targeted:** slot bootstrap, which also ignores clustering by user and day.
- **T3:** exact McNemar. **T4:** descriptive.

**Cost**
- Valid run $13.78, plus $2.02 of C8-targeted judging; about $23.47 all in, including discarded runs (prep §2, §5).
- Per user-day, agent calls only: `full` $0.080, b1 $0.083, b5 $0.083 (`t1_selection.md`).
- These exclude the shared digests ($0.629 ÷ 30 ≈ $0.021 per user-day **[computed]**, `cost_t1_t2.md`), which `full` and b1 use and b5 by design doesn't. So all in, b5 is the cheapest.
- All arms came in under the plan's estimates (`full` $0.12).

---

## 3. Task by task

### T1 Story selection

**Question.** Does the agent pick stories that fit the person better than simpler pipelines, without losing the day's important news?

**Numbers** (`report/tables/t1_selection.md`)

| Metric | full | b1 (Δ, p) | b5 (Δ, p) |
|---|---|---|---|
| Relevance (30 user-days) | 0.392 [0.279, 0.536] | 0.209; Δ −0.184 [−0.323, −0.089], p 0.062 | not measurable |
| Importance recall, k = 2 (pool 27) | 0.148 [0.104, 0.193] | 0.222; Δ +0.074 [0.030, 0.119], p 0.124 | not measurable |
| Importance recall, k = 3 (pool 10) **[computed]** | 0.400 [0.280, 0.520] | 0.600; Δ +0.200 [0.080, 0.320], p 0.124 | — |
| Your Top recall | 0.500 [0.425, 0.575] | 0.500; Δ 0.000 [−0.075, 0.075], p 1.000 | 0.000; Δ −0.500 [−0.575, −0.425], p 0.062 |
| Your Top + Worth recall | 0.210 [0.176, 0.243] | 0.238; Δ +0.029 [−0.005, 0.062], p 0.386 | 0.010; Δ −0.200 [−0.233, −0.167], p 0.062 |
| Topic entropy (bits) | 2.393 [2.136, 2.650] | 2.168; Δ −0.225 [−0.482, 0.033] | not measurable |
| Latent interests surfaced | 0.100 [0, 0.300] | 0.100 | 0.000 |
| Length within ±20% | 0.400 [0, 0.800] | 0.400 | 0.000 |

The k = 3 row is not in any repo table. I made it by copying `eval/labels/coverage_ai_2026-11-16_2026-12-01_v2.jsonl` with `important_cov` kept only where `publishers` has ≥ 3 entries. That leaves 10 stories on the T1 days, matching the plan's 1.7 a day. I then ran `eval.analysis.compare_arms --runs final-full final-b1 --group t1` on that copy. The same command on the original labels reproduces the k = 2 row exactly.

**What it means**
- **Relevance.** `full`'s picks match hidden interests about 1.9× as well as b1's **[computed: 0.392 / 0.209]**.
  - That is mechanism working as designed: the scorer (`app/agents/cos/score.py`) ranks by subtopic and entity overlap with the interests from onboarding, and the grader scores similar matches against the hidden weights.
  - Any arm that uses the profile would beat b1. Read it as "steers reliably toward stated interests", not as perceived relevance.
- **Importance.** About 4 vs 6 of 27 **[computed: 0.148 × 27, 0.222 × 27]**, and at k = 3, 4 vs 6 of 10 **[computed]**.
  - b1 ranks by newsroom importance, which digest entries derive partly from independent-domain counts, close to the label rule. So b1's lead is partly built in.
  - The plan expected only a small advantage *over* b1 (§Statistics). On importance, b1 is ahead instead.
- **Your Top stories.** Pooled, both arms brief 20 of 40 (user, Top story) pairs.
  - The newsroom misses, with 1-based digest positions (`eval/runs/final-full-digests/digests/`):
    - Palo Alto / Applied Compute was never in the digest;
    - SpaceX was 7th of 30 on Nov 26 (20th on Nov 27);
    - ElevenLabs was 16th on Nov 26 and 15th on Nov 27;
    - Mercor was 20th on Nov 28.
  - `full` missed SpaceX for 4 of 5 users. `sim_t10` missed the chip-curbs story even though it was 3rd in the digest (`t1.csv`, `sel.missed_relevant`).
  - So 19 of 20 misses are the newsroom's, and personalisation is one up, one down. That is why `full`'s CI has width and b1's doesn't.
  - Neither arm reaches stories below about the digest's top 6, and `full` has only one big-news slot. **Ranking and the one-slot design both limit Top recall.**
- **Top + Worth.** About 1 in 5 for both arms. Six stories a day can't cover 42 labelled stories, and your tiers reflect your taste.
- **Entropy.** `full` is slightly more diverse; the CI crosses 0.
- **Latent interests and length.**
  - Latent interests: 0.100 [0, 0.300] for both arms. The CI shows the estimate is very imprecise at n = 5, and it's identical across arms.
  - Length: 0.400 [0, 0.800] for both. Per user it is a 0/1 outcome that depends on the persona, not the arm.
- **b5.** Top recall is 0 even for `sim_t03` and `sim_t05`, whose profile reached the model. This is descriptive (n = 2). b5 stories are matched to your labels by pack URL and then headline, which is weaker than the URL match used for the other arms.

**Confidence**
- Relevance direction: good (5/5 personas). Its size and meaning: moderate.
- b1's zero-width CIs capture no day-to-day variance.
- The relevance grader has false negatives: two policy-relevant export-control picks for `sim_t05` were tagged only "chips-and-compute" (`t1.csv`, `meta.grader_error`).

**Error analysis (85 rows)**
- **`full` (29 rows):**
  - 19 `news.missed` (14 ranked low, 5 not in digest);
  - 7 `sel.irrelevant_pick`. The two S2 picks are Anthropic-IPO stock stories for research-oriented `sim_t01`, Nov 28–29, flagged `also: news.concentration`;
  - 1 `sel.missed_relevant`;
  - 2 grader errors.
- **b1 (20 rows):** all `news.missed`.
- **b5 (36 rows):** 13 `profile_lost`, 17 `missed_relevant` (30 of 40 misses sampled), 6 `length_shortfall`.

**Implications.** Top recall depends on newsroom ranking and the slot design, not C1–C5. A one-saga cap for uninterested personas would fix the two S2 picks. Claim steering toward interests, report the importance trade-off, and use b5 only descriptively.

### T2 Grounding, including C8

**Question.** Do spoken stories say only what their cited passages support, and does C8 help?

**Stories with ≥ 1 unsupported claim** (60 stories per sample; user-cluster CIs)

| Sample | gemini (headline) | sol (strict) |
|---|---|---|
| full final | 0.150 [0.050, 0.284] | 0.167 [0.017, 0.317] |
| full pre-C8 | 0.183 [0.100, 0.300]; Δ +0.033 [0.000, 0.100] | 0.200 [0.067, 0.333]; Δ +0.033 [0.000, 0.067] |
| b5 | 0.346 [0.278, 0.426]; Δ +0.212 [0.021, 0.363], p 0.123 | 0.340 [0.241, 0.447]; Δ +0.186 [0.036, 0.315], p 0.252 |

**Other rates** (gemini / sol)
- **Claims supported:**
  - mean per-story share: `full` 0.941 / 0.929; pre-C8 0.929 / 0.913; b5 0.658 / 0.681. b5 Δ −0.279 / −0.244, p 0.062 under both judges;
  - pooled per claim: `full` 474/500 = 0.948 and 669/716 = 0.934.
- **Unsupported claims per claim [computed from `judged/faithfulness_story*.json`]:**
  - `full`: 13/500 (2.6%) and 13/716 (1.8%);
  - b5: 26/161 (16.1%) and 37/229 (16.2%).
  - b5 stories have about 3 claims, `full`'s 8–12, so per-story measures understate b5's gap.
- **Unsupported claims per story:** `full` 0.217 under both judges; pre-C8 0.283 / 0.317. Sol's Δ is 0.100 [0.017, 0.183].
- **Partly supported claims:**
  - Under sol, 0.567 of `full` stories have one that isn't fully supported (`any_not_supported`; gemini 0.30). C8 doesn't move this (Δ 0.000 sol, −0.017 gemini, `c8_effect*.json`).
  - Partly supported claims per story under sol: `full` 0.567, b5 0.577, on stories about 3× shorter.
  - In short, "mostly grounded" includes many partial matches, which the strict judge counts.
- **Inter-judge agreement on "any unsupported" [computed]:**

  | Sample | Agreement | κ |
  |---|---|---|
  | full final | 0.88 | 0.56 |
  | full pre-C8 | 0.88 | 0.62 |
  | b5 | 0.82 | 0.59 |

**C8 effect**
- **Random sample, paired** (`c8_effect*.json`):
  - "any unsupported" −0.033 under both judges, i.e. 2 of 60 stories; CIs touch or cross 0;
  - the sample holds 47 kept, 7 lengthened, 6 repaired, 0 dropped.
- **All 176 slots** (`t2_c8_targeted.md`): 138 unchanged, 36 changed (21 repaired, 15 lengthened), 2 dropped.

  | Judge | Changed: flagged pre → final | Conditional Δ (n 36) | Population Δ (n 174) | Claims/story, conditional |
  |---|---|---|---|---|
  | sol | 16 → 9 (0.444 → 0.250) | −0.194 [−0.333, −0.056] | −0.040 [−0.075, −0.006] | −0.306 [−0.556, −0.056] |
  | gemini | 13 → 8 (0.361 → 0.222) | −0.139 [−0.278, 0.000] | −0.029 [−0.057, 0.000] | −0.222 [−0.472, +0.028] |

  Counts are **[computed]** as share × 36.
- **By status [computed from `c8_targeted*.json`]:**
  - repaired: sol 13 → 7 of 21, gemini 11 → 5;
  - lengthened: neutral (3 → 2, 2 → 3).
  - 8–10 of the 21 repairs (38–48%) were on drafts the judges didn't flag. Whether those repairs fixed real problems the judges missed, or changed nothing that mattered, is unknown.
- **The 2 drops** both had unsupported claims, but the reserves that replaced them weren't compared, so don't count drops as a clean gain.
- **Where the remaining problems are [computed; `t2.csv` joined to `c8_effect.json`]:** all 8 real residual `full` failures in the sample are in stories C8 kept (6) or only lengthened (2), none in repaired ones. The flags left on repaired stories are all grader errors.
- **What it means.** C8's repair step works when it fires. Its limit is the checker's recall, not the repair. Its population effect is real but small, about 5–7 of 174 stories **[computed]**.

**After the error analysis** (`t2.csv` covers every judge-flagged sentence in the two final samples)
- **`full`:** 16 flagged sentences.
  - 8 are grader errors: sol flags "new" or faithful paraphrases; gemini flags hedged caveats.
  - 8 are real: 2 `source_metadata`, 2 `extrapolation`, 2 `world_knowledge`, 2 `src.unfaithful_paraphrase`.
  - That leaves 8 of 13 flagged stories real **[computed]**, 5 of them with an S1.
- **b5:** 27 flagged sentences.
  - 5 meta: 2 grader errors, 3 harness errors where the wrong snippet of the same OCHA page was recorded.
  - 22 real, 15 of them `source_metadata`: 21 of 26 flagged stories **[computed]**.
- **Lenient reading [computed]:** count title/date facts and the 3 world-knowledge rows (2 `full`, 1 b5) as supported.
  - Stories: `full` 4 of 60, b5 6 of 60.
  - Per claim: `full` 4/500–716 (0.6–0.8%), b5 6/161–229 (2.6–3.7%), still about 4×.
  - Only b5 has wrong citations: a Kherson claim cited to a Yemen snippet, and a ChinaTalk piece absent from the search cache, possibly fabricated.
- **Not a defect artefact [computed from the b5 traces and per-story JSONs]:**
  - 18 of b5's 60 judged stories fall on its 8 off-beat days;
  - on its 42 on-beat stories, 13 (0.31) have an unsupported claim under both judges, vs 0.15–0.17 for `full`.
- **Examples of real `full` failures:**
  - a "leaderboard" named only in a page title (p-0.io, `sim_kate` Nov 25 and Nov 29; the same project briefed twice, possibly a `sel.repeat`);
  - a C6 pack fact adding "Drew Breunig" and a role that the passage lacks;
  - added framing ("startups … are watching closely").

**Confidence.** The direction (full better than b5) is consistent under both judges, and per claim the gap is large. Absolute rates depend on the judge and on the definition of "supported". The corrected rates are floors.

**Implications**
- **For the agent:**
  - Improve C8's recall.
  - Check each C6 pack fact against its own passage. C8 checks cited and note passages, so it could in principle catch the "Breunig" class, but didn't.
  - Stop the writer using title-only facts.
- **For the paper:**
  - "about 2–3% of claims and 13–17% of stories carry an unsupported claim; many more have partly supported claims";
  - "C8 cuts flagged stories by about 40% among those it rewrites (16 → 9 sol, 13 → 8 gemini)";
  - for b5: "several times more unsupported content per claim, plus mis-citations; many of its failures are title-sourced".

### T3 Spoken answers

**Question.** On your real questions, does the full voice agent answer more groundedly than the same model with just the brief and search?

**Numbers** (`t3_answers.md`, `t3_paired.md`; n = 37 each; judge sol)

| | baseline | full |
|---|---|---|
| Correct and supported | 17 | 20 |
| Unsupported / incorrect / abstained | 14 / 3 / 3 | 10 / 3 / 4 |
| Grounded rate (abstentions excluded) | 0.50 | 0.61 |
| Answered fully (code check) | 17 | 23 |
| Offered search without calling it / via offer tool / deflected with offer | 2 / 1 / 2 | 3 / 0 / 2 |
| Deflected | 0 | 0 |
| Claimed an action without the tool | 1 | 1 |
| quick_search / `get_story` calls | 25 / 0 | 17 / 0 |
| Mean wall time (s) | 4.84 | 3.73 |
| Median / p90 time to first content (ms) | 1419 / 6805 | 1427 / 6415 |
| Voice cost (USD) | 0.039 | 0.070 |

Paired results:
- correct and supported: both 13, baseline only 4, full only 7; McNemar p 0.549;
- unsupported: 7 / 7 / 3; p 0.344.

**What it means**
- `full` is directionally better on everything:
  - +3 correct;
  - −4 unsupported;
  - more full answers;
  - about 1.1 s faster on average;
  - fewer searches;
  - offers about as often.
- `full` costs 1.8× as much **[computed: 0.0695 / 0.0388]**, from its larger context.
- T3 can't detect differences smaller than about a quarter of the questions: with 11 discordant questions, only a 10:1 split gives p < 0.05 **[computed, exact binomial]**. This is absence of evidence, not parity.
- `get_story` was never called, so the stored-set tool wasn't tested.
- **Abstentions hide `full`'s main failure.** t3-022 and t3-026 are offers instead of answers, scored as *abstained*, so they drop out of the grounded rate. On t3-022 the baseline searched and partly answered, with a misattribution: it was judged unsupported and sorted `ungrounded_answer:attribution`.
- **Code checks** found 0 deflections in both arms. Both "claimed an action without the tool" flags are false positives (`t3.csv`: t3-023 full, t3-024 baseline), so no real unbacked action claims were found.
- **Latency.** p90 time to first content is 6.4–6.8 s, the tail when a search runs. Your live-log latency (the plan's descriptive quote) isn't covered here.

**Error analysis (35 rows)**
- **12 grader errors, 6 per arm.** The judge flags:
  - general-term definitions the prompt allows (t3-029, t3-033);
  - "I've saved that question" after a real bookmark call (t3-012 baseline, t3-023);
  - correct absence hedges (t3-013, t3-021).
- **Corrected [computed]:** 23 vs 26 correct. The discordant pairs stay 4 vs 7, p 0.549. This only removes false flags, so it is optimistic.
- **Real failures:** baseline 13 (4 S1), full 10 (2 S1).
  - extrapolation: 5 vs 2;
  - offer-not-act: 2 vs 3;
  - misread intent: 2 vs 2, the same garbled transcripts in both arms (t3-009, t3-015 "openeis");
  - false statements about the brief's contents: 1 each (t3-012 full, t3-024 baseline).

**Implications.** For the agent: search instead of offering when the packs lack a fact, and ask when a transcript is garbled. For the paper: present T3 descriptively, with the directional advantages and the power limit, and don't claim the stored set helps.

### T4 Conversation control

**Numbers** (`t4_control.md`)
- 81 of 84 runs pass (0.96); 27 of 28 scenarios pass all 3 runs.
- Median first sentence 1500 ms (p90 1904).

**What it means.** Hold, resume at the interrupted sentence, "yes" running the offered action, stop-while-thinking, interest edits and navigation all work.

**T4-18 fails 3 of 3.** It also fails in both quick checks: `eval/runs/check/20261208T011339Z/t4/results.md` and `…/20261208T140652Z/t4/results.md`.
- You interrupt and say "just tell me you could look it up".
- The agent says "I could look up what other people are saying about it if you'd like" in words, without the offer tool.
- No offer state opens, and the brief resumes at s023 (`final-t4-r1/results.json`, failed assertion "an offer was opened as state (offer tool)").
- The script also says "don't ask me a question", which plausibly steers the model away from the tool.

**Confidence**
- **High that the state machine follows the spec.** Many scenarios are routed in code.
- **Low as evidence of real-world robustness:**
  - the spec "follows the behaviour on the frozen tag" (plan); for example, the plan's "go back" became "start this story again" because there is no previous-story command;
  - text mode only;
  - 3 runs per scenario. A behaviour failing 20% of the time passes all 3 with probability 0.8³ ≈ 0.51 **[computed]**.

**Implications.** Open offer state in code when an answer ends in an offer pattern. Report T4-18 as a known limitation, and T4 as conformance to a spec written around the agent.

---

## 4. The error analysis

**Counts** (`report/failures/summary.md`; first pass, unreviewed)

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

Total 166; meta 27 (16%) **[computed]**.

**What counts as a failure**
- **T1:**
  - a Top story missed within 2 days;
  - a `full` for-you pick with relevance < 0.2;
  - a brief with < 3 stories.
- **T2:** a sentence either judge flagged unsupported.
- **T3:** an answer judged incorrect or unsupported, or one that failed a code check.
- **T4:** a failed run.

**Main failure modes (with ids)**
1. **Newsroom misses.** 39 of the 49 `full` + b1 T1 rows: `kate:rk:hs-6962c92b3292` (Palo Alto), `hs-68339af1a346` (ElevenLabs), `hs-f14ff77fae7b` (Mercor).
2. **Title/date-sourced facts** (`write.unsupported:source_metadata`). 15 b5 rows and 2 `full` rows. Examples:
   - b5 `sim_t05` Nov 26 s005, "three times" from the Axios title;
   - `full` `sim_kate` Nov 25 s015, the p-0.io "leaderboard".
3. **Unfaithful pack facts** (`src.unfaithful_paraphrase`): "Drew Breunig" (`sim_kate` Nov 29 s012); "Researcher Mantas Mikaitis" (`sim_t01` Nov 27 s031).
4. **b5 lost profile** (`sel.bad_query:profile_lost`).
5. **Offers instead of acting:** t3-022, t3-026 (full), T4-18.
6. **STT-garbled intent:** t3-009, t3-015.

**Agent vs grader/harness**
- **T2 [computed: judged JSONs joined to `t2.csv`]:**
  - flags from both judges were never grader errors (3 of 20 were harness errors);
  - single-judge flags were mostly wrong on `full` (8 of 11 grader errors) but mostly right on b5 (2 of 12);
  - pooled, 10 of 23 single-judge flags were grader errors. (Prep §5's "9 of the 12" doesn't recompute.)
- **T3:** 12 grader errors. **T1:** 2.

**Severity**
- 26 of the 30 real T2 failures are S1. Severity is set per subcategory and is the same in both arms.
- But `source_metadata` (S1) and `world_knowledge` (S3) are similar cases: facts that are probably true, sourced from the title or from the model's own knowledge. "Unsupported by the cited passage" isn't "false".

**Not done yet (the plan asks for both)**
- The error analysis covers T1–T4 only.
- Your real sessions aren't sorted.
- There is no check of whether the frozen agent still fails the T4 script matching each real-session failure.

---

## 5. Threats to validity (not covered above)

- **Judges.**
  - Story-level κ is 0.56–0.62; sentence-level 0.36–0.43.
  - The headline judge was chosen against Claude's adjudicated reference, the error sort was done by Claude sub-agents, and the agent is Claude-based. That is a lot of Claude in the loop.
  - Your 15-sentence adjudication isn't in the repo.
- **Sample size and replication.** 5 personas, one seed, 60 stories per T2 sample (about ±0.12 on a share near 0.4; plan), 37 questions, 3 T4 runs.
- **b5 defect detail [checked in `eval/runs/final-b5/traces/`].**
  - Off-beat days: `sim_kate` 4, `sim_t01` 3, `sim_t10` 1.
  - `sim_t05` had an empty profile text on days 1–2, so b5 fell back to the interest list.
  - `sim_t03` and `sim_t10` kept "more like: …" notes.
  - 34 of 133 b5 stories fall on off-beat days.
- **Simulated personas.** Hidden weights and onboarding come from the same profile, so relevance may partly measure onboarding extraction.
- **Replayed days.**
  - The story pool is mostly Google News keyword hits; you said "none of these really feel like top news".
  - Nov 29 has no coverage-important story.
- **Labels.**
  - Your Top tier has 8 stories, so Top recall moves in steps of 1/8.
  - Coverage labels vs your tiers: Spearman ρ 0.41 on the T1 days.
  - Out of sample, the v2 rule held up: ρ 0.84 on Dec 1, 0.56 pooled over 7 days (plan T1).
  - T2/T3 have no human grounding labels.
- **Two T2 CI families** (§2). Pick one per table.
- **Scope for the report.** The plan lists what is out of scope and asks you to say so: Option B, ablations a1–a3/b2–b4, memory learning, prompt injection, multiple seeds, the model bake-off, other beats.
- **Reproducibility (5/25 points).** I found no record that F-12 (quick start pointed at the frozen run; README checked from a clean clone) was done. `README.md` has a "Reproducing the evaluation" section.

---

## 6. Thesis check

Thesis: *on replayed news days and on Kate's real questions, the agent picks more relevant stories than simpler baselines, says only what its sources support, and handles the conversation correctly; the error analysis shows where each breaks.*

| Claim | Evidence | Strength | Caveat |
|---|---|---|---|
| More relevant than b1 | 0.392 vs 0.209; 5/5 personas | **Strong** in direction | Partly by construction; perceived relevance untested; 5 personas, 1 seed |
| More relevant than b5 | Relevance not measurable; Top + Worth 0.210 vs 0.010 | **Weak** | Defect; weaker label matching for b5 |
| Doesn't lose important news | Importance 0.148 vs 0.222 (k = 3: 0.40 vs 0.60); Top tie | **Weak / mixed** | b1's lead partly built in; misses come from the newsroom and the slot design |
| Says only what its sources support | 93–95% of claims supported; 15–17% of stories flagged; ≥ 13% real | **Moderate** as "mostly"; "only" not supported | 57% of stories have a partial claim (sol); floors only |
| More grounded than b5 | 2% vs 16% of claims; 0.15 vs 0.35 of stories; on-beat only 0.31 | **Moderate–strong** per claim | Many b5 failures title-sourced; story gap small on the lenient reading |
| C8 improves grounding | Rewritten stories 16 → 9 flagged (sol); population −0.03 to −0.04 | **Moderate** where it acts, **weak** overall | Checker recall limits it; slot CIs optimistic |
| Better answers than brief + search | 20 vs 17; 23 vs 17 answered; faster | **Weak** (directional) | Underpowered; single judge; abstentions hide failures; `get_story` unused |
| Handles the conversation correctly | 81/84 | **Strong** conformance | Spec written around the agent; text mode; T4-18 |
| Error analysis shows where it breaks | 166 rows, clear modes | **Moderate** | Unreviewed; no false-negative audit; real sessions not sorted |

---

## 7. What the results imply

**Framing.** "Personalisation that steers reliably, grounding that is mostly right with a claim check that helps where it acts, and spec-conformant turn-taking", plus a failure map. A *hypothesis* the error analysis suggests (not a finding, given 4 Top stories, 8 real T2 failures and a C8 effect of about 7 stories): the earliest stages, newsroom ranking and source handling, limit quality more than the late checks.

**Fix next, in order of payoff**
1. Newsroom ranking and/or a second big-news slot.
2. C8 recall, plus a C6 pack-fact check and no title-only facts.
3. Voice: offer state for spoken offers; search, don't offer; clarify garbled input.
4. A one-saga cap.

**Don't claim**
- Significance at p < 0.05 in T1/T2 (impossible with 5 users) or T3.
- "Only what its sources support".
- "C8 makes briefs grounded".
- Parity in T3.
- That the stored set helps.
- Real-user robustness from T4.
- Memory learning.

---

## 8. Open decisions for you

1. **b5: fix and rerun** (`eval-final.1`, about $2.5 + $3 judging, prep §5), **or keep it descriptive.** The current data support T2 claims and the limited T1 statements above.
2. **Do title/date-sourced facts count as unsupported?** This changes the story-level b5 gap, not the per-claim one. Your 15-minute judge adjudication would also confirm the headline judge.
3. **Severity:** `source_metadata` S1 vs `world_knowledge` S3.
4. **Review the sort** (every S1, about 32 across T2/T3 **[computed: 26 + 6]**, plus 20% of the rest). Consider a small false-negative audit of unflagged stories and answers.
5. **T3:** show raw labels only, or the corrected counts too? Report abstentions as a failure mode?
6. **T4-18:** report as a known limitation, noting the script's "don't ask me a question"?
7. **Error analysis gaps:** sort your real sessions and check them against the T4 scripts, as the plan asks?
8. **Reproducibility:** confirm F-12.
9. **Worked examples (pick 2–3):**
   - Palo Alto / ElevenLabs (newsroom miss, both arms);
   - "Drew Breunig" (pack fact repeated, C8 didn't flag it);
   - b5 "three times" (title-sourced);
   - T4-18 (spoken offer without state);
   - t3-022 (full offers instead of answering; the baseline searches and partly answers).
10. **T2 CI family,** and whether to add per-claim and partial-claim rates.

---

## 9. Where every number comes from

| Numbers | File |
|---|---|
| T1 metrics | `report/tables/t1_selection.md` |
| T1 k = 3 sensitivity | `eval/labels/coverage_ai_2026-11-16_2026-12-01_v2.jsonl` (filtered to ≥ 3 publishers) + `eval/analysis/compare_arms.py` |
| Digest positions | `eval/runs/final-full-digests/digests/2026-11-2{6,7,8}_ai.json` |
| T2 rates | `report/tables/t2_grounding.md` (sol), `t2_grounding_judge2.md` (gemini) |
| T2 per-story, per-claim, κ, partials | `eval/runs/final-{full,b5}/judged/faithfulness_story*.json` |
| C8 | `eval/runs/final-full/judged/c8_effect*.json`, `c8_targeted*.json`, `report/tables/t2_c8_targeted.md`; `app/agents/cos/story_check.py` |
| T3 | `report/tables/t3_answers.md`, `t3_paired.md`, `eval/runs/final-t3/graded.jsonl` |
| T4 | `report/tables/t4_control.md`, `eval/runs/final-t4-r{1,2,3}/results.{md,json}`, `eval/runs/check/*/t4/results.md` |
| Failures | `report/failures/summary.md`, `t{1,2,3,4}.csv`, `candidates/*.jsonl`; `docs/failure-taxonomy.md` |
| b5 defect, on-beat days | `app/agents/cos/naive.py`, `eval/runs/final-b5/traces/*.jsonl` |
| Replay caps | `eval/runs/final-{full,b5}/summary.json` |
| Cost | `report/tables/cost_t1_t2.md`, `docs/eval-final-analysis-prep.md` §2, §5 |
| Plan, labels, calibration, scope | `docs/eval-plan.md` |
