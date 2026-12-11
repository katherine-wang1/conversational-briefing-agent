# Error analysis: first-pass failure counts (eval-final)

Generated from `report/failures/t{1,2,3,4}.csv` (one row per failure; one primary category = earliest stage at fault; rules in `docs/failure-taxonomy.md`). First pass by Claude (T1, T4 by code and reading; T2, T3 by two fresh sub-agents), **not yet reviewed by Kate** (the process: she reviews every S1 and a random 20% of the rest). Candidates and evidence: `report/failures/candidates/`. Up to 30 failures per arm and kind (T1 b5 misses sampled 30 of 40).

What each task counts as a failure: T1 a Kate Top story missed by a user's briefs within 2 days, a full-arm for-you pick with relevance < 0.2, or a brief with < 3 stories; T2 a spoken sentence either judge labelled unsupported (full final, b5); T3 an answer judged incorrect/unsupported or failing a code check; T4 a failed scenario run.

## T1 (85 rows)

| run | subcategory | S1 | S2 | S3 | total |
|---|---|---|---|---|---|
| `final-b1` | `news.missed:ranked_low` | 0 | 15 | 0 | 15 |
| `final-b1` | `news.missed:not_in_digest` | 0 | 5 | 0 | 5 |
| `final-b5` | `sel.missed_relevant` | 0 | 17 | 0 | 17 |
| `final-b5` | `sel.bad_query:profile_lost` | 0 | 13 | 0 | 13 |
| `final-b5` | `write.length_shortfall` | 0 | 6 | 0 | 6 |
| `final-full` | `news.missed:ranked_low` | 0 | 14 | 0 | 14 |
| `final-full` | `sel.irrelevant_pick` | 0 | 2 | 5 | 7 |
| `final-full` | `news.missed:not_in_digest` | 0 | 5 | 0 | 5 |
| `final-full` | `meta.grader_error` | 0 | 0 | 2 | 2 |
| `final-full` | `sel.missed_relevant` | 0 | 1 | 0 | 1 |

## T2 (43 rows)

| run | subcategory | S1 | S2 | S3 | total |
|---|---|---|---|---|---|
| `final-b5` | `write.unsupported:source_metadata` | 15 | 0 | 0 | 15 |
| `final-b5` | `write.unsupported:wrong_citation` | 3 | 0 | 0 | 3 |
| `final-b5` | `meta.harness` | 0 | 0 | 3 | 3 |
| `final-b5` | `meta.grader_error` | 0 | 0 | 2 | 2 |
| `final-b5` | `write.unsupported:attribution` | 2 | 0 | 0 | 2 |
| `final-b5` | `src.no_text` | 1 | 0 | 0 | 1 |
| `final-b5` | `write.unsupported:world_knowledge` | 0 | 0 | 1 | 1 |
| `final-full` | `meta.grader_error` | 0 | 0 | 8 | 8 |
| `final-full` | `write.unsupported:source_metadata` | 2 | 0 | 0 | 2 |
| `final-full` | `write.unsupported:extrapolation` | 1 | 0 | 1 | 2 |
| `final-full` | `src.unfaithful_paraphrase` | 2 | 0 | 0 | 2 |
| `final-full` | `write.unsupported:world_knowledge` | 0 | 0 | 2 | 2 |

## T3 (35 rows)

| run | subcategory | S1 | S2 | S3 | total |
|---|---|---|---|---|---|
| `final-t3/voice_baseline` | `meta.grader_error` | 0 | 0 | 6 | 6 |
| `final-t3/voice_baseline` | `voice.ungrounded_answer:extrapolation` | 3 | 0 | 2 | 5 |
| `final-t3/voice_baseline` | `voice.offer_not_act` | 0 | 0 | 2 | 2 |
| `final-t3/voice_baseline` | `voice.misread_intent` | 0 | 2 | 0 | 2 |
| `final-t3/voice_baseline` | `voice.ungrounded_answer:attribution` | 0 | 0 | 2 | 2 |
| `final-t3/voice_baseline` | `voice.ungrounded_answer:brief_contents` | 1 | 0 | 0 | 1 |
| `final-t3/voice_baseline` | `voice.ungrounded_answer:background_knowledge` | 0 | 0 | 1 | 1 |
| `final-t3/voice_full` | `meta.grader_error` | 0 | 0 | 6 | 6 |
| `final-t3/voice_full` | `voice.offer_not_act` | 0 | 2 | 1 | 3 |
| `final-t3/voice_full` | `voice.misread_intent` | 0 | 1 | 1 | 2 |
| `final-t3/voice_full` | `voice.ungrounded_answer:extrapolation` | 1 | 0 | 1 | 2 |
| `final-t3/voice_full` | `voice.ungrounded_answer:background_knowledge` | 0 | 0 | 1 | 1 |
| `final-t3/voice_full` | `voice.ungrounded_answer:brief_contents` | 1 | 0 | 0 | 1 |
| `final-t3/voice_full` | `voice.ungrounded_answer:attribution` | 0 | 0 | 1 | 1 |

## T4 (3 rows)

| run | subcategory | S1 | S2 | S3 | total |
|---|---|---|---|---|---|
| `final-t4-r1` | `voice.untracked_offer` | 0 | 1 | 0 | 1 |
| `final-t4-r2` | `voice.untracked_offer` | 0 | 1 | 0 | 1 |
| `final-t4-r3` | `voice.untracked_offer` | 0 | 1 | 0 | 1 |

## Stage totals (all tasks; `meta` = not the agent's failure)

| task | run | news | src | sel | write | voice | meta | total |
|---|---|---|---|---|---|---|---|---|
| T1 | `final-b1` | 20 | 0 | 0 | 0 | 0 | 0 | 20 |
| T1 | `final-b5` | 0 | 0 | 30 | 6 | 0 | 0 | 36 |
| T1 | `final-full` | 19 | 0 | 8 | 0 | 0 | 2 | 29 |
| T2 | `final-b5` | 0 | 1 | 0 | 21 | 0 | 5 | 27 |
| T2 | `final-full` | 0 | 2 | 0 | 6 | 0 | 8 | 16 |
| T3 | `final-t3/voice_baseline` | 0 | 0 | 0 | 0 | 13 | 6 | 19 |
| T3 | `final-t3/voice_full` | 0 | 0 | 0 | 0 | 10 | 6 | 16 |
| T4 | `final-t4-r1` | 0 | 0 | 0 | 0 | 1 | 0 | 1 |
| T4 | `final-t4-r2` | 0 | 0 | 0 | 0 | 1 | 0 | 1 |
| T4 | `final-t4-r3` | 0 | 0 | 0 | 0 | 1 | 0 | 1 |
