# Updating interests by talking: contract (2026-12-01)

Kate wants to change her long-term interests without editing them one by one: by telling the voice
agent, or by saying/typing what to change on the Memory page. Both use the same backend.

## Change shape

```json
{"op": "add" | "remove" | "more" | "less" | "pin" | "unpin",
 "interest_id": "int_…" | null,          // existing interest (all ops except add)
 "label": "Enterprise AI startups",      // the user's words for it
 "kind": "topic" | "entity" | "keep_posted",
 "before": 0.45 | null, "after": 0.6 | null}   // weights, filled by the server for display
```

## REST

- `GET /api/memory/interests` (exists): `{interests: [...]}`.
- `POST /api/memory/interests/propose {"text": "drop robotics, more on enterprise AI, add FDE"}` →
  `{"changes": [Change…], "summary": "one spoken-style sentence"}`. A model call turns the text plus the
  current interests into changes (matching existing interests by meaning, not exact label). Nothing is
  saved. Unclear requests return `changes: []` with a summary asking what to change.
- `POST /api/memory/interests/apply {"changes": [Change…]}` → `{"interests": [...]}` after applying them
  as explicit changes through the memory rules engine (audit trail as for other explicit changes).

## Weights

An interest the user adds explicitly starts at least as strong as an onboarding interest (no weaker
than the user's median onboarding weight, default 0.5). "more"/"less" move a weight by the explicit
step; "remove" deletes it (and stops it coming back from implicit signals for a while, as
`stop_covering` does today).

## Voice

- The voice context lists the listener's interests (label, kind, weight as low/medium/high, pinned).
- Tool `update_interests(changes: [{op, label, interest_id?}])` applies changes directly (explicit) and
  returns the new list; the agent confirms in one sentence what changed. "What are my interests?" is
  answered from the context list, never from today's stories. The agent never says it has no memory of
  the listener's interests.

## Web

Memory page: a "Tell me what to change" box (mic + text). Send → `propose` → shows a before/after list
of the changes (each removable) → Apply → `apply` → list refreshes. Cancel discards.
