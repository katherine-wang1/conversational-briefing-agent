# Human labels: L-story and L-answer (Kate)

Batches that validate the two LLM judges (`docs/eval-plan.md` § Human labels):

| File | Items | Unit Kate labels | Judge it validates |
|---|---|---|---|
| `items_story.jsonl` | 30 stories (140 sentences) | each sentence | `faithfulness_story` (T2) |
| `items_answer.jsonl` | 15 voice answers | each answer | `qa` (T3) |

Labelling page: claude.ai artifact "Grounding labels" (slug `e5bd1f34-a83f-49e0-b7dd-911426e0cccd`,
https://claude.ai/artifact/VNQiyWuVdx2Rbrjte9QhdE, private to Kate).

Rebuild: `python -m eval.labels.final.build_items` (reads the exports with `git show
origin/claude/friendly-bardeen-go9x26:docs/feedback/...`; no model calls; fixed shuffle seed).

## How the items were built

**Stories.** The five distinct narrative briefs (`cos.write_brief_narrative` in `cos_trace.json`) of
Dec 2–3: `2026-12-02-run1`, `2026-12-02-run2`, `2026-12-03-run1`, `2026-12-03-run4`, `2026-12-03-run5`
(`2026-12-03-run2`/`-run3` export the same brief as `-run4`). Each has 6 stories, so all 30 stories, all
positions 1–6, are used. Each item is exactly the judge's input, built with
`eval.graders.judges.specs.story_faithfulness_inputs(brief, packs)`: the story's spoken `story`
sentences in order (intro/transition/outro and follow-up answers excluded) and that story's pack
passages, which include the story note's facts (`kind: note_fact`) and background paragraph
(`kind: note_context`). Every story has passages. Five stories were *repaired* by the cos claim check
(`_hidden.claim_check_status`, flags in `_hidden.claim_check_flagged`, which refer to the pre-repair
draft) and so are the likely imperfect ones; two were *lengthened*. `_hidden` is never shown to Kate.

**Answers.** 15 agent answers from `conversation.json`, hand-picked in `build_items.py` (`ANSWERS`):
substantive questions only, spread over 2026-12-01-run2 (3), 12-02-run1 (2), 12-02-run2 (3),
12-03-run1 (1), 12-03-run4 (6); duplicates across cumulative exports removed (01-run2 contains the
2026-12-01 session; 03-run4 contains 03-run2/-run3). Item = question, the previous user/agent turn
(`context`), the answer, and evidence.

**Answer evidence (what the answer saw).** The export records each answer's `citations` but not its
tool calls, `get_story` results or search results. So evidence = the passages the answer cited
(resolved in that run's `source_packs.json`; a bare doc id cites all of that doc's passages; flagged
`cited: true`) plus the full source pack of the story the answer is about (`story_ref`, assigned by hand),
which already contains that story's note facts and background. Every chosen story had a pack.
Answers built mainly on live search were avoided; where an answer still says "Let me check",
`evidence_note` says its search results are missing. Stated per item in `evidence_note`.

## Schema

`items_story.jsonl`: `item_id` (`story:<run>:<story_ref>`), `judge_item_id` (`<brief_id>:<story_ref>`,
the id the judge code uses), `run`, `brief_id`, `local_date`, `story_ref`, `story_position`, `headline`
(not shown on the page), `sentences` `[{sid, text}]`, `passages` `[{passage_id, source, kind, text}]`,
`_hidden`, `display_order`.

`items_answer.jsonl`: `item_id` (`answer:<run>:t<turn>`), `run`, `brief_id`, `turn_index` (agent
turn in `conversation.json`), `question_turn_index`, `story_ref`, `headline`, `context`, `question`,
`answer`, `answer_citations`, `passages` `[{passage_id, source, kind, text, cited}]`, `evidence_note`,
`display_order`.

The page shows stories 1–30 then answers 31–45 in `display_order` (seeded shuffle), with passages
numbered P1… in file order. No judge or claim-check output is shown.

## Where the labels are stored

Artifact database of the page above, collection `labels`, one document per item:

- `labels/s01` … `labels/s30` (story with `display_order` 1…30):
  `{item_id, kind: "story", sentences: {<sid>: "supported"|"partial"|"unsupported"|"no_claim"}, note, updated_at}`
- `labels/a01` … `labels/a15` (answer with `display_order` 1…15):
  `{item_id, kind: "answer", label: "correct_supported"|"incorrect"|"unsupported"|"abstained",
  answered: "answered"|"deflected", sources_answer: "yes"|"no", note, updated_at}`

Read with `db_list(slug, collection="labels")`. Join on `item_id`. Backup: the page's "Download labels
(JSON)" gives `{exported_at, labels: [{key, ...same fields}]}`.

## Mapping to judge output

**Story (`faithfulness_story`).** The judge outputs claims, each with `sids` and a label in
{supported, partial, unsupported}. Per sentence, judge label = the worst label (unsupported > partial >
supported) over claims whose `sids` include it; a sentence in no claim = `no_claim` (the judge skips
framing). Kate labels each sentence with the same four values and is told to give the worst when a
sentence holds several facts, so agreement (accuracy, κ) is computed per sentence. Claims with no sids
(`unattributed_claims`) are dropped and counted.

**Answer (`qa`).** Kate's `label` uses the judge's label set exactly. Judge input: `question` (with the
exchange before it from `context`, rendered as T3 does), `answer`, `supporting_passages` = the item's `passages`, `answerability` = `answerable` if Kate's
`sources_answer` is `yes`, else `unanswerable`. `answered`/`deflected` is extra (deflected = offered to
search / look into it / bookmark without giving the answer) for the T3 code check "offered to search
but didn't" and the error analysis; the judge doesn't output it.

## Validating the judges (F-9): two independent judges

Kate no longer labels these batches; they are the calibration set for two judges from different families
(neither Anthropic, like the agent): `openai/gpt-6.2-sol` and `google/gemini-4-hydrogen`.

    .venv/bin/python -m eval.analysis.select_judge --dry-run    # n and estimated cost, no calls
    .venv/bin/python -m eval.analysis.select_judge --out eval/labels/final/judge_calibration.md

Writes `judge_calibration.md` (agreement, κ, each judge's rates, recommendation), `.json`, `.jsonl` (every
verdict with its rationale) and `judge_disagreements.md` (each sentence/answer the judges disagree on, both
rationales, a blank **Kate:** line for optional adjudication). Rule: collapsed κ ≥ 0.6 → the cheaper judge
grades everything; else both. Result 2026-12-04 ($2.05): story sentences κ 0.40 (collapsed) → T2 graded by
both; answers κ 0.70 → T3 by sol. If `labels_kate.jsonl` exists (the page's db rows), each judge is also
compared with Kate's labels (story agreement per sentence, four labels and collapsed; answers four labels).

### Rubric v2 and the rerun (2026-12-04)

`judge_disagreement_analysis.md` sorts the 34 v1 story disagreements by cause (14 a claim charged to a
neighbouring sentence, 12 faithful paraphrase flagged as partial, 8 cases the v1 rubric didn't cover; none
from truncation), fixes the rubric (`faithfulness_story` v2, the agent's C8 standard, invented examples
only) and reruns it. Story sentences: agreement 0.76 → 0.89, κ (collapsed) 0.40 → 0.36 (few flags left,
all "sol flags, gemini doesn't"); still both judges for T2, gemini-4-hydrogen (effort medium) as the
headline, sol as the strict reading. Files:

| File | What |
|---|---|
| `judge_calibration_v2.{md,json,jsonl}`, `_v2_claims.jsonl`, `judge_disagreements_v2.md` | prompt v2, both judges, all 30 stories (gemini at reasoning effort low) |
| `judge_calibration_v2b.*`, `judge_disagreements_v2b.md`, `judge_calibration_v2b_story_ids.txt` | gemini at effort medium on 23 stories (the 15 with a v2 disagreement + a seeded half of the rest); sol's v2 verdicts reused |
| `judge_reference_claude.jsonl` | every sentence any judge flagged (52), Claude's adjudicated label, cause, ambiguity, each run's label (not human gold) |

    # v2 rerun as done (stories only; ~$1.2 for both judges; --dry-run first)
    .venv/bin/python -m eval.analysis.select_judge --only story --ledger-dir eval/runs/select_judge_v2 \
        --out eval/labels/final/judge_calibration_v2.md --disagreements eval/labels/final/judge_disagreements_v2.md
    # one judge on a subset, the other's verdicts reused from a saved run (no spend for it)
    .venv/bin/python -m eval.analysis.select_judge --only story \
        --story-ids eval/labels/final/judge_calibration_v2b_story_ids.txt \
        --reuse openai/gpt-6.2-sol=eval/labels/final/judge_calibration_v2.jsonl \
        --reasoning-effort google/gemini-4-hydrogen=medium --ledger-dir eval/runs/select_judge_v2b \
        --out eval/labels/final/judge_calibration_v2b.md --disagreements eval/labels/final/judge_disagreements_v2b.md

`--reuse` with both judges regenerates a report from saved verdicts for free. Each run now also writes
`<out>_claims.jsonl` (every judge's raw claims with their sids), so a disagreement can be traced to the
claim behind it. Kate may adjudicate the 15 v2 disagreements in `judge_disagreements_v2.md` (~15 min).

# L-importance: story importance (Kate, ~15 min)

Kate does not hand-label grounding (the T2/T3 judges are validated by two independent judges, see
`select_judge.py`). Instead she labels story importance, which validates T1's "importance recall"
(hindsight coverage labels, `eval/tasks/coverage_labels.py`: important if ≥ k distinct outlets cover the
story, k = 2).

| File | Items | Unit | Validates |
|---|---|---|---|
| `items_importance.jsonl` | 50 AI-beat stories first seen Nov 24–29 (the T1 days) | yes / no / unsure per story | coverage labels `coverage_ai_2026-11-16_2026-11-29.jsonl` |

Labelling page: claude.ai artifact "Importance labels" (slug `7c9ddb9c-c05f-4c30-ae20-e9a935234e28`,
https://claude.ai/artifact/GPWt7n4ShiCkFHqH2HuGUo, private to Kate). Question per item: "Was this one of
the day's important AI stories — something an informed follower of AI should hear about that day?"

Rebuild: `python -m eval.labels.final.build_importance` (no model calls; fixed seed). Sampling: stratified
by outlet count, 0: 8, 1: 16, 2: 12, 3: 6, 4+: 8 (26 important and 24 not at k = 2; the population on the
T1 days is 151 / 1177 / 45 / 6 / 9, so 3 and 4+ are nearly all included), spread over the six days
round-robin. Shown blind: the earliest outlet's headline, that one outlet, the date, a snippet when the
feed had one (10 of 50; Google News items have none) and a link; never the outlet count or the label
(`_hidden`). The older `eval/labels/items_L1.jsonl` was not reused: only 13 of its 50 stories are from
the T1 days and it has no snippets.

Storage: artifact database, collection `labels`, `labels/i01` … `labels/i50` (`display_order`):
`{item_id, kind: "importance", label: "yes"|"no"|"unsure", note, updated_at}`. Backup: the page's
"Download labels (JSON)". Export the rows to `labels_importance_kate.jsonl`, then

    .venv/bin/python -m eval.analysis.importance_agreement --out eval/labels/final/importance_agreement.md

reports accuracy, κ, confusion and precision/recall of the coverage label against Kate's yes/no for
k = 1..4 (unsure left out), a population-weighted accuracy (strata weighted by their share of T1-day
stories), Kate's yes rate per outlet count, and the k = 2 disagreements.
