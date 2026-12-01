"""Voice tool specs (TDD §12.4). The voice agent can only search, read a stored story's note,
bookmark, save, note preferences, change the listener's interests list when asked (explicit edits
through the memory rules), record session feedback and navigate: it can't send messages, set
weights, or browse."""

from __future__ import annotations

from app.config import loader
from app.contracts.tools import ToolSpec

PREFERENCE_KINDS = [
    "more_like",
    "less_like",
    "stop_covering",
    "keep_posted",
    "delivery_feedback",
    "time_available",
]
NAV_ACTIONS = ["resume_brief", "skip_story", "next_story", "repeat", "end_session"]
INTEREST_OPS = ["add", "remove", "more", "less", "pin", "unpin"]
MAX_INTEREST_CHANGES = 10

_story = {"type": "string", "description": "story_id from the brief or the stored stories list"}

VOICE_TOOLS: list[ToolSpec] = [
    ToolSpec(
        name="quick_search",
        description="Fast search for something the brief's corpus doesn't cover. Max 2 per turn.",
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string"}, "story_id": _story},
            "required": ["query"],
        },
    ),
    ToolSpec(
        name="get_story",
        description=(
            "Details (cited facts, context, why it matters) for one story from the STORED STORIES list,"
            " especially one the brief didn't cover. Call it before explaining such a story."
        ),
        parameters={
            "type": "object",
            "properties": {
                "story_ref": {"type": "string", "description": "story_id from the STORED STORIES list"}
            },
            "required": ["story_ref"],
        },
    ),
    ToolSpec(
        name="bookmark_question",
        description="Save the listener's question for follow-up research before the next brief.",
        parameters={
            "type": "object",
            "properties": {"question": {"type": "string"}, "story_id": _story},
            "required": ["question"],
        },
    ),
    ToolSpec(
        name="save_for_later",
        description="Save a story from today's brief for later.",
        parameters={"type": "object", "properties": {"story_id": _story}, "required": ["story_id"]},
    ),
    ToolSpec(
        name="note_preference",
        description="Record a preference the listener expressed.",
        parameters={
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": PREFERENCE_KINDS},
                "value": {
                    "type": "string",
                    "description": "the preference in the listener's words, or seconds",
                },
                "story_id": _story,
            },
            "required": ["kind", "value"],
        },
    ),
    ToolSpec(
        name="update_interests",
        description=(
            "Change the listener's long-term interests list when they ask: add a topic, remove one,"
            " more or less of one, pin or unpin. Applies at once and returns the new list."
        ),
        parameters={
            "type": "object",
            "properties": {
                "changes": {
                    "type": "array",
                    "maxItems": MAX_INTEREST_CHANGES,
                    "items": {
                        "type": "object",
                        "properties": {
                            "op": {"type": "string", "enum": INTEREST_OPS},
                            "label": {
                                "type": "string",
                                "description": "the interest in the listener's words, or its listed label",
                            },
                            "interest_id": {
                                "type": "string",
                                "description": "id from LISTENER'S INTERESTS, for an existing interest",
                            },
                            "kind": {"type": "string", "enum": ["topic", "entity", "keep_posted"]},
                            "subtopic": {
                                "type": "string",
                                "enum": [*sorted(loader.taxonomy().ids), "other"],
                                "description": "closest subtopic, for a new interest",
                            },
                        },
                        "required": ["op", "label"],
                    },
                }
            },
            "required": ["changes"],
        },
    ),
    ToolSpec(
        name="session_feedback",
        description=(
            "Record the listener's feedback about the brief, this session or the app itself (not a"
            " question about the news). Then acknowledge it in one short sentence and carry on."
        ),
        parameters={
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "the listener's own words, lightly cleaned, not summarised",
                },
                "story_id": _story,
            },
            "required": ["text"],
        },
    ),
    ToolSpec(
        name="navigate",
        description="Control the brief: resume it, skip or move to the next story, repeat, or end.",
        parameters={
            "type": "object",
            "properties": {"action": {"type": "string", "enum": NAV_ACTIONS}, "story_id": _story},
            "required": ["action"],
        },
    ),
]
