# Demo days

Each folder `demo/<date>/` is one day of shared news, frozen so that anyone can run the agent on it
with only an OpenRouter key: `./scripts/dev.sh --demo` (the newest day) or
`./scripts/dev.sh --demo=demo/<date>`.

```
demo/<date>/
  manifest.json              date, DEMO_AT, text mode, digest per beat, counts
  tables/<table>.jsonl.gz    digests, digest_entries, stories, story_notes
  articles.jsonl.gz          the articles read that day: url, title, dates, text length and hash
  reference/brief.{json,md}  optional: the brief a test account got that day (passage text removed)
```

**What's in it.** Only shared, user-independent newsroom data: each beat's digest (headlines and our
summaries), the story notes (our summaries; source snippets of at most a few hundred characters) and
**links** to the articles. No article text is shipped (the repository is public). There is no user
data, except the optional reference brief, which is exported only from a test account.

**Loading.** `scripts/demo_day.py load` (run by `./scripts/dev.sh --demo`) loads the tables, then
fetches every article with the agent's own fetch tool (`FetchTool`, as in a live run), 8 at a time,
and prints how many it got and how many differ from what the agent read that day (by length and
hash). Google News links ship as the publisher URL they resolved to that day. The full report goes to
`var/demo-fetch-<date>.json`. Reruns fetch only what is still missing.

**How it runs.** `DEMO_AT` (from the manifest) puts the app on that day (`app/common/clock.py`):
the date is always the demo date, and the time is never earlier than the last shipped item. No
`newsroom_run` is scheduled, article fetches hit the stored articles, and `search` looks only in that
day's articles (`StoredDocumentsSearch`), even when a search key is set.

**Private repository instead.** `export --text full` ships the article text too (`documents`,
`passages`), so loading needs no fetching and nothing can go missing. Use it only if the repository is
private and shared with course staff.

**Making one** (on the machine that ran the agent that day, after the newsroom and a test account's
brief have finished):

```bash
.venv/bin/python scripts/demo_day.py export --date 2026-12-03 --reference-user <test-account-uuid>
.venv/bin/python scripts/demo_day.py load demo/2026-12-03 --dsn <a scratch database>   # check fetching
.venv/bin/python scripts/demo_day.py info demo/2026-12-03
```

`--at <time>` freezes the day earlier than its end (by default, every digest, note and article up to
23:59:59 UTC that day). Loading (`scripts/demo_day.py load`) is idempotent.
