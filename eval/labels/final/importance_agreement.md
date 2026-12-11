# Importance tiers vs coverage labels

Kate ranked 6 of 7 days (118 stories: top 8, worth 34, skip 76). Coverage label: important if ≥ k distinct outlets (T1 uses k = 2). Every coverage-important story of a day was shown, plus a sample of 1-outlet stories.

## In-sample vs out-of-sample

The v2 rule was designed on the T1 days (Nov 24–29); the live day (2026-12-01) is the out-of-sample check (its rows were selected with v2). P / R / F1 of ≥ k outlets against Kate's tiers; ρ = Spearman, outlet count vs tier.

| rule | part | stories | k=2 vs Top (P / R / F1) | k=2 vs Top+Worth | k=3 vs Top | k=3 vs Top+Worth | ρ |
|---|---|---|---|---|---|---|---|
| v1 | T1 days (in-sample) | 118 | 0.09 / 0.62 / 0.16 | 0.40 / 0.52 / 0.45 | 0.38 / 0.62 / 0.48 | 0.77 / 0.24 / 0.36 | 0.19 |
| v1 | 2026-12-01 (out-of-sample) | 0 | not ranked yet | | | | |
| v1 | all days pooled | 118 | 0.09 / 0.62 / 0.16 | 0.40 / 0.52 / 0.45 | 0.38 / 0.62 / 0.48 | 0.77 / 0.24 / 0.36 | 0.19 |

## Per day

| day | shown | sorted | Top | Worth | Skip | cov. important (k=2) | P vs Top | R vs Top | ρ | τ-b |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-11-24 | 16 | 16 | 2 | 5 | 9 | 8 | 0.12 | 0.50 | 0.40 | 0.39 |
| 2026-11-25 | 16 | 16 | 1 | 3 | 12 | 5 | 0.00 | 0.00 | -0.38 | -0.36 |
| 2026-11-26 | 20 | 20 | 3 | 6 | 11 | 10 | 0.30 | 1.00 | 0.43 | 0.38 |
| 2026-11-27 | 30 | 30 | 2 | 10 | 18 | 20 | 0.05 | 0.50 | 0.07 | 0.07 |
| 2026-11-28 | 20 | 20 | 0 | 8 | 12 | 10 | 0.00 | – | 0.25 | 0.24 |
| 2026-11-29 | 16 | 16 | 0 | 2 | 14 | 2 | 0.00 | – | -0.14 | -0.14 |
| 2026-12-01 | 30 | 0 | | | | | | | | |

## Pooled: coverage rule vs Kate

Recall (pop.) weights each shown 1-outlet story by the number of 1-outlet stories it stands for that day, so it estimates recall over all ≥1-outlet stories, not just the shown ones.

| rule | vs | precision | recall | recall (pop.) | F1 |
|---|---|---|---|---|---|
| ≥ 1 outlets | Top | 0.07 | 1.00 | 1.00 | 0.13 |
| ≥ 1 outlets | Top+Worth | 0.36 | 1.00 | 1.00 | 0.53 |
| ≥ 2 outlets | Top | 0.09 | 0.62 | 0.07 | 0.16 |
| ≥ 2 outlets | Top+Worth | 0.40 | 0.52 | 0.05 | 0.45 |
| ≥ 3 outlets | Top | 0.38 | 0.62 | 0.07 | 0.48 |
| ≥ 3 outlets | Top+Worth | 0.77 | 0.24 | 0.02 | 0.36 |
| ≥ 4 outlets | Top | 0.44 | 0.50 | 0.05 | 0.47 |
| ≥ 4 outlets | Top+Worth | 0.89 | 0.19 | 0.02 | 0.31 |
| top 3 by outlets / day | Top | 0.24 | 0.54 | – | 0.33 |
| top 3 by outlets / day | Top+Worth | 0.57 | 0.24 | – | 0.34 |
| top 5 by outlets / day | Top | 0.17 | 0.62 | – | 0.26 |
| top 5 by outlets / day | Top+Worth | 0.49 | 0.35 | – | 0.41 |
| top 8 by outlets / day | Top | 0.11 | 0.66 | – | 0.19 |
| top 8 by outlets / day | Top+Worth | 0.42 | 0.48 | – | 0.45 |
| top 10 by outlets / day | Top | 0.10 | 0.71 | – | 0.17 |
| top 10 by outlets / day | Top+Worth | 0.39 | 0.56 | – | 0.46 |

Rank correlation, outlet count vs tier (Top 3, Worth 2, Skip 1), pooled: Spearman ρ = 0.19, Kendall τ-b = 0.18.

**Recommendation:** k = 3 matches Kate's Top tier best (pooled F1 0.48).

## Kate's tier by outlet count

| outlets | shown | Top | Worth | Skip | Top share |
|---|---|---|---|---|---|
| 1 | 63 | 3 | 17 | 43 | 0.05 |
| 2 | 42 | 0 | 12 | 30 | 0.00 |
| 3 | 4 | 1 | 1 | 2 | 0.25 |
| 4+ | 9 | 4 | 4 | 1 | 0.44 |

Within Top, Kate's order vs outlet count: mean Spearman ρ -0.87 over 1 days with ≥ 3 Top stories.

