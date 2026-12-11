# Final eval: analysis prep (working notes for the analysis session, not report text)

Run on tag `eval-final` (frozen paths unchanged; `scripts/check_freeze.sh eval-final voice` OK), 2026-12-08/09.
Tables: `report/tables/`. Per-run data: `eval/runs/final-*`. Everything is on branch
`claude/admiring-cerf-snmkf1`.

## 1. What ran, and what changed in the harness

| Step | Result |
|---|---|
| Quick check (rerun with working search) | OK, `eval/runs/check/20261208T140652Z/` |
| Arms full / b1 / b5 | 30 of 30 user-days each, 0 failed |
| T2 judges, 60 stories per arm × 3 samples × 2 judges | done |
| Checks, tables | OK (b5 short briefs listed as NOTE lines) |
| T3 (37 questions × 2 arms, sol judge) | 74 of 74 answered and graded, 0 failed |
| T4 (28 scenarios × 3 runs) | done |

Discarded first attempt: the first Tavily key was over its plan limit (1001/1000 credits). Every search
returned HTTP 432 while days still counted as ok. Kept for the record as `eval/runs/*-nosearch-1208`,
`ledgers-nosearch-1208/`, `logs-nosearch-1208/`. Not used in any table.

Harness changes (none to frozen paths; each has unit tests):
1. `scripts/eval_check.sh`: the T4 check expected 17 scenarios; the frozen set has 28 (T4-18..28).
2. `eval/analysis/check_run.py` + `scripts/eval_suite.sh`: fail when every live search in a run came back
   empty (dead search key).
3. `eval/analysis/judge_runs.py`: one judge client per run; reusing it across `asyncio.run` calls crashed
   with "Event loop is closed" on the second run.
4. `eval/analysis/check_run.py`: b5 (naive arm) briefs with < 3 stories are NOTE lines, not failures;
   a session the simulated listener cut short at its time budget after hearing a story passes.

## 2. Headline numbers (from the tables)

**T1 selection** (`t1_selection.md`; 5 users × 6 days; CI = cluster bootstrap over users)

| Metric | full | b1 | b5 |
|---|---|---|---|
| Relevance to hidden interests | 0.392 [0.279, 0.536] | 0.209 [0.136, 0.284] | 0.065 [0.022, 0.108] ⚠ |
| Importance recall, d=2 | 0.148 [0.104, 0.193] | 0.222 [0.222, 0.222] | 0.000 ⚠ |
| Kate's Top recall, d=2 | 0.500 [0.425, 0.575] | 0.500 | 0.000 ⚠ |
| Kate's Top + Worth recall, d=2 | 0.210 [0.176, 0.243] | 0.238 | 0.010 ⚠ |
| Topic entropy / 7 days (bits) | 2.393 | 2.168 | 0.000 ⚠ |
| Latent interests surfaced | 0.10 | 0.10 | 0.00 |
| Length within ±20% | 0.40 | 0.40 | 0.00 |

⚠ = b5 numbers affected by the measurement gap in §3a.

**T2 grounding**: stories with ≥ 1 unsupported claim (60 sampled stories each)

| Sample | gemini (headline) | sol (strict) |
|---|---|---|
| full, final | 0.150 [0.050, 0.284] | 0.167 [0.083, 0.267] |
| full, pre-C8 | 0.183 [0.100, 0.300] | 0.200 [0.100, 0.300] |
| b5 | 0.346 [0.278, 0.426] | 0.350 [0.233, 0.467] |
| C8 effect, paired (final − pre) | −0.033 [−0.100, 0.033] | −0.033 [−0.083, 0.000] |

- Supported-claim share (gemini): full 0.941, pre-C8 0.929, b5 0.658.
- C8 on the full arm (all 176 stories): 138 kept, 21 repaired, 15 lengthened, 2 dropped. In the 60-story
  sample: 0 dropped, 0 replaced.
- Inter-judge agreement, story-level "any unsupported" (computed here, not in a table):

  | Sample | Agreement | κ | Stories flagged (sol / gemini / both) |
  |---|---|---|---|
  | full final | 0.88 | 0.56 | 10 / 9 / 6 |
  | full pre-C8 | 0.88 | 0.62 | 12 / 11 / 8 |
  | b5 | 0.82 | 0.59 | 21 / 20 / 15 |

**T3 spoken answers** (`t3_answers.md`; n = 37 per arm; judge sol)

| | voice_baseline | voice_full |
|---|---|---|
| Correct and supported | 17 | 20 |
| Unsupported | 14 | 10 |
| Incorrect | 3 | 3 |
| Abstained | 3 | 4 |
| Grounded rate of answers | 0.50 | 0.61 |
| Deflections | 0 | 0 |
| Offered search without calling it | 2 | 3 |
| Claimed an action without the tool (unbacked) | 1 | 1 |
| quick_search calls | 25 | 17 |
| Median first sentence (ms) | 1112 | 1170 |

