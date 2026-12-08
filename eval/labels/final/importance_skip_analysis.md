# What Kate skipped (L-importance, Nov 24–29)

Kate's tiers: `labels_importance_kate.jsonl` (6 of 6 days complete, 118 stories: Top 8, Worth 34,
Skip 76). Numbers: `importance_agreement.md`. Her notes on the page: "none of these really feel like top
news" (Nov 24, 25, 29); "a lot of random stuff / commentary pieces as opposed to headlines" (Nov 25);
"No on any opinion pieces / commentary pieces. These are not 'news'" (Nov 26).

## Skip share per day

| day | shown | Skip | Skip share (shown) | Skip share (population-weighted) | Top | stories with ≥ 2 outlets she skipped |
|---|---|---|---|---|---|---|
| Nov 24 | 16 | 9 | 0.56 | 0.74 | 2 | 3 / 8 |
| Nov 25 | 16 | 12 | 0.75 | 0.65 | 1 | 5 / 5 |
| Nov 26 | 20 | 11 | 0.55 | 0.60 | 3 | 5 / 10 |
| Nov 27 | 30 | 18 | 0.60 | 0.51 | 2 | 13 / 20 |
| Nov 28 | 20 | 12 | 0.60 | 0.69 | 0 | 5 / 10 |
| Nov 29 | 16 | 14 | 0.88 | 0.86 | 0 | 2 / 2 |
| all | 118 | 76 | 0.64 | ≈ 0.67 | 8 | 33 / 55 |

Population-weighted: each sampled 1-outlet story counts for the 1-outlet stories it stands for (≈ 1,350
stories over the six days).

## The 76 skipped stories (hand-sorted by headline; approximate)

| kind | n | of which ≥ 2 outlets | examples |
|---|---|---|---|
| Stock-picking / market commentary | 25 | 15 | Motley Fool "Should You Buy Nvidia Stock Before…", "1 Incredibly Cheap AI Stock…", Yahoo "Prediction: This Will Be Anthropic's Stock Price…", Barron's, Morningstar, Trefis |
| Opinion, explainers, think pieces | ~17 | ~8 | The Conversation "What are AI chips…", Legal 500 "Expansion of State AI Laws", four LSBR blog posts, Guardian "AI Gilded Age", Frontline, shattered.io |
| Minor or regional hard news | ~6 | ~4 | Hochul vetoes AI safety bill, MeitY regulation papers, WIRED Anthropic honeypot, The Information "AI Safety Advocates Sour on Anthropic", Surrey council bans ChatGPT, Reuters Megaspeed explainer |
| Research / science, minor | 9 | 1 | Bioengineer.org studies, EurekAlert, arXiv paper, IEEE Spectrum, Unite.AI preprint, Gogol-novel AI model (4 outlets) |
| Off-beat (not AI) | 9 | 0 | Reuters: Spain election, Pakistan troops, Japan Tobacco, Indian shares; Tesla holiday update; startup awards |
| Repeats of a story she ranked elsewhere | 7 | 4 | XPENG WorldGPT (skip Nov 24, Worth Nov 27), Claude "sabotage" ×2 (Worth Nov 28), Trump/TSMC Arizona (Worth Nov 28), "OpenAI says a spy handed Apple…" (Top Nov 27 as FT countersuit) |
| Grants, minor funding | 3 | 2 | USI $8.5M grant, Manchester University grant, Nextesy $10.4M seed |

## Why so many 2-outlet stories are skips

The second "outlet" is usually syndication or a loose title match, not independent coverage (outlet
domains from the day's Google News observations):

- 14 of the 33 skipped ≥ 2-outlet stories are one Motley Fool article counted again on
  `finance.yahoo.com` and/or `theglobeandmail.com` (both republish Fool).
- 4 are London School of Business and Research blog posts linked to an unrelated generic-titled page
  ("Artificial Intelligence Reshapes …"), i.e. title-clusterer false merges.
- 2 more are Yahoo Finance reposts (Bloomberg, Michael West Media).

So ~20 of 33 would drop below k = 2 if syndicated copies counted as one outlet.

## Her Top tier

8 stories in 6 days; none on Nov 28 or 29. 5 of 8 had ≥ 3 outlets (FT OpenAI–Apple 25, Reuters China
chip curbs 7, ElevenLabs $33B 4, Nvidia SE Asia halt 4, CNBC Nvidia/Huang 3). 3 had 1 outlet in the
pool: Palo Alto–Applied Compute $4.5B (ascendants.in), SpaceX 1M satellites (Reuters), Mercor 4TB breach
(TechJuice). Those look like real stories the rebuilt pool under-covers, not coverage-rule errors.

## Implications

- **Hindsight label rule.** k = 2 picks a lot of non-news: 60 % of k = 2 stories were skipped, mostly
  syndicated stock-picking and opinion. k ≥ 3 is cleaner (Top+Worth precision 0.77: 10 of 13 not
  skipped) but leaves 0–6 stories a day on these rebuilt days, too few to score recall on. Collapsing
  syndication (fool.com / finance.yahoo.com / theglobeandmail.com, and similar republishers) and dropping
  obvious stock-picking / opinion titles would remove most k = 2 false positives without raising k.
- **Candidate pool.** 116 of 118 shown stories came from Google News (no snippet, one outlet shown).
  Rebuilt days have 40–60 % of a live day's items and no front-page / Techmeme signal, so the pool the
  newsroom sees is dominated by Google News keyword hits on "AI": market commentary, PR, local and
  academic pieces. Kate's "few real news" reflects the pool as much as the label rule; the 3 one-outlet
  Top stories show real news can arrive with thin coverage. The newsroom editor faces the same pool.
- **T1 importance recall.** Kate's Top tier alone is too sparse (8 stories, 2 empty days) to be the
  metric. Coverage k = 2 alone overstates "important" with syndicated non-news. Recommendation: keep
  coverage labels as the main metric but report two readings: (1) coverage k = 2 (as planned) and
  k = 3 as a stricter sensitivity row; (2) on the 118 labelled stories, recall of Kate's Top+Worth
  (42 stories) as the human check. Optionally (code change to `coverage_labels.py`, labels only, no
  agent rerun) collapse syndicated domains before counting outlets.
