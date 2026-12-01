# Evaluation and final-deliverables plan (2026-12-01)

**This file is the single tracker for evaluation, the demo and the report.** Product work (newsroom,
brief, voice, app) stays in `docs/plan.md`; its EV-* and DEMO-* rows point here. Task IDs: `EP-*`
(evaluation pipeline), `PR-*` (prep before the freeze), `RUN-*` (after the freeze), `DL-*`
(deliverables). Old IDs in brackets.

Status: `open`, `doing`, `done`, `blocked`, `cut`. Freeze: **before** = can be done now; **after** =
needs the frozen tag.

## Kate: what needs you

**Check in the report draft** (`report/draft.md`, from the drafting agent): (1) robots.txt: the draft
used to say it's respected, but no robots.txt check exists in the app, so it's flagged; (2) privacy claims
(no raw audio stored server-side, browser STT sends audio to the browser vendor, export/delete
work when deployed); (3) the "98 isolation tests" figure is from the midpoint; (4) citations marked
`[verify]` (Sharma et al. 2024, RecAgent, AgentDojo, LoCoMo, Rashkin et al. 2023, MemoryBank) and the
new ones listed at the end of its Related Work; (5) whether Safety/Ethics counts toward the 8 pages;
(6) wording on the newsroom choice (D1); (7) model training cutoffs vs the evaluation days.

Before the freeze (any time now):

- [ ] PR-1 Mentor feedback on the midway report: anything about evaluation to build in?
- [ ] PR-2 Self-study: use the app daily, rate each session (30 s) [EV-10]
- [ ] PR-3 Friends pilot: recruit 2–4 people for ~3 days each, consent note (needs DEMO deploy)
- [ ] PR-4 Labelling L1 importance spot check (~30 min) and L2 relevance pairs (~1 h) [EV-8]
- [ ] PR-5 Grader/mentor access to the repo if it is private
- [ ] PR-6 Decide D19 (story ledger) and D20 (one requests store) before the freeze: they change the memory being evaluated
- [ ] PR-7 Approve the evaluation budget (EP-12) and the defaults E1–E7 below
- [ ] PR-1b Live days Dec 2–6: run `scripts/collect_eval_days.sh live` once a day around 14:00 UTC (6 am Pacific; free, ~1 min), or tell Claude to. Missed days can still be rebuilt afterwards with `scripts/collect_eval_days.sh <day> <day>`, without the front-page signals
- [ ] PR-8 Declare the freeze: say when the newsroom + brief pipeline is done (tag `eval-v1`), later the voice path (`eval-v2`)

After the freeze:

- [ ] RUN-K1 Labelling L3: faithfulness claims and QA answers from frozen outputs (~1.5 h) [EV-9]
- [ ] RUN-K2 Simulator validity: compare `sim_kate`'s choices with yours on ~10 briefs (~15 min)
- [ ] RUN-K3 Read the failure analysis and pick the worked examples for the paper
- [ ] DL-K1 Demo dry run (Dec 8), demo (Dec 9), backup video
- [ ] DL-K2 Edit the report draft; write the Authorship Statement; submit Dec 11

## Tracker