**T4 conversation control** (`t4_control.md`): 81 of 84 scenario-runs pass (0.96). 27 of 28 scenarios
pass all 3 runs. T4-18 ("an offer phrased as a statement holds the brief") fails 3 of 3; it also failed
in both quick checks, so it's deterministic. Median first sentence 1500 ms (p90 1904).

**Spend**

| Item | USD |
|---|---|
| Valid run: arms + digests | 8.16 |
| Valid run: T2 judges | 4.46 |
| Valid run: T3 + T4 | 1.16 |
| **Valid run total** | **13.78** |
| Discarded no-search stage 2 | 6.70 |
| Two quick checks | 0.97 |
| **All in** | **≈ 21.45** |

Tavily (second key): about 680 searches in the arms, plus 42 quick_search calls in T3, plus T4 and the quick check.

## 3. Things to decide or caveat before writing

a. **b5's T1 numbers can't be read as-is (measurement gap, not agent behaviour).** b5 stories have no
   digest entry and its candidates record `urls: []` and no scores. So in `compare_arms` / `from_run`:
   - importance and Kate-label recall can't map b5 stories to label ids (URL overlap), so they come out
     ≈ 0;
   - topic entropy is 0 (no subtopics);
   - relevance loses its subtopic term, leaving only entity/keyword matches.

   Fixable in part, regrade only (free, non-frozen): b5's source packs do carry passage URLs, so
   `label_map_from_urls` could use pack URLs when a candidate has none. Subtopics would need a
   classifier on b5 headlines (new LLM calls or a keyword map). Options:
   - fix recall from pack URLs and report entropy/relevance for b5 as not measurable; or
   - add the classifier; or
   - drop b5 from T1 and keep it for T2 only.
b. **b5 empty briefs**: 4 of 30 (13%) have no stories (3 on Nov 26), and 2 more have 2 stories. Searches
   those days weren't thinner (~2.2 hits/query). Likely the final structured output failed; the reason
   isn't persisted. Count as baseline failures.
c. **b1 CIs of width 0**: b1 isn't personalised, so all users get the same brief (one story list per
   day, two on Nov 25). The bootstrap resamples users, so it shows no spread. The CIs cover user
   variation only, not day-to-day sampling.
d. **p-values bottom out at 0.062** with 5 users: the user-level sign-flip test's minimum is 2/32. No
   difference can reach p < 0.05; lean on the paired Δ CIs.
e. **Cost per user-day row**: the ledger has no user id, so it's the arm total ÷ 30 (hence the
   zero-width CIs). It excludes the shared digests ($0.63, about $0.02 per user-day). The plan's
   12-04 estimates were full $0.12 / b1 $0.10 / b5 $0.18; measured is full 0.080 / b1 0.083 / b5 0.083.
f. **full vs b1 importance recall**: b1 is higher (0.222 vs 0.148; Δ +0.074 [0.030, 0.119]). The plan
   anticipated a small or no gap against b1. Personalisation trades some hindsight-importance for
   relevance (+0.18 relevance).
g. **C8 effect is small**: −0.033 on "any unsupported" under both judges, with CIs touching or crossing
   0. Most C8 repairs happen on stories outside the sample, or fix claims the judges also accept.
h. **Search realism**: the harness drops hits after the sim date and undated hits (full: 351 undated, 55
   later of ~1,230). The T1 caveat already documented still applies: the story pool is mostly Google
   News keyword hits.
i. **T3**: only one judge (sol), per the plan's calibration (κ 0.70). The gap is 3 more
   correct-and-supported answers and 4 fewer unsupported, out of 37 each. Worth a paired per-question
   look (`eval/runs/final-t3/graded.jsonl`) before claiming a difference.
j. **T4-18**: a consistent failure. The offer was opened as state but the brief resumed. Decide whether
   to report it as a known limitation.

## 4. Files

- Tables: `report/tables/{t1_selection,t2_grounding,t2_grounding_judge2,cost_t1_t2,t3_answers,t4_control}.md`
- C8 paired: `eval/runs/final-full/judged/c8_effect*.json`
- T2 per-story grades: `eval/runs/final-{full,b5}/judged/faithfulness_story*.json`
- T3 per answer: `eval/runs/final-t3/results.csv`, `graded.jsonl`
- T4 per scenario: `eval/runs/final-t4-r{1,2,3}/results.md`
- Logs: `eval/runs/logs/`, `eval/runs/logs-stage{2,3}.txt`

