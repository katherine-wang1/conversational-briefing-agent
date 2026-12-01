# Working through session feedback

How a Claude Code session turns Kate's stored feedback (`session_feedback`, see `CONTRACT.md`) into
proposed changes for her to review. The app never changes itself: feedback only ever leads to a
branch with a diff that Kate reads and merges (or not).

## Rules

- **Never change code, prompts or config at runtime from feedback.** Every change goes through a
  branch, tests and Kate's review. Nothing in the app reads `session_feedback` to adjust itself.
- **Keep the evaluated setup replayable.** Changes go into versioned files (prompts in
  `app/agents/prompts/` and `app/agents/voice/prompts/` with a bumped `version:`, settings in
  `config/agent.yaml`, code), never into the database or ad hoc environment overrides, so the same
  agent code can be replayed over the archive. Don't touch the frozen archive, labels or graders to
  make feedback go away.
- **No Anthropic API key.** Models go through OpenRouter only. Run project code with
  `env -u CLAUDE_API_KEY -u ANTHROPIC_API_KEY`.
- **Spend.** One per-user rebuild (`scripts/rebrief.py`) costs about $0.10–0.15. Report the cost of
  every run you make. Tell Kate and wait for her go-ahead before anything that would take the
  session's total spend over about $2 (for example a newsroom run or a batch of rebuilds).
- **Minimal changes.** Fix the cause the evidence shows, in the smallest place that fixes it. One
  piece of feedback is one data point: don't rewrite a prompt around a single complaint, and say so
  when the evidence is too thin to act on.

## Steps

1. **Run the report** (reads the local database, costs nothing):

   ```sh
   env -u CLAUDE_API_KEY -u ANTHROPIC_API_KEY .venv/bin/python scripts/feedback_report.py
   # options: --since YYYY-MM-DD   --user <uuid> (default: the dev-bypass user)
   ```

   It writes `docs/feedback/<today>/feedback.md` (or `feedback-2.md`, … if one exists): every item
   with status `new` (text, source, moment, topic, time), grouped by brief, with the brief's spoken
   script, the session's conversation (the last turn before each item is marked) and the trace path.
   Run it **before** any `rebrief.py`: rebuilding deletes today's brief and its sessions, and the
   report is then the only record of what the feedback was about (the trace file stays).

2. **Read the evidence** for each item:
   - the report itself: what was said, and where in the brief or conversation;
   - the build trace (`var/traces/cos/<brief_id>.json`, path in the report): each step's inputs,
     model output and the code steps (C7 notes, C8 claim check and what it dropped or rewrote);
   - the prompts that produced it: `app/agents/prompts/cos.*.md` for the brief,
     `app/agents/voice/prompts/voice.turn.md` for answers in conversation,
     `app/agents/prompts/newsroom.*.md` for story choice and notes;
   - `config/agent.yaml` (lengths, budgets, selection settings) and the code around the step;
   - for more context on a day, `scripts/export_debug.py --date <date>` (digests, notes, logs).

   The `topic` is a keyword guess (`app/feedback.py`); go by the text.

3. **Find the cause.** Name the step and the file: a prompt instruction (or a missing one),
   a config value, selection logic, the claim check, the voice prompt, the web app, speech input or
   TTS. Some feedback has no fix in this repo (an outlet's paywall, a quiet news day); say so.

4. **Propose minimal changes** on a new branch (`feedback/<date>-<short-name>`). Bump the
   `version:` of any prompt you edit. Note which feedback ids each change addresses.

5. **Test.**
   - Brief changes: rebuild today's brief from the stored news and compare the script:

     ```sh
     env -u CLAUDE_API_KEY -u ANTHROPIC_API_KEY .venv/bin/python scripts/rebrief.py
     ```

     One run is about $0.10–0.15; report each run's cost. Compare the new script with the one in
     the report.
   - Voice prompt changes: replay the conversation turns from the report by hand or with a unit
     test using the scripted model; no live calls are needed to check tool handling.
   - Always run the unit tests (and ruff on the files you touched):

     ```sh
     env -u CLAUDE_API_KEY -u ANTHROPIC_API_KEY .venv/bin/python -m pytest -q tests/unit
     .venv/bin/ruff check <files>
     ```

6. **Commit on the branch for Kate's review.** Do not merge or push to main. The commit message
   (or a short note next to the report, `docs/feedback/<date>/review.md`) lists each feedback id,
   the cause found, the change made (or why none), test results and the money spent.

7. **Mark the items reviewed**, only the ones you actually worked through:

   ```sh
   env -u CLAUDE_API_KEY -u ANTHROPIC_API_KEY .venv/bin/python scripts/feedback_report.py \
     --mark-reviewed-from docs/feedback/<date>/feedback.md
   ```

   This marks exactly the ids listed in that report, so feedback that arrived while you worked stays
   `new` for next time. (`--mark-reviewed` instead writes a fresh report and marks everything in it.)