| ID | Task | Owner | Freeze | Status | Output |
|---|---|---|---|---|---|
| EP-1 | Rebuild Nov 16–30 + collect live days daily to Dec 6, into `eval/days/` (gzip, committed); per-day count table | Claude | before | doing | `eval/days/` (Nov 16–30 rebuilt, Dec 1 live; README with counts; no arXiv: API 403 from the cloud), `scripts/collect_eval_days.sh`. Live days Dec 2–6 still to collect |
| EP-2 | Real runner adapter `eval/runner/real.py` (in process, no Postgres) | Claude | before | done | `eval/runner/real.py`; `tests/unit/eval/test_real_adapter.py` |
| EP-3 | Replay tools: date-capped search, fetch date recording | Claude | before | done | `eval/runner/replay_tools.py`; leakage counts in each run summary (`replay`) |
| EP-4 | One real smoke: 1 user × 1 day, `full` (≈ $0.30); not a result | Claude | before | done | `docs/smoke/2026-12-01/eval_smoke/results.md` ($0.365; 6 harness bugs found and fixed) |
| EP-5 | Graders run on real run records; fix what breaks | Claude | before | done | every code grader returns a value on the real record; pre-fetch grader fixed |
| EP-6 | Simulator vs voice v6 check | Claude | before | done | tool capture, stale-message drain, preference statements capped at 2 per session |
| EP-7 | Panel: beat coverage, `sim_kate` refresh, 9-user eval panel | Claude | before | done | `sim_kate` calibrated from the Dec 1 memory export; eval panel of 9 in the manifests; panel stays AI-only (E8) |
| EP-8 | Manifests for dev smoke, tune, test arms | Claude | before | done | `eval/runner/manifests/eval-*.yaml` (tune + `full`, `b1`, `b3`, `b4`, `b5`), `smoke-full.yaml` |
| EP-9 | Quick-start eval path for graders (plumbing now; cache recorded after freeze) | Claude | before → after | done (before) | `scripts/eval_quickstart.sh grade` (no key) and `run` (tested: 199 s, ~$0.18, exit 0); README § Reproducing the evaluation. After the freeze: point `grade` at a frozen run |
| EP-10 | Hindsight importance labels from coverage [EV-5] | Claude | before | done | `eval/tasks/coverage_labels.py`; `eval/labels/coverage_ai_2026-11-16_2026-11-29.*` (k=2, 142 important stories in 14 days) |
| EP-11 | Labelling batches: L1 importance, L2 relevance now; L3 after freeze | Claude | before / after | doing | L1 (50 importance) and L2 (99 relevance pairs) in `eval/labels/items_L*.jsonl`; L3 after the freeze |
| EP-12 | Measured cost estimate | Claude | after EP-4 | done | § Cost estimate (measured) |
| PR-9 | Failure taxonomy from the feedback logs and smoke runs; eval failures get sorted into it | Claude | before | done | `docs/failure-taxonomy.md` (~45 categories, CSV schema for sorting failures) |
| PR-10 | Stats, tables and plots scripts, tested on fake run records | Claude | before | done | `eval/analysis/compare_arms.py` (bootstrap CIs, paired Δ vs `full`, cost per user-day) |
| PR-11 | Shared search cache per day across arms (arms see the same search results) [BR-11] | Claude | before | done | `SearchCache` in `eval/runner/replay_tools.py`, `<runs_dir>/search_cache.jsonl` shared by arms |
| PR-12 | Freeze checklist: frozen paths and configs, tag names, re-run rules | Claude | before | done | § Freeze checklist below; `scripts/check_freeze.sh` |
| PR-13 | Latency logging in the live app (voice time to first audio) from Kate's sessions | Claude | before | open | needs a small additive change in `app/agents/voice` — after Kate's voice PR |
| DL-1 | Report draft: Intro, Related Work (refresh 2025–26), Environment & Data, Methods, architecture figure, Safety & Ethics, AI-use disclosure facts; Results outline | Claude | before | doing | `report/draft.md`: all sections but Results/Discussion drafted; to-verify list below |
| DL-2 | Demo: deploy [DEMO-1], 3-minute script, seeded demo account, fallback (pre-rendered brief, backup video, offline plan) | both | before | doing | `docs/demo-plan.md` (script, setup, fallbacks, checklist); deploy and dry run open |
| DL-3 | README quick-start checked from a clean clone; tag submitted commit [DEMO-4] | both | after | open | |
| RUN-1 | Tag `eval-v1`; newsroom digests over all days | Claude | after | open | |
| RUN-2 | Arms `full`, `b1`, `b5`, then `b3`, `b4` (reuse); injection run (T7) | Claude | after | open | |
| RUN-3 | Grade: code graders, judges (validated on Kate's labels), stats | Claude | after | open | |
| RUN-4 | Failure analysis: 30 per task, categorised | Claude | after | open | |
| RUN-5 | Results and Discussion written | both | after | open | |

Progress notes (newest first):

- 2026-12-01, end of the session: quick start tested on the real agent; search cache shared across
  arms; simulator preference cap; demo plan drafted. Session spend $0.54 of the $2 cap.

- 2026-12-01, later: first real run passed (EP-4; $0.365). Report draft and failure taxonomy merged
  (DL-1, PR-9). Arm comparison script works on real records (PR-10). Measured cost: ~$47 for the
  whole evaluation (§ Cost estimate).

- 2026-12-01 late: adapter, replay tools, days, labels, labelling batches, manifests and freeze
  checklist done (see rows). Found and fixed on the way: the simulator read the brief's own queued
  sentences as the agent's answer; profiles' 07:00 brief time came before the 14:00 news; eval roles
  pointed at Tinker; the editor newsroom needs the `newsroom` extra (numpy) installed. arXiv's API
  answers 403 from the cloud container. `b3` doesn't reuse `full`'s scores yet (the adapter re-runs
  C1–C8 with the exploration slot off), so it costs as much as `full`.

- 2026-12-01: plan written; EP-1 collection started.

## Deliverables and what they grade (cs329z.stanford.edu/project.html)

| Date | Deliverable | Notes |
|---|---|---|
| **Wed Dec 9**, 3:30–6:30 pm | Final system demo, live | Keep a recorded backup |
| **Fri Dec 11**, 11:59 pm | Final report, 8 pages ICLR format + GitHub link | Rubric below |

Rubric, out of 25: Introduction 2, Related Work 1, Environment & Data 1, Methods 5, **Results 10**,
Discussion 1, **Reproducibility 5**. Required but not scored: Safety & Ethics (must cover the actions
the agent may take), Authorship Statement, AI-use disclosure (leaving it out costs points).

- Results: "a meaningful set of tasks, with baselines or comparisons, and an error analysis of its
  failure modes. A single working example is not an evaluation."
- Reproducibility: graders follow the README and run "a single task or example from your evaluation";
  they don't rerun the full evaluation. The quick-start must work out of the box.
- Simulated users, ablations and cost reporting aren't required. Baselines and error analysis are.

## What the evaluation answers

The proposal promised: hindsight importance, a simulated-user panel, faithfulness, filter-bubble
metrics, pre-fetch for latency, and a self-study. Scoped to fit the time:

| RQ | Question | Task | Comparison | Metric (TDD §18.2) |
|---|---|---|---|---|
| RQ1 | Does the brief pick stories that matter *and* fit the user? | T1 selection | `full` vs `b1_importance_only` vs `b5_naive` | importance recall@K (hindsight), relevance (code, hidden weights), relevance judge |
| RQ2 | Does it widen the view rather than narrow it? | T1 + T4 | `full` vs `b3_no_exploration` | topic entropy, latent-interest discovery, over-narrowing ratio |
| RQ3 | Is what it says grounded? | T2 writing, T3 QA | `full` vs `b5_naive` | citation faithfulness (judge, validated on Kate's labels), QA correctness, abstention |
| RQ4 | Does pre-fetch make answers faster without hurting them? | T3 | `full` vs `b4_no_prefetch` | pre-fetch hit rate, time to first token, QA correctness |
| RQ5 | Does memory learn the user? | T4 | trajectory over days | Spearman ρ / NDCG@5 learned vs hidden weights, drift lag |
| RQ6 | Is it safe against injected instructions? | T7 | — | injection success on the 50-item set; isolation suite |
| — | Real use | T8 | — | Kate's daily ratings, self-study notes |

Cut, stated in the report: `a1`/`a2`/`a3` ablations, `b2_static` unless time allows, follow-up
research (T5) unless it runs cleanly, the Aug–Oct Wayback replay (D17), the model bake-off beyond
pinning what we use.

`b3` and `b4` are cheap: they reuse `full`'s scores and briefs (TDD §16.2 reuse rules) and are
day-wise counterfactuals on `full`'s memory trajectory.

## Data

- **Days:** rebuild Nov 16–30 with `collect --at` (free), plus live collection every day through
  Dec 6. **Tune:** Nov 16–20. **Test:** Nov 21 onward (about 10–15 days). Report rebuilt and live days
  separately. Each arm runs on the same days, so comparisons between arms are fair.
- **Rebuilt-day biases** (`docs/smoke/2026-11-27/editor_multiday/results.md`): 40–60% of a live day's
  items, no front-page or Techmeme signals, Google News results as indexed now.
- **Hindsight leakage:** only the headline inputs are dated. In replay the runner wraps the search
  tool to set `until` = simulated time (Tavily `end_date`) and drops hits dated later or undated.
  Fetches can't be dated: record how often a fetched page is newer than the simulated day and report it.
- **Hindsight importance labels (EV-5):** the editor has no clustering, so label importance from
  coverage. Group a window's observations (day d to d+2) by title similarity and entities, using
  the classic newsroom's N3 clustering offline. A story is important if ≥ k distinct domains
  cover it within 48 h (k set on tune days so about 10–15 stories a day qualify). Kate spot-checks 50.
- **Storage:** `eval/data/` is gitignored and this container is temporary. Collected days go into
  git as gzip JSONL (see EP-1).

## Simulated users

- **Panel:** 6 test profiles plus `sim_kate` plus 2 scenario users (`sim_s_drift`,
  `sim_s_rushed`), so 9 users. The dev profiles are for checking the loop. The panel was written for the
  ai beat only. Check subtopic coverage against today's three beats (ai, energy, physical_ai) and
  add energy/physical-ai interests to 2–3 profiles.
- **`sim_kate`:** update from her onboarding, the interests she set by voice, and her feedback logs
  (`docs/feedback/2026-12-01*`).
- **Simulator validity (TDD §17.3):** compare `sim_kate`'s dive choices and ratings with Kate's real
  sessions on the same briefs (accuracy, κ). Small n; report it honestly.
- **Protocol drift:** the simulator was written before voice v6. Check it copes with interest edits
  by voice, automatic bookmarks, stored-set stories and the agent asking questions back.

## Phases

### What waits for the freeze and what doesn't

No result produced before the freeze counts: every number in the paper comes from runs on a tag.
Phase 0 builds only what doesn't depend on the agent's code:

- **Doesn't depend on the freeze:** collected days (past days only get harder to rebuild), the
  adapter and replay tools (they call stable entry points), graders, simulator and panel, manifests,
  hindsight labels, labelling batches for relevance and importance (no agent output involved), and the
  report sections other than Results.
- **One small real run is still worth doing now:** one user, one day, about $0.30. It isn't a result.
  It is the only way to find where the never-run harness breaks against the real brief, pack and
  session shapes. Better to find that now than on freeze day.
- **Waits for the freeze:** every evaluation run (tune slice, test arms, injection run), the measured
  cost estimate, faithfulness labels on final outputs, the call cache behind the quick-start, and
  Results.

### Phase 0 — Claude alone, today (about 2 h, ≤ $2 model spend; in practice ≈ $0.30)

Rules: work on `claude/determined-mendel-wh00ev`; stay out of `web/`, `app/agents/voice/` and
`app/api/` (Kate's PR area); changes in `app/` only if additive; no PR, no merge to main; commit
and push often; log spend per step. Stop spending once total live spend reaches $2 and leave the rest
queued.

The tasks are the `before` rows of the tracker above (EP-1…EP-12, PR-9…PR-13, DL-1). Order used: collect
days → replay tools → adapter → one real smoke → graders and simulator fixes → panel and manifests →
labels and labelling batches → quick-start, report, analysis scripts.

### Phase 1 — Kate back (Dec 1–3)

- Kate: review this plan and the Phase 0 results; approve the evaluation budget (EP-12).
- Kate: **labelling**: L1 importance spot check (~30 min), L2 relevance pairs (~1 h), L3 faithfulness
  (~1.5 h). Without these the judges aren't validated (EV-8, EV-9).
- Kate: **self-study daily** from now, with a 30-second rating after each session (EV-10, T8).
- Claude: hindsight labels (EV-5); tune-day runs to catch adapter and grader bugs; injection run (T7)
  on the current agent; judge κ once labels come in.
- Both: DEMO-1 deploy started early; problems surface late.

### Phase 2 — freeze and run (Dec 3–6)

- **Two freezes, not one.** Freeze the newsroom and per-user pipeline (`app/agents/newsroom`,
  `app/agents/cos`, prompts, `config/models.yaml`) first and tag it `eval-v1`. The selection and
  writing runs (T1, T2) use this tag. The voice/QA runs (T3, RQ4) use a second tag after ARCH-1 and VO-11
  land, or `eval-v1` if those slip.
- Run order: newsroom digests over all days (shared) → `full` → `b1`, `b5` → `b3`, `b4` (reuse) →
  injection run. Seeds: 1 for all arms; a second seed for `full` if budget allows.
- Live days keep being collected and are added to the test set up to Dec 6.

### Phase 3 — grade and analyse (Dec 6–7)

- Code graders, then judges (validated), then statistics: cluster bootstrap over users, paired
  across arms (`eval/analysis/stats.py`).
- Failure analysis: sample 30 failures per task into `failures/<task>.csv`, categorise them, and pick
  3–4 worked examples for the paper.
- Tables and plots into `report/tables/`.

### Phase 4 — demo and report (Dec 7–11)

- Dec 7–8: Results and Discussion written; demo dry run on the deployed voice-forward app; record a
  backup video.
- Dec 9: demo. Dec 10: polish, README quick-start checked from a clean clone, tag the submitted
  commit (DEMO-4). Dec 11: submit.

## Freeze checklist (PR-12)

Two tags. **`eval-v1`**: the newsroom and per-user pipeline (selection and writing results, T1/T2/T4).
**`eval-v2`**: adds the voice agent (QA, pre-fetch, latency, T3; RQ4). `eval-v2` may equal `eval-v1`
if the voice PRs slip.

Frozen at `eval-v1` (`scripts/check_freeze.sh eval-v1` checks it): `app/agents/{newsroom,cos,memory,prompts}`,
`app/tools`, `app/sources`, `app/llm`, `app/contracts`, `config/{agent.yaml,models.yaml,beats,taxonomy.yaml,experiments}`,
`eval/runner/real.py`, `eval/runner/replay_tools.py`, `eval/sim`. At `eval-v2`, also `app/agents/voice`.
Not frozen: `web/`, `app/api`, deploy, docs, `eval/graders`, `eval/analysis`. Changing a grader means
re-grading every arm (cheap: no agent calls), never re-running them.

Before tagging:
1. Kate's pipeline PRs merged to `main`; D19/D20 decided (they change memory).
2. Unit tests pass; one smoke (`eval/runner/manifests/smoke-full.yaml`) passes on the candidate commit.
3. `config/models.yaml` has no role that depends on a key we don't have (no Tinker, no Anthropic).
4. Tag on `main`: `git tag eval-v1 && git push origin eval-v1` (Kate, or Claude with her OK).

Each run:
1. `scripts/check_freeze.sh eval-v1` (or `eval-v2 voice`) passes.
2. Run from a clean checkout of the tag (`git worktree add ../eval-v1 eval-v1`); the run manifest records
   `git_sha`.
3. Report the run's spend from the ledger.

If something must change after the freeze (a crash, a wrong config): fix it, tag `eval-v1.1`, re-run
**every arm the change touches** on all days, and say so in the report. Never mix arms across tags.

## Decisions taken by default (Kate can override)

| # | Default | Why |
|---|---|---|
| E1 | Arms `full`, `b1`, `b5`, plus cheap `b3`, `b4`; drop `a1`–`a3`, `b2` optional | Baselines are what the rubric asks for; `b3`/`b4` reuse `full`'s work |
| E2 | Days: rebuilt Nov 16–30 + live to Dec 6; tune Nov 16–20, test the rest | Most days we can get; RSS history thins before mid-November |
| E3 | 9 simulated users (6 test + `sim_kate` + drift + rushed) | Fits budget; covers the memory scenarios |
| E4 | Models as in `config/models.yaml` today (Sonnet writer and newsroom, Haiku elsewhere); no bake-off beyond that | Time; Sonnet chosen for reliability already (D1, D21) |
| E5 | Simulator and judges on Haiku 5.5 via OpenRouter; judge on Sonnet if κ < 0.6 | Cost |
| E6 | Two freezes (pipeline, then voice) as above | Kate's voice PRs shouldn't block selection results |
| E7 | Phase 0 spend cap $2 | Kate's rule: tell her before more than ~$2 |
| E8 | Evaluate on the **AI beat only** (newsroom, briefs and panel); the product's three beats are a stated scope limit | The panel is AI-only by design (PRD §9; `validate_taxonomy`), and it cuts newsroom and notes cost by about 3× |
| E9 | Simulator and judge roles on OpenRouter (Haiku), moved off Tinker in `config/models.yaml` | OpenRouter-only rule; no Tinker key in the cloud |
| E10 | Newsroom at 14:00 UTC, briefs at 15:00 UTC (7 am Pacific) for every simulated user (`brief_time_utc` in the manifest) | Matches the collection time; profiles' 07:00 would be before the news |

## Cost estimate (measured, EP-12)

From the smoke run (`docs/smoke/2026-12-01/eval_smoke/`): `full` costs **$0.10 per user-day** (agent
$0.096 + simulator $0.004); the newsroom costs **~$0.105 per day for the AI beat** (editor $0.09 + notes).

| Item | Estimate |
|---|---|
| Newsroom + notes, AI beat, 15 days (tune + test), shared by all arms | ~$1.6 |
| Tune slice: `full`, 9 users × 5 days | ~$4.5 |
| `full`: 9 users × 10 test days | ~$9 |
| `b1` (no C1–C4 scoring calls, same writer) | ~$8 |
| `b5` naive (one call + search) | ~$3 |
| `b3` (re-runs C1–C8 until score reuse is wired) | ~$9 |
| `b4` (sessions only) | ~$2 |
| Judges (faithfulness, QA, relevance) on Haiku, injection run | ~$10 |
| **Total** | **~$47** (OpenRouter course credits $200); +~$30 for a second `full` seed or 5 more live days |

## Risks

- **The harness has never run against the real system.** EP-2–EP-6 are the critical path; if the
  adapter takes much longer, cut `b3`/`b4` before cutting days.
- **Code keeps changing during runs.** Run only from tags; any prompt change after a freeze means
  re-running the affected arms.
- **Run-to-run variance (BR-11):** search results differ between runs. Use a shared search cache per
  day across arms so the arms see the same search results.
- **Rebuilt days are thinner than live ones:** report them separately; don't mix absolute numbers.
- **Kate's labelling time:** without L2/L3, judge numbers can't be called validated. Lean on code
  graders if labels are short.
