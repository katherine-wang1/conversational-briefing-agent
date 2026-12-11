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

# L-importance: per-day importance ranking (Kate, ~10 min a day, at least 3 days)

Kate does not hand-label grounding (the T2/T3 judges are validated by two independent judges, see
`select_judge.py`). Instead she ranks story importance, which validates T1's "importance recall"
(hindsight coverage labels, `eval/tasks/coverage_labels.py`: important if ≥ k distinct outlets cover the
story, k = 2). Importance is relative to the rest of the day, so she sees one whole T1 day at a time and
sorts every story into **Top** ("the handful an informed AI follower must hear about today", aim ~5),
**Worth hearing** or **Skip**, then optionally orders the Top tier.

| File | Rows | Unit | Validates |
|---|---|---|---|
| `items_importance_days.jsonl` | 148 stories: 118 over the six T1 days (Nov 24: 16, 25: 16, 26: 20, 27: 30, 28: 20, 29: 16) + 30 on Dec 1 (rows 119–148) | tier per story, Top order per day | coverage labels (T1 days built from the v1 file `coverage_ai_2026-11-16_2026-12-01.jsonl`; Dec 1 from the v2 file `coverage_ai_2026-11-16_2026-12-01_v2.jsonl`, which T1 now grades with, see below) |

Kate ranked all six T1 days and Dec 1 (2026-12-06; Dec 1: Top 4 / Worth 14 / Skip 12, see the
out-of-sample section of `importance_agreement_v2.md`). **Dec 1** (added afterwards, ~10 min) is the
**out-of-sample live check**: the one live-collected day (`eval/days/2026-12-01/`), not used to design the
v2 label rule (designed on Nov 24–29, see below). Its rows are selected with the **v2** labels: all 25
v2-important clusters, merged by hand into 18 rows (`MERGE`: Anthropic delays its next model, 2 clusters;
NeuralGarage series A, 2; Jensen Huang tells Congress he didn't believe Alice Huang was a spy, 6), plus 12
sampled 1-outlet stories (cap 30; weight ≈ 104, from 1,243 1-outlet stories that day). The six T1 days'
rows and ids are unchanged (the rebuild reproduces them byte for byte). Snippets are now taken only from
an article whose title matches the shown headline (a Dec 1 cluster mixed Nvidia Nemotron with Amazon's
model; no T1 row changes).

Labelling page: claude.ai artifact "Importance labels" (slug `7c9ddb9c-c05f-4c30-ae20-e9a935234e28`,
https://claude.ai/artifact/GPWt7n4ShiCkFHqH2HuGUo, private to Kate). One tab per day (`#nov-27`, `#dec-01`;
the page opens on the "Dec 1 (new)" tab); a
queue of unsorted stories and three live piles with counters; keys `1`/`2`/`3` (or one tap) sort the
highlighted story, `↑`/`↓` move the highlight, any story can be re-sorted from its pile; Top is ordered by
drag or ↑/↓ buttons. Files: `index.html`, `days.json` (written by `--page-json`, no `_hidden`).

Rebuild (no model calls; fixed seed):

    .venv/bin/python -m eval.labels.final.build_importance --page-json /tmp/days.json

Per day, from `coverage_ai_2026-11-16_2026-12-01.jsonl` (full 48 h hindsight for Nov 28–29), one row per
story cluster: **all** coverage-important stories (n ≥ 2; five pairs of clusters that are plainly one
story split by the title clusterer are merged into one row, `MERGE`, outlet count = the max), plus an
equal number of 1-outlet stories (at least enough for 16 rows a day, at most 30 rows), sampled at random
after dropping junk (podcast / newsletter / section pages, titles under 4 words), more than one paper a
day, and near-duplicates of a story already listed. 0-outlet stories are not candidates. Each sampled
1-outlet row has `_hidden.weight` = 1-outlet stories that day / sampled ones (≈ 15–25), used for
population recall. Shown blind and shuffled: headline, one outlet (the earliest), a snippet when the
feed had one (3 of 118; Google News items have none), link; never outlet counts or labels.

Row schema (`items_importance_days.jsonl`): `item_id` (`rk:<story_id>`), `story_id`, `date`, `headline`,
`outlet`, `summary`, `url`, `day_order`, `_hidden` `{n_domains, important_cov, story_ids, weight,
first_seen, urls}`.

## Where the rankings are stored

Artifact database of the page, collection `ranking`, one document per day, id = the date
(`ranking/2026-11-27`), written on every change:

    {kind: "importance_rank", date: "2026-11-27",
     tiers: {<item_id>: "top"|"worth"|"skip", ...},   # sorted stories only
     top_order: [<item_id>, ...],                     # the Top tier, most important first
     n_items, n_sorted, complete: bool, note, updated_at}

(The old per-story collection `labels` is unused and empty.) Backup: the page's "Download (JSON)" gives
`{exported_at, days: [<same documents>]}`.

Export to `labels_importance_kate.jsonl`: `db_list(slug, collection="ranking")` and save each returned
document as one line (`{"id": "<date>", "data": {...}}` or the bare document; both are read), or save the
download backup as that file. Then

    .venv/bin/python -m eval.analysis.importance_agreement --out eval/labels/final/importance_agreement.md

reports, per day and pooled (plus a section "In-sample vs out-of-sample": T1 days, Dec 1 alone, and all
days pooled, under v1 and, with `--coverage`, under the given rule; Dec 1's rows are recounted from the v1
file for the v1 view, `--v1-coverage`; under v1 Dec 1 is not a census of its v1-important stories, so
its v1 recall is optimistic): precision / recall / F1 / κ of coverage-important (k = 1..4) against Kate's
Top and Top+Worth, recall weighted to the day's population, the rule "top N by outlet count per day"
(N = 3, 5, 8, 10), Spearman ρ and Kendall τ-b between outlet count and tier, Kate's tier mix per outlet
count, Top order vs outlet count, the k = 2 disagreements, and the k or top-N rule that best matches
Top. If the final suite's newsroom digests exist (`eval/runs/final-full-digests/digests/<date>_ai.json`,
`--digests`), the newsroom editor's selection and importance are compared with Kate's tiers too
(rows matched by URL; no model calls). Tests: `tests/unit/eval/test_importance_agreement.py`.