## 5. Update 2026-12-11 (supersedes parts of §2–3 above)

New tables and files: `report/tables/t2_c8_targeted.md`, `report/tables/t3_paired.md`,
`report/tables/t1_selection.md` (regenerated with b5 rescoped), `report/failures/` (error analysis first
pass, `summary.md` for counts), taxonomy v1.1 change log in `docs/failure-taxonomy.md`.

- **T1 rescope (replaces §3a).** b5's relevance, coverage-label importance recall and topic entropy are
  shown as "not measurable". Its stories carry no subtopics and no candidate URLs, and they come from
  open web search rather than the newsroom pool the labels are defined on. b5's Kate-label recall stays
  (URL, then coverage-label story, then headline match). It is 0 for Top stories, and that's real: with
  pack URLs and headlines checked, b5 still briefs none of them.
- **b5 baseline defect (new; frozen code, not patched).** `app/agents/cos/naive.py:profile_text` uses
  `memory.profile_text` when it's non-empty. After day 1 that field holds only session notes (e.g.
  sim_kate: "- bookmark: 0a3be5…"), so b5's model never sees the interest list. On 8 of 30 user-days b5
  briefed no AI stories at all (world/humanitarian news; one brief says "Your profile gave me little to go
  on"). 34 of 133 b5 stories fall on those days. So b5 understates a naive baseline. It affects T1
  (selection) much more than T2 (grounding is judged per story, whatever the topic). A fix needs a new tag
  (eval-final.1) and a b5 rerun (~$2.5 + ~$3 T2 judging): Kate's call, not taken.
- **C8, measured properly (replaces §3g).** All 176 slots that entered C8: 138 unchanged (byte-identical,
  Δ = 0), 36 changed (21 repaired, 15 lengthened), 2 dropped. Among the 36 changed, stories with ≥ 1
  unsupported claim:

  | Judge | Before → after | Conditional Δ | Population Δ (all 174 spoken) |
  |---|---|---|---|
  | sol | 0.44 → 0.25 | −0.19 [−0.33, −0.06] | −0.040 [−0.075, −0.006] |
  | gemini | 0.36 → 0.22 | −0.14 [−0.28, 0.00] | −0.029 [−0.057, 0.000] |

  Both dropped drafts had an unsupported claim (both judges). Cost $2.02.
- **T3 paired (refines §3i).** 37 questions:
  - correct and supported: both 13, baseline only 4, full only 7, McNemar p = 0.55;
  - unsupported: both 7, baseline only 7, full only 3, p = 0.34.

  Not a significant difference at this n.
- **T3 judge undercounts correct answers (new).** The first-pass sort finds 12 of 35 flagged T3 answers
  (6 per arm) are grader errors. Mostly the `qa` judge marks plain-language definitions of general terms
  unsupported, though the voice prompt allows them (`app/agents/voice/prompts/voice.turn.md:110`); also
  "I've saved that question" after a real `bookmark_question` call. Spot-checked: t3-029, t3-023.
- **T2 judge reliability (new).** In the first-pass sort, 10 of 43 flagged sentences are grader errors
  (5 each judge); 9 of the 12 single-judge full-arm flags are. Real full-arm failures: 8 sentences
  (6 `write`, 2 `src` pack facts, none from the shared story notes). Real b5 failures: mostly
  `write.unsupported:source_metadata`, where facts come from the cited page's title or date that its
  passage lacks (spot-checked: "backing such curbs three times").
- **T1 errors (new).** full and b1 miss the same four of your eight in-window Top stories:
  - Palo Alto was never in the digest;
  - SpaceX, ElevenLabs and Mercor were at digest ranks 6, 14–15 and 19.

  So they're newsroom-ranking misses, not personalisation. full's other miss is one user on the
  chip-curbs story (digest rank 2).
- **Spend so far:** valid run $13.78 + C8 targeted $2.02 = $15.80; all in ≈ $23.47.

## 6. Corrections (2026-12-11, found by the fresh synthesis read)

- §3j T4-18 is wrong: no offer state was opened. The model spoke the offer in words without the offer
  tool, so the brief resumed over it (`report/failures/t4.csv`, `eval/runs/final-t4-r*/results.json`).
- §2 T2 table mixes estimators: its gemini column comes from the user-cluster tables, but its sol column
  comes from the story-bootstrap JSONs. Use the tables. Sol from `report/tables/t2_grounding.md`: full
  0.167 [0.017, 0.317], b5 0.340.
- §5 b5 defect: "after day 1" is imprecise. The damage falls mainly on sim_kate and sim_t01 (profile_text
  = bookmark ids only). sim_t05's profile_text was empty (falls back to the interest list), and sim_t03
  and sim_t10 kept some interest signal ("more like" lines).