## Newsroom editor vs Kate

No newsroom digests found in `eval/runs/final-full-digests/digests` for the ranked days; not compared.

## Disagreements at k = 2 (Top but < 2 outlets, or ≥ 2 outlets but Skip)

| day | Kate | outlets | headline |
|---|---|---|---|
| 2026-11-24 | skip | 2 | What are AI chips, and what’s so special about Nvidia’s? |
| 2026-11-24 | skip | 2 | XPENG WorldGPT: One Model for Cars, Robots, Drones |
| 2026-11-24 | skip | 2 | Anthropic Created a Honeypot to Lure AI Agents Into Misbehaving |
| 2026-11-24 | top | 1 | Palo Alto Networks to Acquire AI Startup Applied Compute for $4.5 Billion |
| 2026-11-25 | skip | 3 | This May Be the Best Artificial Intelligence (AI) Stock to Buy in December (Hint: It’s Not Micron or Oracle) |
| 2026-11-25 | skip | 2 | AI Safety Advocates Sour on Anthropic |
| 2026-11-25 | skip | 2 | USI receives $8.5 million artificial intelligence grant through Lilly Endowment |
| 2026-11-25 | skip | 2 | Hochul vetoes AI safety bill; sets ban on chatbot toys |
| 2026-11-25 | skip | 2 | AI regulation papers in final stages, to be released shortly: MeitY secretary S Krishnan |
| 2026-11-25 | top | 1 | US authorizes SpaceX to deploy 1 million satellites for data centers in space |
| 2026-11-26 | skip | 2 | Nextesy raises $10.4M seed to automate Swiss SMB bookkeeping |
| 2026-11-26 | skip | 2 | Black Friday sales spark artificial intelligence wars |
| 2026-11-26 | skip | 2 | Should You Buy Anthropic Stock After Its IPO? Here’s What History Says About Record-Breaking Debuts. |
| 2026-11-26 | skip | 2 | Jensen Huang Is Back. Here's My Nvidia Stock Prediction for 2027. |
| 2026-11-26 | skip | 2 | Trump heads to Arizona next week for a high-stakes expansion of TSMC's computer chip factories |
| 2026-11-27 | skip | 4 | Russian AI model fills void in unfinished Gogol novel. Not everyone is happy |
| 2026-11-27 | skip | 3 | The Expansion Of State Artificial Intelligence Laws |
| 2026-11-27 | skip | 2 | Should You Buy Nvidia Stock Before CEO Jensen Huang Testifies in Front of Congress on Dec. 1 and Dec. 3? |
| 2026-11-27 | skip | 2 | Anthropic Shares Jump After Volatile First Week Since IPO |
| 2026-11-27 | skip | 2 | Here’s Why I’d Still Buy Nvidia Over AMD With or Without Jensen Huang at CEO. |
| 2026-11-27 | skip | 2 | AI Researcher Warns 2027 Could Be Worse Than Covid, Urges Family To Prepare |
| 2026-11-27 | skip | 2 | Prediction: This Will Be Anthropic’s Stock Price by the End of 2026 |
| 2026-11-27 | skip | 2 | Yikes! Anthropic Stock Is Down 28%, but Wall Street says This Will Happen Next. |
| 2026-11-27 | skip | 2 | Can Nvidia Become a $5 Trillion Company Once Again? The Answer May Surprise You |
| 2026-11-27 | skip | 2 | 1 Incredibly Cheap Artificial Intelligence (AI) Stock to Buy Before It Doubles in 2027 |
| 2026-11-27 | skip | 2 | Generative Artificial Intelligence Reshapes Academic Publ... |
| 2026-11-27 | skip | 2 | OpenAI says a spy handed Apple secret plans for AI devices that could 'outcompete' the iPhone maker on its 'own turf' |
| 2026-11-27 | skip | 2 | Billionaire David Tepper of Appaloosa Management Has 65% of His Portfolio Invested in These 7 Artificial Intelligence (AI) Stocks. Here Are the 3 I’d Buy Hand Over Fist Right Now |
| 2026-11-27 | top | 1 | Mercor Breach: 4TB Data Leak Claims Shake AI Industry |
| 2026-11-28 | skip | 2 | Nvidia Stock Has Swung 5% or More in a Single Day 5 Times in November. Here's How Big a Position I Think Makes Sense. |
| 2026-11-28 | skip | 2 | How Artificial Intelligence Is Reshaping University Asses... |
| 2026-11-28 | skip | 2 | Opinion: Finding hope in artificial intelligence |
| 2026-11-28 | skip | 2 | Retail Artificial Intelligence Worker Protections |
| 2026-11-28 | skip | 2 | Here's Why Anthropic Stock Rallied on Friday -- and Why Wall Street Analysts Say It's Still a Buy Right Now |
| 2026-11-29 | skip | 2 | Prediction: A Year-End Rally Will Be Driven by These 3 Artificial Intelligence (AI) Stocks |
| 2026-11-29 | skip | 2 | Instead of Rushing to Buy Nvidia, Here Are 3 Artificial Intelligence (AI) Stocks Down More Than 50% to Buy Instead |
