# Review of `docs/eval-final-overview.md`

Independent check, 2026-12-11. Every number was traced to `report/tables/*.md`, `report/failures/*`, `eval/runs/final-{full,b5}/judged/*.json`, `eval/runs/final-t3/graded.jsonl`, `eval/runs/final-t4-r*/results.{md,json}`, the b5 and full traces, the digests and `docs/eval-plan.md`. All [computed] values were recomputed from the raw files.

## Verdict

The numbers are reliable. I checked about 300 number instances (about 190 distinct values), and almost all match their sources. The T2 per-claim counts, the κ values, the C8 breakdown, the story mapping of the error analysis and the T3 grader-corrected McNemar all recompute exactly. The errors are concentrated in three places: the T1 "your Top stories" story, some figures derived from the error analysis, and a misquote of the plan. Kate can plan from this document. Before she relies on the interpretation, she should fix the items below. The two most important are the b5 "gap shrinks to almost nothing" reading and T3 "near-parity", both of which go further than the data allow.

## Errors to fix

1. **§1 item 2; §3 T1 "Your Top stories"; §7 item 1.** The document says "each briefs 4 of your 8", "the misses are the same four stories in both arms" and they "account for all of `full`'s and b1's Top misses".
   - **Problem.** That holds only when pooled (20 of 40 Top-story user pairs missed per arm). Per user, `full` differs from b1:
     - `sim_t03` got SpaceX in `full` (5 of 8);
     - `sim_t10` missed the chip-curbs story, which sat at digest rank 2 (3 of 8). This is the `sel.missed_relevant` row the document itself lists in §3.
   - So 19 of `full`'s 20 misses are newsroom misses and 1 is a personalisation miss, offset by one personalisation gain. That is why `full`'s CI is [0.425, 0.575] while b1's has width 0.
   - **Fix.** "Pooled, both arms brief 20 of 40 (user, Top story) pairs. 19 of `full`'s 20 misses are the same newsroom misses as b1's. Personalisation gained one (SpaceX for `sim_t03`) and lost one (chip curbs for `sim_t10`)."
   - **Source.** `report/failures/t1.csv` (no `full` SpaceX row for `sim_t03`; the `sim_t10` `sel.missed_relevant` row). The prep doc §5 has the same error.

2. **§3 T1 "Importance recall".** The document says "the plan anticipated 'a small or no gap against b1'".
   - **Problem.** This is a misquote and a misattribution. The plan says "A gap against `b5_naive` should show; a small gap against `b1` may not". That refers to `full` beating b1. It did not anticipate b1 beating `full` on importance.
   - **Fix.** Drop the appeal to the plan, or say "the plan expected only a small advantage over b1; on importance recall b1 is ahead".
   - **Source.** `docs/eval-plan.md` §Statistics.

3. **§1 item 5.** The document says "15 of b5's 21 real failures state a fact found in the cited page's title or date".
   - **Problem.** It mixes units. There are 22 real failing b5 sentences, 15 of them `source_metadata`, spread over 21 failing stories, and the 15 sentences fall in 14 of those stories.
   - **Fix.** "15 of b5's 22 real failing sentences (14 of 21 failing stories)."
   - **Source.** `report/failures/t2.csv`; the sentence-to-story mapping comes from the `judged/faithfulness_story*.json` claim sids.

4. **§1 item 5.** The document says "Discount those (and one world-knowledge row) and the story counts are 4 vs 6 of 60".
   - **Problem.** Getting `full` to 4 also requires discounting `full`'s two `world_knowledge` rows (stories `u:4315c8b45b74` and `u:6269073a0729`). Discounting only the title/date rows gives `full` 6 and b5 7.
   - **Fix.** "...and the three world-knowledge rows (2 `full`, 1 b5)". §3 "Sensitivity" already states the rule correctly.

5. **§4 "Agent failure vs grader or harness error".** The document says "Of the 12 single-judge flags on `full`, 9 are grader errors… When the two judges disagree, the flag is usually wrong".
   - **Problem.** Recomputed for `full`: 16 flagged sentences, 5 flagged by both judges (0 grader errors) and 11 by one judge (8 grader errors). For b5 the pattern does not hold: 12 single-judge flags, only 2 grader errors. Pooled, 10 of 23 single-judge flags are grader errors.
   - **Fix.** "On `full`, 8 of 11 single-judge flags were grader errors; on b5, 2 of 12. Flags from both judges were never grader errors (3 of 20 were harness errors)."
   - **Source.** The judged JSONs (sentences labelled unsupported) joined to `t2.csv`. The prep doc §5 "9 of the 12" is wrong.

