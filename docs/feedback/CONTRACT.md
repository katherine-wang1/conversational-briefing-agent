# Session feedback: contract (2026-11-30)

Kate wants to give spoken (or typed) feedback on a session and have it stored so it can be used to
improve the system: manually, or by a Claude Code session that proposes changes for her to review.
The app never changes its own code at runtime.

## Where feedback comes from

| `source` | How | `moment` |
|---|---|---|
| `button` | The feedback button (always in the menu and on the playing screen): the listener talks (browser speech-to-text) or types, then sends | `anytime`, or `brief_end` / `session_end` when opened from the cue |
| `voice` | Said mid-conversation ("that transition was forced"): the voice agent recognises feedback about the brief, the session or the app itself and calls the `session_feedback` tool instead of answering | `in_conversation` |

The cue is visual only, never spoken: a small "How was today's brief?" prompt when the brief finishes
playing (phase `open_floor`) and when the listener taps End. Ignoring it does nothing.

## REST

`POST /api/feedback` (auth as the other user routes)

```json
{"text": "The transitions felt forced", "brief_id": "br_…", "session_id": "se_…",
 "source": "button", "moment": "brief_end", "story_ref": null}
```

- `text` required, 1–4000 chars after trimming. `brief_id`, `session_id`, `story_ref` optional.
- `source` in `button | voice | typed`; `moment` in `anytime | brief_end | session_end | in_conversation`.
- Returns `201 {"id": "fb_…", "topic": "brief_writing" | … | null, "created_at": "…"}`.
- `brief_id` defaults to the user's latest brief if omitted.

`GET /api/feedback?brief_id=…` → `{"feedback": [ {id, text, source, moment, topic, brief_id, session_id,
story_ref, created_at} ]}`, newest first (all of the user's feedback when `brief_id` is omitted).

`topic` is set by code (keyword rules, no model call): `brief_writing`, `story_choice`, `length`,
`voice_answers`, `audio`, `speech_input`, `app`, or null.

## Storage

Table `session_feedback` (new migration, RLS: a user sees only their own rows, like `ratings`):
`id text pk, user_id uuid, brief_id text null, session_id text null, source text, moment text,
text text, topic text null, story_ref text null, status text default 'new' ('new' | 'reviewed'),
created_at timestamptz default now()`.

## Voice tool

`session_feedback(text, story_id?)`: `text` is the listener's feedback in their own words (lightly
cleaned, not summarised). The agent then says one short acknowledgement ("Got it, I've noted that.")
and goes on; it does not argue or promise a change.

## Report and review

- `scripts/feedback_report.py [--since DATE]` writes `docs/feedback/<date>/feedback.md`: each piece of
  feedback with its topic, the brief script, the conversation around it, and a pointer to the build trace.
- `docs/feedback/PROCESS.md`: how a Claude Code session works through new feedback: read the report,
  find the cause in prompts/config/code, propose and test changes (`scripts/rebrief.py`), commit on a
  branch for Kate's review, mark the feedback `reviewed`.
