# Demo days

Each folder `demo/<date>/` is one day of shared news, frozen so that anyone can run the agent on it
with only an OpenRouter key: `./scripts/dev.sh --demo` (the newest day) or
`./scripts/dev.sh --demo=demo/<date>`.

```
demo/<date>/
  manifest.json              date, DEMO_AT, digest per beat, row counts
  tables/<table>.jsonl.gz    digests, digest_entries, stories, story_notes, documents, passages
  reference/brief.{json,md}  optional: the brief a test account got that day, for comparison
```

**What's in it.** Only shared, user-independent newsroom data: each beat's digest, the story notes,
and the articles fetched that day (`documents`, `passages`). There is no user data, except the
optional reference brief, which is exported only from a test account.

**How it runs.** `DEMO_AT` (from the manifest) puts the app on that day (`app/common/clock.py`):
the date is always the demo date, and the time is never earlier than the last shipped item. No
`newsroom_run` is scheduled, article fetches hit the shipped documents (the fetch cache), and `search`
looks only in the shipped articles (`StoredDocumentsSearch`), even when a search key is set.

**Making one** (on the machine that ran the agent that day, after the newsroom and a test account's
brief have finished):

```bash
.venv/bin/python scripts/demo_day.py export --date 2026-12-03 --reference-user <test-account-uuid>
.venv/bin/python scripts/demo_day.py info demo/2026-12-03
```

`--at <time>` freezes the day earlier than its end (by default, every digest, note and article up to
23:59:59 UTC that day). Loading (`scripts/demo_day.py load`) is idempotent.
