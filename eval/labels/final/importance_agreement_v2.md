# Importance tiers vs coverage labels

Kate ranked 7 of 7 days (148 stories: top 12, worth 48, skip 88). Coverage label: important if ≥ k distinct outlets (T1 uses k = 2). Every coverage-important story of a day was shown, plus a sample of 1-outlet stories.

## Before / after: counts as built for the batch vs recounted from `coverage_ai_2026-11-16_2026-12-01_v2.jsonl`

| k | vs | P before | P after | R before | R after | F1 before | F1 after |
|---|---|---|---|---|---|---|---|
| 1 | Top | 0.08 | 0.08 | 1.00 | 1.00 | 0.15 | 0.15 |
| 1 | Top+Worth | 0.41 | 0.41 | 1.00 | 1.00 | 0.58 | 0.59 |
| 2 | Top | 0.12 | 0.22 | 0.75 | 0.75 | 0.21 | 0.34 |
| 2 | Top+Worth | 0.53 | 0.80 | 0.65 | 0.55 | 0.59 | 0.65 |
| 3 | Top | 0.36 | 0.57 | 0.67 | 0.67 | 0.47 | 0.62 |
| 3 | Top+Worth | 0.86 | 1.00 | 0.32 | 0.23 | 0.46 | 0.38 |
| 4 | Top | 0.46 | 0.50 | 0.50 | 0.33 | 0.48 | 0.40 |
| 4 | Top+Worth | 0.92 | 1.00 | 0.20 | 0.13 | 0.33 | 0.24 |

Spearman ρ, outlet count vs tier: 0.37 before, 0.56 after; Kendall τ-b 0.35 → 0.53.

Important stories per day in `coverage_ai_2026-11-16_2026-12-01_v2.jsonl` (all stories, not only the labelled sample):

| k | 11-24 | 11-25 | 11-26 | 11-27 | 11-28 | 11-29 | mean T1 days | mean other rebuilt days | live 12-01 |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 213 | 189 | 215 | 292 | 167 | 254 | 221.7 | 274.0 | 1290 |
| 2 | 4 | 2 | 8 | 9 | 4 | 0 | 4.5 | 5.8 | 25 |
| 3 | 1 | 0 | 5 | 4 | 0 | 0 | 1.7 | 1.9 | 7 |
| 4 | 0 | 0 | 1 | 3 | 0 | 0 | 0.7 | 1.1 | 4 |

## In-sample vs out-of-sample

The v2 rule was designed on the T1 days (Nov 24–29); the live day (2026-12-01) is the out-of-sample check (its rows were selected with v2). P / R / F1 of ≥ k outlets against Kate's tiers; ρ = Spearman, outlet count vs tier.

| rule | part | stories | k=2 vs Top (P / R / F1) | k=2 vs Top+Worth | k=3 vs Top | k=3 vs Top+Worth | ρ |
|---|---|---|---|---|---|---|---|
| v1 (before) | T1 days (in-sample) | 118 | 0.09 / 0.62 / 0.16 | 0.40 / 0.52 / 0.45 | 0.38 / 0.62 / 0.48 | 0.77 / 0.24 / 0.36 | 0.19 |
| v1 (before) | 2026-12-01 (out-of-sample) | 30 | 0.22 / 1.00 / 0.36 | 0.94 / 0.94 / 0.94 | 0.33 / 0.75 / 0.46 | 1.00 / 0.50 / 0.67 | 0.82 |
| v1 (before) | all days pooled | 148 | 0.12 / 0.75 / 0.21 | 0.53 / 0.65 / 0.59 | 0.36 / 0.67 / 0.47 | 0.86 / 0.32 / 0.46 | 0.37 |
| after (`coverage_ai_2026-11-16_2026-12-01_v2.jsonl`) | T1 days (in-sample) | 118 | 0.22 / 0.62 / 0.32 | 0.70 / 0.38 / 0.49 | 0.62 / 0.62 / 0.62 | 1.00 / 0.19 / 0.32 | 0.41 |
| after (`coverage_ai_2026-11-16_2026-12-01_v2.jsonl`) | 2026-12-01 (out-of-sample) | 30 | 0.22 / 1.00 / 0.36 | 0.94 / 0.94 / 0.94 | 0.50 / 0.75 / 0.60 | 1.00 / 0.33 / 0.50 | 0.84 |
| after (`coverage_ai_2026-11-16_2026-12-01_v2.jsonl`) | all days pooled | 148 | 0.22 / 0.75 / 0.34 | 0.80 / 0.55 / 0.65 | 0.57 / 0.67 / 0.62 | 1.00 / 0.23 / 0.38 | 0.56 |

## Per day

