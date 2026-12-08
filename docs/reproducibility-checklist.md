# Reproducibility checklist (final submission)

What the course asks (final report, 5 of 25 points): the README must let a reader run the system and
reproduce our results. Graders will follow the README and run **one simple instance, such as a single
task or example from our evaluation**, to check that the system runs and behaves as the paper describes.
They will not rerun the full evaluation, so the quick start has to work out of the box.

Plan: three ways in, from least to most effort.

| Tier | Keys | What the reader does | Status |
|---|---|---|---|
| A. Paper tables | none | rebuild every table and figure from committed run records | not started |
| B. Demo day (main quick start) | OpenRouter | `./scripts/dev.sh --demo`: onboard, brief, questions on a shipped day (links; articles fetched on load) | mechanism done, no day shipped |
| C. Live | OpenRouter (+ Tavily, optional) | `./scripts/dev.sh`: today's news | works |

Plus a one-command **single eval instance** (one panel profile × one day) that prints its grader
scores next to the paper's number for that cell.

## Done (2026-12-06)

- [x] Demo-day mode: `DEMO_AT` puts the app on a fixed day (`app/common/clock.py`); no newsroom runs are
      scheduled; briefs and dates use that day; `search` uses only the shipped articles
      (`StoredDocumentsSearch`), even when a search key is set (live search would leak later news).
- [x] `scripts/demo_day.py export | load | info`: ship one day's shared news as `demo/<date>/`
      (digests, entries, stories, notes, documents, passages; optional reference brief).
- [x] `./scripts/dev.sh --demo[=demo/<date>]`: loads the day, skips the Tavily prompt, starts in demo mode.
- [x] Tests: `tests/unit/platform/test_demo_day.py` (clock, scheduler, export→load round trip, search).
- [x] **Links, not article text** (2026-12-08, after the TA's advice: public repo → be careful with
      copyright; keep the demo close to the real agent). `export` ships article links with a length +
      hash fingerprint (`articles.jsonl.gz`); `load` fetches them with the agent's own `FetchTool` and
      reports how many it got and how many changed. Google News links ship as the publisher URL.
      Decided: the repo stays public, and no article text ships (no private-repo variant).
- [x] Demo mode runs in its own database (`briefing_demo`) and audio folder, so it never touches the
      live `briefing` database; `--demo --reset` wipes only the demo database.
- [x] Fetch probe on the real 2026-12-03 links (from `docs/feedback/2026-12-03-run5`), from a cloud
      container, five days later: **19 of 23** articles the brief cited and **60 of 81** links overall
      fetched, in 18 s. Failures: HTTP 401/403 from paywalled or bot-blocking sites (Reuters, FT,
      Axios) and Google News redirect links (now shipped as publisher URLs, so this should improve).
- [x] Smoke-tested with a synthetic day and placeholder agents: onboarding → brief dated the demo day,
      built from the shipped digests, with no newsroom job queued. **Not yet run with real models on a
      real exported day.**

## Can do now (doesn't depend on the final agent)

- [ ] **Pin Python dependencies.** There is `web/package-lock.json` but no Python lockfile; `pip install
      -e .` resolves fresh each time. Generate one (e.g. `uv pip compile pyproject.toml -o requirements.lock`)
      and have `dev.sh` install from it.
- [ ] **Docker path for non-Mac/Linux graders.** `docker-compose.yml` only runs Postgres and `dev.sh` is
      bash-only. Add `app` + `worker` services (the `Dockerfile` exists) so `docker compose up` works on
      Windows; or document WSL.
- [x] **2026-12-03 exported** (Kate's laptop, 2026-12-08) and checked from a cloud container: 3 digests
      (80 stories), 96 notes, 385 article links, reference brief; 440 KB. No article text: article
      rows hold links + fingerprints, reference passages are empty, and note source snippets were
      stripped (export now does this too). Load + fetch: **348 of 385** articles in 51 s (37 failed: 24
      HTTP 403, 13 timeouts/connection errors); **11 of 12** articles the reference brief cited. At
      DEMO_AT the app sees all three digests and search returns that day's articles (now de-duplicated:
      a Google News link and its publisher URL used to show up twice).