6. **§4 "Severity choices worth a look".** The document says "Almost all T2 rows are S1" and "`full`'s two `world_knowledge` rows are S3, while b5's similar title-sourced facts are S1".
   - **Problem.** Only 26 of 43 T2 rows are S1 (26 of the 30 real failures). Severity is set per subcategory, consistently across arms: `source_metadata` is S1 in both arms, and b5's `world_knowledge` row is S3 too.
   - **Fix.** "26 of 30 real T2 failures are S1. `source_metadata` (S1) and `world_knowledge` (S3) are similar title- or knowledge-sourced facts with different severities."
   - **Source.** `report/failures/summary.md`.

7. **§1 item 3.** The document says "after the first day the field holds only session notes. As a result: … 4 more user-days produced empty briefs".
   - **Problem.**
     - "After the first day" was superseded by prep §6, and the document's own §5 gives the nuance: only `sim_kate` and `sim_t01` lost the profile fully.
     - The cause of the empty briefs is not persisted (`t1.csv`: "cause not persisted"). 3 of the 4 fall on Nov 26, including `sim_t03`, whose notes still carried interest signal. That looks like a day-specific failure of the model's output, not the defect.
   - **Fix.** "8 user-days briefed off-beat news because of the profile defect; separately, 4 briefs came out empty (cause unknown, 3 on Nov 26)."
   - **Source.** `eval/runs/final-b5/traces/*.jsonl` (`snapshot.profile_text` and brief stories per day).

8. **§2 "The agent".** The document says "the writer rewrites it once and C8 re-checks it".
   - **Problem.** `app/agents/cos/story_check.py` sets `MAX_REPAIRS = 2` ("rewrites per story before it is dropped", used in the loop at l.361), but the module docstring says one rewrite.
   - **Fix.** Check the frozen code and state "up to two rewrites" if that is what runs.

9. **§3 T1 "What it means".** The document says "Latent interests and length… the CI [0, 0.8] shows these are per-user 0/1 outcomes".
   - **Problem.** Only the length CI is [0, 0.8]. The latent-interests CI is [0, 0.300], and its 0.100 is a share, not a 0/1 outcome.
   - **Source.** `t1_selection.md`.

10. **§1 item 2 and §3 T1; §7 item 1.** The document says "digest ranks 6, 14–15 and 19".
    - **Problem.** These ranks are 0-based. SpaceX is the 7th entry of the Nov 26 digest (20th on Nov 27), ElevenLabs the 15th–16th and Mercor the 20th. Chip curbs at "rank 2" is the 3rd entry. `t1.csv` itself shows SpaceX as "rank ?".
    - **Fix.** Say "7th of 30", and so on, or state that the ranks are 0-based. This matters because the brief has 6 slots.
    - **Source.** `eval/runs/final-full-digests/digests/2026-11-2{6,7,8}_ai.json`.

11. **§3 T3 "What it means".** The document says "`full` searches less… and offers more".
    - **Problem.** Total offers are equal: `offered_search_without_call` is 3 vs 2, but the baseline also has `offered_via_tool` 1, and `deflected_with_offer` is 2 vs 2.
    - **Fix.** "Searches less, offers about as often."
    - **Source.** `t3_answers.md`.

12. **§3 T3.** The document says "`full` costs about twice as much".
    - **Problem.** The ratio is 0.0695 / 0.0388 = 1.8×.
    - **Fix.** Write "1.8×".

13. **§3 T3 and §8 item 7.** The document says "t3-022 (where the baseline searched and answered)" and "the baseline answers".
    - **Problem.** The baseline's t3-022 was judged *unsupported*. The error analysis says it "partly answered" and misattributed the valuation (`voice.ungrounded_answer:attribution`). `full`'s t3-022 was judged *abstained*.
    - **Fix.** "The baseline searched and partly answered (with a misattribution)."
    - **Source.** `t3.csv`, `graded.jsonl`.

14. **§1 item 4 and §6.** The document says "Supported-claim share 0.94 / 0.93" and "94% of claims supported".
    - **Problem.** These are means of per-story shares. The pooled claim-level shares are 0.948 (gemini, 474 of 500) and 0.934 (sol, 669 of 716).
    - **Fix.** Label them "mean per-story share", or use the claim-level values.

15. **§2 "Arms".** The document says b1 gives "Every user the same brief".
    - **Problem.** It is one story list per day, except Nov 25, which had two (prep §3c).

## Interpretation concerns