| day | shown | sorted | Top | Worth | Skip | cov. important (k=2) | P vs Top | R vs Top | ρ | τ-b |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-11-24 | 16 | 16 | 2 | 5 | 9 | 4 | 0.25 | 0.50 | 0.24 | 0.22 |
| 2026-11-25 | 16 | 16 | 1 | 3 | 12 | 2 | 0.00 | 0.00 | -0.22 | -0.21 |
| 2026-11-26 | 20 | 20 | 3 | 6 | 11 | 6 | 0.50 | 1.00 | 0.67 | 0.63 |
| 2026-11-27 | 30 | 30 | 2 | 10 | 18 | 8 | 0.12 | 0.50 | 0.47 | 0.45 |
| 2026-11-28 | 20 | 20 | 0 | 8 | 12 | 3 | 0.00 | – | 0.52 | 0.51 |
| 2026-11-29 | 16 | 16 | 0 | 2 | 14 | 0 | – | – | – | – |
| 2026-12-01 | 30 | 30 | 4 | 14 | 12 | 18 | 0.22 | 1.00 | 0.84 | 0.79 |

## Pooled: coverage rule vs Kate

Recall (pop.) weights each shown 1-outlet story by the number of 1-outlet stories it stands for that day, so it estimates recall over all ≥1-outlet stories, not just the shown ones.

| rule | vs | precision | recall | recall (pop.) | F1 |
|---|---|---|---|---|---|
| ≥ 1 outlets | Top | 0.08 | 1.00 | 1.00 | 0.15 |
| ≥ 1 outlets | Top+Worth | 0.41 | 1.00 | 1.00 | 0.59 |
| ≥ 2 outlets | Top | 0.22 | 0.75 | 0.11 | 0.34 |
| ≥ 2 outlets | Top+Worth | 0.80 | 0.55 | 0.06 | 0.65 |
| ≥ 3 outlets | Top | 0.57 | 0.67 | 0.10 | 0.62 |
| ≥ 3 outlets | Top+Worth | 1.00 | 0.23 | 0.02 | 0.38 |
| ≥ 4 outlets | Top | 0.50 | 0.33 | 0.05 | 0.40 |
| ≥ 4 outlets | Top+Worth | 1.00 | 0.13 | 0.01 | 0.24 |
| top 3 by outlets / day | Top | 0.30 | 0.53 | – | 0.39 |
| top 3 by outlets / day | Top+Worth | 0.68 | 0.24 | – | 0.35 |
| top 5 by outlets / day | Top | 0.22 | 0.65 | – | 0.33 |
| top 5 by outlets / day | Top+Worth | 0.61 | 0.35 | – | 0.45 |
| top 8 by outlets / day | Top | 0.16 | 0.75 | – | 0.26 |
| top 8 by outlets / day | Top+Worth | 0.54 | 0.51 | – | 0.53 |
| top 10 by outlets / day | Top | 0.14 | 0.80 | – | 0.23 |
| top 10 by outlets / day | Top+Worth | 0.51 | 0.60 | – | 0.55 |

Rank correlation, outlet count vs tier (Top 3, Worth 2, Skip 1), pooled: Spearman ρ = 0.56, Kendall τ-b = 0.53.

**Recommendation:** k = 3 matches Kate's Top tier best (pooled F1 0.62).

## Kate's tier by outlet count

| outlets | shown | Top | Worth | Skip | Top share |
|---|---|---|---|---|---|
| 0 | 3 | 0 | 0 | 3 | 0.00 |
| 1 | 104 | 3 | 24 | 77 | 0.03 |
| 2 | 27 | 1 | 18 | 8 | 0.04 |
| 3 | 6 | 4 | 2 | 0 | 0.67 |
| 4+ | 8 | 4 | 4 | 0 | 0.50 |

Within Top, Kate's order vs outlet count: mean Spearman ρ -0.33 over 2 days with ≥ 3 Top stories.

## Newsroom editor vs Kate

No newsroom digests found in `eval/runs/final-full-digests/digests` for the ranked days; not compared.

## Disagreements at k = 2 (Top but < 2 outlets, or ≥ 2 outlets but Skip)

| day | Kate | outlets | headline |
|---|---|---|---|
| 2026-11-24 | skip | 2 | XPENG WorldGPT: One Model for Cars, Robots, Drones |
| 2026-11-24 | skip | 2 | Anthropic Created a Honeypot to Lure AI Agents Into Misbehaving |
| 2026-11-24 | top | 1 | Palo Alto Networks to Acquire AI Startup Applied Compute for $4.5 Billion |
| 2026-11-25 | skip | 2 | USI receives $8.5 million artificial intelligence grant through Lilly Endowment |
| 2026-11-25 | skip | 2 | AI regulation papers in final stages, to be released shortly: MeitY secretary S Krishnan |
| 2026-11-25 | top | 1 | US authorizes SpaceX to deploy 1 million satellites for data centers in space |
| 2026-11-26 | skip | 2 | Nextesy raises $10.4M seed to automate Swiss SMB bookkeeping |
| 2026-11-27 | skip | 2 | AI Researcher Warns 2027 Could Be Worse Than Covid, Urges Family To Prepare |
| 2026-11-27 | skip | 2 | Russian AI model fills void in unfinished Gogol novel. Not everyone is happy |
| 2026-11-27 | top | 1 | Mercor Breach: 4TB Data Leak Claims Shake AI Industry |
| 2026-12-01 | skip | 2 | Nvidia VP Who Is Said to Have Had Affair With Huang Is on Leave |