- [ ] **Dry run with real models on 2026-12-03** (Kate's laptop): `git pull`, then `./scripts/dev.sh --demo`
      (its own database: the live one is untouched), onboard with the reference interests, and compare the
      brief to `demo/2026-12-03/reference/brief.md`. Tests the whole path with real models.
- [x] **Article text stripped from committed docs** (2026-12-08): 1,595 values in 74 files under `docs/`
      set to "" (article passages in source packs and answers, story-note source snippets, publisher RSS
      snippets, per-user story summaries copied from articles, EventRegistry article bodies). Kept: our
      own scripts, note facts and summaries, headlines, URLs. Left as is: a few note facts and brief
      sentences that closely paraphrase an article sentence.
- [ ] **Git history still has the old text.** Stripping changes the current files only. Removing it from
      history means rewriting `main` (e.g. `git filter-repo`) and force-pushing: Kate's call.
- [ ] **Single-instance eval command.** Something like
      `python -m eval.runner --manifest eval/runner/manifests/quickstart.yaml`: one profile, one day, the
      demo day's data, prints grader scores. Ideally it reuses the demo day so it needs only OpenRouter.
- [ ] **Commit eval outputs.** `eval/runs/` is in `.gitignore`. Decide which run records ship (e.g.
      `results/` with JSONL records + grader outputs) and add a `make tables` / `python -m eval.analysis`
      command that regenerates every paper table and figure from them with no keys.

## After the agent is final and the evals have run

1. [ ] **Choose the demo day: a day from the eval test set**, built with the **final** newsroom and
       notes prompts. If the newsroom changes after the export, export again.
2. [ ] **Don't wipe the database that has that day** (`./scripts/dev.sh --reset`) before exporting.
3. [ ] **Export it** from that machine, with a test account's brief as the reference:
       `scripts/demo_day.py export --date <day> --reference-user <test uuid>`. Check the size (target
       ≲ 10 MB) and commit `demo/<day>/`.
4. [ ] **Pick the reference profile**: one of the 18 panel profiles, and put its onboarding text in the
       README ("paste this"), so a grader's brief is comparable to `demo/<day>/reference/brief.md` and to
       the paper's example.
5. [ ] **Clean-clone test**: fresh clone, fresh machine or cloud session, only an OpenRouter key:
       `./scripts/dev.sh --demo` → onboard → brief → typed question → spoken answer with sources. Time
       each step and record the cost; put the numbers in the README (replacing the "1–2 minutes" guess).
       Ideally also have someone outside the team follow the README.
6. [ ] **README rewrite** around reproducibility:
       - top: what it is, then **Quick start = demo day** (one key, under 5 minutes, expected output);
       - **Reproduce the paper**: each table and figure → command → committed output (tier A), and
         the single-instance command;
       - live mode (tier C) and manual setup after that;
       - remove the "Work in progress" note in the demo-day section;
       - costs, spend cap (`LLM_SPEND_CAP_USD=2` by default), and "Type instead" for graders without a mic.
7. [ ] **Record exact model IDs and the date** (from `config/models.yaml`) in the README and paper, plus
       what to do if OpenRouter retires one (which role, which fallback).
8. [ ] **Tag the submission** (e.g. `v1.0-submission`) and link the tag from the README and the paper, so
       the code the graders run matches the paper.
9. [ ] **Paper**: Environment & Data describes the demo day and the eval days; Safety & Ethics covers
       copyright (we ship links and our own summaries, not article text), data from live feeds, and what
       actions the agent can take.
10. [ ] **Re-run the fetch probe on the final day** just before submission
       (`demo_day.py load ... --dsn <scratch db>`) and put the "N of M articles" number in the README.
       If too many fail, pick another eval day whose sources are less paywalled.

## Known limits of demo mode (to mention in the README or paper)

- Model output isn't deterministic: a grader's brief should match the reference in stories and
  grounding, not word for word.
- The date is pinned in UTC (`DEMO_AT`'s date). For time zones far east of UTC the local date can roll
  to the next day late in the UTC day; Americas and Europe are fine.
- Articles are fetched live on load: paywalled, removed or edited pages differ from what the agent read
  that day (the load reports how many). The story notes keep their facts either way.
- An article that wasn't shipped (a link the agent finds but never fetched that day) is fetched live.
- Row timestamps the database stamps itself (`created_at`) stay real; only "what day is it" is pinned.
