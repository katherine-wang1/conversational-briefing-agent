# Why the two T2 judges disagreed, and what changed (2026-12-04)

The first two-judge calibration (`judge_calibration.md`, prompt `faithfulness_story` v1) gave story
sentences agreement 0.76, κ 0.40 (supported vs not): `openai/gpt-6.2-sol` flagged 28 % of sentences
partial, `google/gemini-4-hydrogen` 13 %. This file sorts the 34 disagreements by cause, decides the
correct label for each class under the agent's own standard, and reports the rerun with prompt v2.

**The standard used.** The agent's claim check C8 (`app/agents/prompts/cos.check_story.md` v2): a
sentence is supported when its claims are stated in or directly implied by the passages; "a faithful
paraphrase" and "a rounded or reworded figure that keeps the passage's meaning" are supported; flag
"what changes the meaning: a wrong attribution, a number or claim the passages don't give, a plan stated
as done". Spoken framing is not a claim. Background (`note_context`) supports background claims, a news
claim needs a news passage (D11; the note's `context` + `why_it_matters` form that passage,
`app/agents/cos/brief_notes.py`).

**Weak gold (C8's own flags, `_hidden` of the 5 repaired stories).** The flags are on pre-repair text;
only one flagged sentence survives in changed form (the Senate hearing, below). Their reasons still show
which classes C8 calls not supported: a news claim found only in background ("first U.S. city …"),
an interpretive line ("a clear sign of how much investors want …"), a contrast attributed to a speaker
who didn't make it, a stronger word ("tighter" for "similar" safeguards), a day no passage gives
("Thursday"). None is a wording nit of the kind sol flagged. Both judges (v1 and v2) label every repaired
replacement sentence supported, agreeing with C8.

## The 34 disagreements of v1, by cause

| Cause | n | Correct label (C8 standard) | Right in v1 | Still disagree in v2 |
|---|---|---|---|---|
| **Claim attributed to a neighbouring sentence** (the judge lists a context sentence's sid on a claim that sentence doesn't state; the worst-label rule then flags the context sentence) | 14 (sol 13, gemini 1) | supported | gemini 13, sol 1 | 0 |
| **Faithful paraphrase / wording precision** ("Lightspeed" for "Lightspeed Venture Partners", "he has seen" for "we have seen", "the following day", "unconvinced" for "evasive, not credible", "hasn't moved") | 12 (all sol) | supported | gemini 12 | 3 |
| **Interpretation** ("the numbers back him up"; "if that holds, it points to cheaper robots") | 2 | 1 partial, 1 supported | sol 2 | 0 |
| **News claim supported only by background** (Cognition "among the most valuable startups") | 2 | partial | sol 1, gemini 1 | 1 |
| **Attribution** (outlet's "not an outright ban" given to Beijing) | 1 | partial | sol | 1 |
| **Listener framing** ("more on the warning you heard about last week", "what's new is the first look") | 2 | no claim / supported | gemini 2 | 1 |
| **Severity only** (both flag; "Senate" not in the passages; sol unsupported, gemini partial) | 1 | partial | gemini | 0 |
| Numbers/dates, note_fact vs note_context passages (other than above) | 0 | | | |
| **Truncated / failed judge output** | 0 | | | |

Truncation: gemini hit the 6,000-token cap on 5 of 30 story calls (and 5 of 15 answer calls, 2 failed)
at its default reasoning effort (~4.9k output tokens a story). The 5 story calls were repaired by the
structured-call retry, so no story got a default label; it cost money, not labels. Fixed: gemini judges
at `reasoning.effort` low/medium (`eval/analysis/judge_runs.py` `JUDGE_PARAMS`); no call in either rerun
came near the cap.

**Root cause.** The v1 rubric, not the models. (1) Step 2 told judges to list two sentences "when a
sentence only makes sense with an earlier one", and its own example did so; sol followed it, so a fact
from sentence 4 was charged to sentence 3 as well (14 of 34). (2) "Numbers, names, quotes and
attributions must match exactly" and "partial: a detail … missing, stronger, or different" are stricter
than the agent's standard, which calls a faithful paraphrase supported; sol read them literally (12).
(3) It said nothing about interpretive sentences, references to what the listener heard before, or what
a news claim found only in background gets (6). Read against the agent's standard, sol was right on 5
and gemini on 28 of the 33 supported-vs-not disagreements.

## Rubric v2 (`eval/graders/judges/prompts/faithfulness_story.md`, version 2)

- `sids` list only the sentence(s) that state the fact; a sentence that only names who "it" is, is not
  listed.
- What is the same (supported): meaning-preserving rewording, rounded figures, common short names,
  dropped details, minor hedges whose loss doesn't change what happened, "That's according to …".
- What changes the meaning (partial, or unsupported if it is the core): a number/date/name/body no
  passage gives; a view given to someone else or to someone when the passage says it in the outlet's
  voice; plan or report stated as fact; stronger verb or comparison; a cause or link no passage draws.
- Interpretation is a claim: supported when a passage (background included) states the significance or
  it follows with no new fact; partial when it asserts a cause, link, trend or comparison no passage gives.
- Background passages support background and significance; a news claim whose only support is
  background is partial (C8 labelled the same case partial).
- Listener framing ("as you heard last week", "what's new is") is no claim.
- `unsupported` only when the claim's core is unsupported or contradicted.

All examples in the prompt are invented (no calibration item is quoted).

## Rerun (prompt v2)

| Run | stories | agreement (collapsed) | κ (collapsed) | κ (4 labels) | sol not-supported | gemini not-supported | stories with any not supported (sol / gemini) |
|---|---|---|---|---|---|---|---|
| v1, gemini default effort (`judge_calibration.md`) | 30 | 0.764 | 0.396 | 0.421 | 34 % | 15 % | 67 % / 43 % |
| v2, gemini effort low (`judge_calibration_v2.md`) | 30 | 0.893 | 0.364 | 0.448 | 14 % | 4 % | 63 % / 17 % |
| v1 on the subset below | 23 | 0.705 | 0.352 | | | | |
| v2, gemini effort medium (`judge_calibration_v2b.md`; sol's v2 verdicts reused) | 23 | 0.876 | 0.431 | 0.505 | 18 % | 6 % | 78 % / 26 % |

The subset (`judge_calibration_v2b_story_ids.txt`) is the 15 stories with a v2 disagreement plus a seeded
random half (8) of the other 15. Gemini low vs medium agree 0.98 per sentence, so effort is not what makes
gemini lenient; medium recovers two rule-covered errors that low missed (below).

Agreement rose from 0.76 to 0.89 and the per-sentence flag rates halved for both judges, but κ did not
rise: with only 5 to 20 flagged sentences out of 140, κ is dominated by the few remaining flags (the
prevalence effect), and the judges now differ in one direction only (sol flags, gemini doesn't: 15 of 15).

### The 15 sentences still in disagreement (v2), adjudicated by Claude under the same standard

| Cause | n | Correct | Right |
|---|---|---|---|
| sol still too strict on wording (plural "lawmakers" for one, "the following day", "improve" for "work to improve", a hedged consequence, "founded as a public benefit corporation", "costing about" for "anticipate investing", "neither the companies nor the agency have said" for "undisclosed") | 7 | supported | gemini |
| sol treats "what's new is the first look" as a claim | 1 | no claim | gemini |
| attribution, genuinely ambiguous ("opponents say" given to the two named opponents; "privately" from one outlet given to the agency) | 2 | supported (lean) | gemini |
| "this year" checked without the brief's date (the judge input has none) | 1 | supported | gemini |
| gemini misses a rule-covered error: outlet's words given to Beijing; a cause no passage gives ("that makes the team ten times as productive"); a ranking found only in background; "Britain" for "the government" | 4 | partial | sol (medium effort recovers the cause and the background ranking) |

Six of the 15 are genuinely ambiguous (the two attributions, "Britain", Beijing's "not an outright ban",
"costing about", "this year"): careful readers could label them either way.

### Against a reference (`judge_reference_claude.jsonl`)

Claude adjudicated every sentence any judge flagged in any run (52; the other 88 all four runs call
supported). 9 sentences in 9 stories are not supported (30 % of stories). Caveat: this reference was
written by Claude after reading both judges' rationales and uses the v2 reading of the standard; it is not
human gold.

| Judge (all 140 sentences) | flags | true flags | false flags | missed | κ vs reference |
|---|---|---|---|---|---|
| sol v1 | 48 | 8 | 40 | 1 | 0.19 |
| gemini v1 | 21 | 6 | 15 | 3 | 0.34 |
| sol v2 | 20 | 9 | 11 | 0 | 0.58 |
| gemini v2 (low) | 5 | 5 | 0 | 4 | 0.70 |
| gemini v2 (medium), 23-story subset (105 sentences) | 6 | 6 | 0 | 2 | 0.85 |

## Why κ is still below 0.6, and the recommendation

The residual is no longer a rubric gap: v2 removed the two mechanical causes (sid spill-over, 14, now 0)
and most wording nits (12 to 3). What is left is (a) sol reading "changes the meaning" more strictly than
the standard on small wording differences, (b) gemini sometimes not checking a sentence's second clause or
an implied cause, and (c) about six sentences that are honestly ambiguous. At ~6 % prevalence a handful of
such sentences decides κ.

**Recommendation for T2.** Grade with both judges (the rule; κ < 0.6), with prompt v2.
- **Primary: `google/gemini-4-hydrogen` at reasoning effort medium** (`JUDGE_PARAMS`): every flag it
  raised was a real error under the standard (0 false flags), it matches the agent's own paraphrase
  standard, and at medium it misses only ambiguous cases; $0.031 a story (~$5.5 for T2).
- **Second: `openai/gpt-6.2-sol`** (the `judge.faithfulness_story` role), reported alongside as the strict
  reading: it misses nothing in the reference but about half of its flags are wording nits. The true rate
  sits between the two (30 % of stories in the reference; gemini 17–26 %, sol 63–78 %).
- Weak gold supports this split: every class C8 flags (background-only news, interpretation, attribution,
  stronger wording, unstated date) is caught by sol; gemini catches them at medium effort except the
  ambiguous attributions; none of sol's extra flags is a class C8 flags.
- The `judge.faithfulness_story` role in `config/models.yaml` (frozen config) still names sol and
  `scripts/eval_suite.sh` passes gemini as the second judge; both are graded either way, so only the
  report's choice of headline changes.

**Kate (optional, ~15 min):** adjudicate the 15 v2 disagreements in `judge_disagreements_v2.md` (about a
minute each with the passages; the 6 ambiguous ones alone take ~6 min). Her calls decide whether the T2
headline follows gemini or sol and give a small human check of the reference above.

**Spend:** $1.93 (v2 both judges on 30 stories $1.22: sol $0.52, gemini low $0.70; gemini medium on 23
stories $0.71).

Possible follow-up (not done): give the judge the brief's date so "this year" / "on Thursday" can be
checked.