1. **"The gap shrinks to almost nothing" (§1 item 5, §3 T2 Sensitivity, §8 item 2: "moves b5's gap from large to small").**
   - **The concern.** This uses the per-story metric that the document itself says "understates b5's per-claim gap", since b5 stories have about 3 claims and `full`'s 8–12.
   - **What the data show.** On the lenient reading, `full` keeps 4 real sentences over 500–716 claims (about 0.6–0.8%), and b5 keeps 6 over 161–229 (about 2.6–3.7%). That is still a gap of about 4×.
   - **Severity.** Only b5 has wrong citations (Kherson cited to a Yemen snippet) and a possibly fabricated source (ChinaTalk).
   - **Not a defect artefact.** Restricted to b5's on-beat user-days, b5 is still 13 of 42 stories (0.31) under both judges, against 0.15–0.17 for `full`.
   - **Suggested idea.** "Treating title facts as supported narrows the story-level gap to 4 vs 6 of 60, too few to compare. Per claim, b5 still carries several times more unsupported content, and all the citation errors."

2. **Headline numbers built on an unreviewed, one-directional correction (§1 items 4 and 7: "8 of 60 (13%)", "26 vs 23").**
   - **The concern.** The first-pass sort only removes judge false positives. Nobody audited false negatives, in T2 or T3. The sort was done by Claude sub-agents on a Claude-built agent, and the T2 headline judge was chosen against a Claude-adjudicated reference.
   - **Consequence.** The corrected rates are a lower bound on failures, not an estimate.
   - **Suggested idea.** "After removing flags that a first-pass review (not yet reviewed by you) judged to be grader errors, about 8 of 60 stories carry a real unsupported sentence. Missed problems weren't checked, so treat this as a floor."

3. **T3 "near-parity [is] meaningful" (§5); "isn't clearly better" (§1 item 7).**
   - **Power.** With 11 discordant questions, an exact McNemar test reaches p < 0.05 only at a 10:1 split or more. This is absence of evidence, not parity.
   - **Abstentions hide failures.** The judge's labels reward not answering. `full`'s offer-instead-of-answer turns t3-022 and t3-026 are labelled *abstained*, which is excluded from the grounded rate (0.61 vs 0.50).
   - **Stronger readings the document misses.**
     - `answered` is 23 vs 17.
     - Mean wall time is 3.73 s vs 4.84 s, with fewer searches (17 vs 25).
     - `full` is directionally better on both correct (+3) and unsupported (−4).
   - **Suggested idea.** "T3 can't detect differences smaller than about a quarter of the questions. Directionally, `full` answers more fully, faster and with fewer searches. Its main failure is offering instead of answering, which the judge scores as abstention."

4. **Relevance as "the cleanest win" / "Strong" (§1 item 1, §6).**
   - **Beyond onboarding leakage.** The grader scores newsroom subtopic and entity matches against the hidden weights. `full`'s scorer ranks by subtopic and entity overlap with the memory interests (`app/agents/cos/score.py`), which come from onboarding. b1 has no interest signal at all, so any arm that uses the profile would win.
   - **Uncertainty.** There are only 5 personas and one seed.
   - **Suggested idea.** "The selector reliably steers toward the stated interests (all 5 personas, Δ +0.18). Whether that is the relevance a listener perceives is untested."

5. **The importance-recall "trade-off" (§1 item 2, §3 T1).**
   - **The concern.** b1 is the top of the digest by newsroom importance, and digest entries carry `features.n_independent_domains`. That is close to the coverage-label rule (≥ 2 independent publishers). b1's lead is therefore partly built in.
   - **The size.** The gap is about 2 stories (4 vs 6 of 27), with p 0.124.
   - **Suggested idea.** "`full` briefs about 2 fewer of the 27 widely covered stories than a baseline that ranks by coverage, as you'd expect when 4 of 6 slots go to interests."

6. **"The recall ceiling is set by the newsroom, not by personalisation" (§3 T1, §7 "what to fix next" 1).**
   - **The concern.** The missed stories sit 7th–20th in the digest or outside it. `full` has one big-news slot, so its slot design is as binding as the ranking. b1 (6 top slots) shows that ranking matters, but not that it is the only fix.
   - **Suggested idea.** "Neither arm reaches stories below the digest's top 6. Ranking and the one-big-news-slot design both limit Top recall. Kate's Top tier is 8 stories on thin replay days."

7. **"Don't claim anything about b5 selection" (§3 T1, §7) is too pessimistic.**
   - **What the data allow.** b5's Top + Worth recall is measurable: 0.010 vs 0.210, Δ −0.200 [−0.233, −0.167], p 0.062, with all 5 users pointing the same way.
   - **Unaffected personas.** Top recall is 0 even for `sim_t03` and `sim_t05`, whose profiles reached the model.
   - **Caveat.** b5's stories are matched to your labels by pack URL and then headline, a weaker match than the URL match used for the other arms.
   - **Suggested idea.** "Even on the two personas whose profile reached it, the single-call baseline briefed none of your Top stories (descriptive, n = 2)."

8. **"When the two judges disagree, the flag is usually wrong" (§4).**
   - **The concern.** This holds for `full` only (item 5 above).
   - **Suggested idea.** "Flags from both judges were always real or harness issues; single-judge flags were mostly wrong on `full` but mostly right on b5."