## Corrected label rule (v2) and the human check in T1

Most 2-outlet stories Kate skipped were one article counted twice (`importance_skip_analysis.md`), so
`eval/tasks/coverage_labels.py` now counts **independent publishers** (rule v2; the v1 file is kept):
syndicator hosts (`SYNDICATOR_DOMAINS`: Yahoo, MSN, AOL, ...) don't count; items on different hosts
whose titles are near-identical (normalised ratio ≥ 90, or a ≥ 25-character prefix) are one publisher
(wire copies, Motley Fool on the Globe and Mail, scraper blogs); and two titles cluster only if they
also share ≥ 2 distinctive words (this split 7 clusters, all different articles sharing a template).
No byline is available (Google News), and a rewrite crediting another outlet still counts.

    .venv/bin/python -m eval.tasks.coverage_labels --start 2026-11-16 --end 2026-12-01 --rule v2 --k 2
    .venv/bin/python -m eval.analysis.importance_agreement \
        --coverage eval/labels/coverage_ai_2026-11-16_2026-12-01_v2.jsonl \
        --out eval/labels/final/importance_agreement_v2.md

`importance_agreement_v2.md` recounts each tiered row from the v2 file (the story holding the URL Kate
was shown; max over the stories of the five hand-merged rows) and reports before / after and stories
per day by k. Pooled: Spearman ρ 0.19 → 0.41; k = 2 vs Top+Worth P 0.40 → 0.70, R 0.52 → 0.38,
F1 0.45 → 0.49; vs Top F1 0.16 → 0.32; k = 3 vs Top F1 0.48 → 0.62. k = 2 kept (best F1 vs Top+Worth
among k ≥ 2 with ≥ ~5 stories a day on the live day, Dec 1: 25; T1 days 4.5 a day, 27 in all);
k = 3 is the sensitivity row. Since v2 counts never exceed v1 counts, the batch's census of
coverage-important rows still covers every v2-important story.

Human check in the T1 table (`compare_arms --kate-labels labels_importance_kate.jsonl`, used by
`scripts/eval_suite.sh` and `eval_check.sh`): recall of Kate's Top and of her Top + Worth among the
stories each user's briefs carried within 2 days of the day she ranked them on, per user, for run days
in Nov 24–29. Matching (`eval/graders/selection.py`, `tier_recall`): same story if a brief story and a
tiered story share a source URL, else both map to the same coverage-label story, else the headlines
match (token-set ratio ≥ 80 and ≥ 2 shared distinctive words).
