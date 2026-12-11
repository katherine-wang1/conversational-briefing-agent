Generated 2026-12-11 02:03 by `eval/analysis/compare_arms.py`. 95% CIs: cluster bootstrap over users (10000 resamples). Δ vs `final-full`: paired on the same (user, unit); p: user-level sign-flip test.

Not measurable, shown as such: `final-b5`: importance_recall, relevance, topic_entropy. b5 picks stories by open web search, outside the newsroom pool the labels and subtopics are defined on: its stories carry no subtopics and no candidate URLs, so subtopic relevance, coverage-label importance recall (URL match) and topic entropy can't be computed for it. Kate-label recall falls back to headline matching and is measured.

### Relevance to hidden interests (code; 0–1)

| Arm | Estimate [95% CI] | Users | Units | Δ vs ref [95% CI] | p |
|---|---|---|---|---|---|
| `final-full` | 0.392 [0.279, 0.536] | 5 | 30 | — | — |
| `final-b1` | 0.209 [0.136, 0.284] | 5 | 30 | -0.184 [-0.323, -0.089] | 0.062 |
| `final-b5` | not measurable | — | — | — | — |

### Importance recall, d=2 (share of hindsight-important stories briefed)

| Arm | Estimate [95% CI] | Users | Units | Δ vs ref [95% CI] | p |
|---|---|---|---|---|---|
| `final-full` | 0.148 [0.104, 0.193] | 5 | 5 | — | — |
| `final-b1` | 0.222 [0.222, 0.222] | 5 | 5 | 0.074 [0.030, 0.119] | 0.124 |
| `final-b5` | not measurable | — | — | — | — |

### Human check: recall of Kate's Top stories, d=2 (share briefed)

| Arm | Estimate [95% CI] | Users | Units | Δ vs ref [95% CI] | p |
|---|---|---|---|---|---|
| `final-full` | 0.500 [0.425, 0.575] | 5 | 5 | — | — |
| `final-b1` | 0.500 [0.500, 0.500] | 5 | 5 | 0.000 [-0.075, 0.075] | 1.000 |
| `final-b5` | 0.000 [0.000, 0.000] | 5 | 5 | -0.500 [-0.575, -0.425] | 0.062 |

### Human check: recall of Kate's Top + Worth stories, d=2 (share briefed)

| Arm | Estimate [95% CI] | Users | Units | Δ vs ref [95% CI] | p |
|---|---|---|---|---|---|
| `final-full` | 0.210 [0.176, 0.243] | 5 | 5 | — | — |
| `final-b1` | 0.238 [0.238, 0.238] | 5 | 5 | 0.029 [-0.005, 0.062] | 0.386 |
| `final-b5` | 0.010 [0.000, 0.019] | 5 | 5 | -0.200 [-0.233, -0.167] | 0.062 |

### Topic entropy per 7-day window (bits)

| Arm | Estimate [95% CI] | Users | Units | Δ vs ref [95% CI] | p |
|---|---|---|---|---|---|
| `final-full` | 2.393 [2.136, 2.650] | 5 | 5 | — | — |
| `final-b1` | 2.168 [2.167, 2.169] | 5 | 5 | -0.225 [-0.482, 0.033] | 0.242 |
| `final-b5` | not measurable | — | — | — | — |

### Latent interests surfaced (share)

| Arm | Estimate [95% CI] | Users | Units | Δ vs ref [95% CI] | p |
|---|---|---|---|---|---|
| `final-full` | 0.100 [0.000, 0.300] | 5 | 5 | — | — |
| `final-b1` | 0.100 [0.000, 0.300] | 5 | 5 | 0.000 [-0.300, 0.300] | 1.000 |
| `final-b5` | 0.000 [0.000, 0.000] | 5 | 5 | -0.100 [-0.300, 0.000] | 1.000 |

### Brief length within ±20% of preferred

| Arm | Estimate [95% CI] | Users | Units | Δ vs ref [95% CI] | p |
|---|---|---|---|---|---|
| `final-full` | 0.400 [0.000, 0.800] | 5 | 30 | — | — |
| `final-b1` | 0.400 [0.000, 0.800] | 5 | 30 | 0.000 [0.000, 0.000] | 1.000 |
| `final-b5` | 0.000 [0.000, 0.000] | 5 | 30 | -0.400 [-0.800, 0.000] | 0.503 |

### Cost per user-day (USD, agent calls)

| Arm | Estimate [95% CI] | Users | Units | Δ vs ref [95% CI] | p |
|---|---|---|---|---|---|
| `final-full` | 0.080 [0.080, 0.080] | 5 | 5 | — | — |
| `final-b1` | 0.083 [0.083, 0.083] | 5 | 5 | 0.003 [0.003, 0.003] | 0.062 |
| `final-b5` | 0.083 [0.083, 0.083] | 5 | 5 | 0.003 [0.003, 0.003] | 0.062 |