9. **The C8 framing (§1 item 6, §3 T2).**
   - **Unclear wording.** "C8 fixes about half the problems it finds" mixes C8's flags with the judges' flags.
   - **CIs are optimistic.** The slot bootstrap ignores clustering within users and days, so "the sol CI excludes 0" overstates certainty.
   - **Stronger support the document misses.** All 8 real residual `full` failures are in stories C8 kept (6) or only lengthened (2), none in repaired ones. In the random sample, the flags left on repaired stories are all grader errors.
   - **Suggested idea, in counts.** "Of 36 rewritten stories, judge-flagged ones fell 16 → 9 (sol) and 13 → 8 (gemini). Every real residual failure was in a story C8 passed."

10. **T4 "Strong within spec" (§6).**
    - **The concern.** The plan says the spec "follows the behaviour on the frozen tag". The plan's "go back" became "start this story again" (T4-17: "there is no 'previous story'"), and several scenarios are routed in code.
    - **Suggested idea.** "Conformance to a spec written around the agent."

11. **"Pipeline's earliest stage matters more than late checks" (§7).**
    - **The concern.** This rests on 4 Top stories, 8 real T2 failures and an effect of about 7 stories.
    - **Suggested idea.** Present it as a hypothesis the error analysis suggests, not a finding.

## Missing

- **Partly supported claims.** Under sol, 57% of `full` stories have at least one claim that isn't fully supported (`any_not_supported` 0.567; gemini 0.30), and C8 doesn't move this (Δ 0.000 sol, −0.017 gemini). "Mostly grounded" should say so. Partly supported claims per story under sol: `full` 0.567, b5 0.577, though b5's stories are about 3× shorter.
- **A stronger C8 result on the random sample.** Unsupported claims per story under sol fell 0.317 → 0.217, Δ 0.100 [0.017, 0.183] (`t2_grounding.md`). The targeted conditional Δ is −0.306 [−0.556, −0.056] claims per story.
- **The k = 3 sensitivity row.** The plan says to report importance recall at k = 3; it is in neither the T1 table nor the document.
- **Plan scope gaps.**
  - The plan's error analysis includes Kate's real sessions and a check of whether the frozen agent still fails the matching T4 script. Neither was done (`summary.md` covers T1–T4 only).
  - The plan's out-of-scope list (Option B, ablations, prompt injection and so on) should be stated in the report.
- **A single seed.** Every T1 and T2 arm ran once (seed 1). The user-cluster CIs don't include the agent's run-to-run randomness, and T4's 3 runs are the only replication in the evaluation.
- **T3 code checks as a result.**
  - Deflections are 0 in both arms.
  - Both "claimed an action without the tool" flags are false positives: `full` t3-023 is a grader/code error, and for baseline t3-024 the "saved" flag refers to a real bookmark.
  - So the code checks found no real unbacked action claims.
- **Latency.** The T3 p90 time to first content is 6.4–6.8 s, the tail when a search runs. The plan's live-log latency isn't covered.
- **The b5 T2 sample.** 18 of b5's 60 judged stories come from off-beat days, and the on-beat-only rate is 13 of 42 (interpretation concern 1).
- **Label validity.** The document cites only ρ 0.41. It could add the Dec 1 out-of-sample check (ρ 0.84; pooled over 7 days 0.56; plan T1), which supports the v2 labels.
- **Cost.**
  - The per-user-day costs leave out the shared digest (about $0.02 per user-day), which `full` and b1 use and b5 doesn't. All in, b5 is the cheapest arm.
  - Measured costs were well under the plan's estimates (`full` $0.08 vs $0.12).
- **Search realism.** 351 of about 1,229 search hits (29%) were dropped as undated for `full`. Say whether b5's search was capped the same way.
- **Reproducibility (5 of 25 grading points).** The quick-start and README check (F-12) aren't mentioned.

## Minor

- Say once that Δ means arm − `full`. "Δ −0.184" next to "`full` 0.392 vs b1 0.209" reads backwards.
- §3 T2: "40–50%" of repairs on unflagged drafts is 38–48% (8 of 21 and 10 of 21).
- The T1 table leaves out some p-values and CIs that would help: b1 Top p 1.000; Top + Worth p 0.386; b5 Top Δ CI [−0.575, −0.425].
- "Plus 2 drops" counts drops as a benefit. The reserves that replaced them weren't compared with the dropped drafts.
- §3 T4: "plus both quick checks" rests only on prep §2. Name the check-run directories.
- §5 "Two CI families": the story bootstrap for sol `full`, [0.083, 0.267], is *narrower* than the 5-cluster interval, which is worth a line next to "5-cluster CIs are too narrow".
