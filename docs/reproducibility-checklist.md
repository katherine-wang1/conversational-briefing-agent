# Reproducibility checklist (final submission)

What the course asks (final report, 5 of 25 points): the README must let a reader run the system and
reproduce our results. Graders will follow the README and run **one simple instance, such as a single
task or example from our evaluation**, to check that the system runs and behaves as the paper describes.
They will not rerun the full evaluation, so the quick start has to work out of the box.

Status at submission (2026-12-11): **done.** Three ways in, from least to most effort:

| Tier | Keys | What the reader does | Status |
|---|---|---|---|
| A. Paper tables | none | `scripts/eval_tables.sh`: every table rebuilt from the committed run records | done; matches `report/tables/` |
| A'. One eval example | OpenRouter | `scripts/eval_quickstart.sh run`: one simulated user × one collected day, graded | done (~2–4 min, $0.19) |
| B. Demo day (main quick start) | OpenRouter | `./scripts/dev.sh --demo`: onboard, brief, questions on 2026-12-03 (links; articles fetched on load) | done |
| C. Live | OpenRouter (+ Tavily, optional) | `./scripts/dev.sh`: today's news | works |

## Done

- [x] Demo-day mode: `DEMO_AT` puts the app on a fixed day (`app/common/clock.py`); no newsroom runs are
      scheduled; `search` uses only the shipped articles (`StoredDocumentsSearch`), even with a search key.
- [x] `scripts/demo_day.py export | load | info`; `./scripts/dev.sh --demo[=demo/<date>]` in its own
      database (`briefing_demo`) and audio folder. Tests: `tests/unit/platform/test_demo_day.py`.
- [x] **Links, not article text** (after the TA's advice; the repo stays public, no private variant):
      `articles.jsonl.gz` holds links + length/hash fingerprints; `load` fetches them with the agent's own
      `FetchTool`. Google News links ship as the publisher URL.
- [x] **2026-12-03 shipped** (3 digests, 80 stories, 96 notes, 385 links, reference brief; 440 KB). Load +
      fetch from a cloud container: **348 of 385** articles in 51 s, **11 of 12** the reference brief cites.
      Kate ran it with real models on her laptop: works.
- [x] **Article text stripped** from everything committed: `docs/` (2026-12-08, 1,595 values), then
      `eval/runs/`, the T3/T4 contexts, `docs/feedback`, `docs/smoke`, `report/failures` (2026-12-11,
      ~14,100 values: passages, note sources, search snippets); feed snippets in `eval/days/` cut to 300
      characters. Kept: scores, judgments, claims, our own summaries and notes, headlines, URLs, and the
      per-user feed summaries the T1 relevance metric matches on. Checked: every table rebuilds
      unchanged and `eval_quickstart.sh grade` prints the same output.
- [x] **Single eval example**: `scripts/eval_quickstart.sh run` (`eval/runner/manifests/quickstart.yaml`),
      tested from a cloud container with only an OpenRouter key (no search key): 1 user-day OK in ~2 min,
      $0.19, then graded.
- [x] **Paper tables from committed runs**: `scripts/eval_tables.sh` (no key, seconds).
- [x] **Python dependencies pinned**: `constraints.txt` (tested versions); `dev.sh` and the eval scripts
      install with `-c constraints.txt`, and `dev.sh` falls back to an unpinned install if a pin fails.
- [x] **README**: demo day as the quick start, "Type instead", reference-brief comparison, the eval
      example with expected numbers, table → command map, model IDs, costs and spend caps.

## Not done (deliberately)

- **Git history still has the old article text.** Removing it means rewriting `main` (`git filter-repo`)
  and force-pushing: Kate's call; not done.
- **No Docker/Windows path** for the app itself (`docker-compose.yml` runs Postgres only; `dev.sh` is
  bash). Windows users: WSL.
- Two tests fail on `main` and are explained in the report
  (`test_models_fall_back_to_dev_default_until_pinned`, `test_full_flow_onboarding_brief_session_over_websocket`).

## Known limits of demo mode (to mention in the README or paper)

- Model output isn't deterministic: a grader's brief should match the reference in stories and
  grounding, not word for word.
- The date is pinned in UTC (`DEMO_AT`'s date). For time zones far east of UTC the local date can roll
  to the next day late in the UTC day; Americas and Europe are fine.
- Articles are fetched live on load: paywalled, removed or edited pages differ from what the agent read
  that day (the load reports how many). The story notes keep their facts either way.
- An article that wasn't shipped (a link the agent finds but never fetched that day) is fetched live.
- Row timestamps the database stamps itself (`created_at`) stay real; only "what day is it" is pinned.
