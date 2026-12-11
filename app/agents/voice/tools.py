"""Voice tool specs (TDD §12.4). The voice agent can only search, read a stored story's note,
bookmark, save, note preferences, change the listener's interests list when asked (explicit edits
through the memory rules), record session feedback and navigate: it can't send messages, set
weights, or browse."""

from __future__ import annotations

from app.agents.voice.dialogue import NAV_ACTIONS, OFFER_ACTIONS
from app.config import loader
from app.contracts.tools import ToolSpec

# How the brief is delivered, never what it covers: anything about topics, stories or entities the
# listener wants more or less of is an interests change (update_interests), the one tool for that state
# (Option A, docs/design/agent-root-causes.md, cluster 3). The old more_like / less_like / stop_covering /
# keep_posted kinds made the same change a second way.
PREFERENCE_KINDS = ["delivery_feedback", "time_available"]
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
        description=(
            "Record how the listener wants the brief delivered (not what it covers): delivery_feedback"
            ' ("shorter", "more numbers", "slower") or time_available (value in seconds).'
            " What they want more or less of (topics, companies, a story like this one) is"
            " update_interests, never this."
        ),
        parameters={
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": PREFERENCE_KINDS},
                "value": {
                    "type": "string",
                    "description": "the preference in the listener's words, or seconds",
                },
            },
            "required": ["kind", "value"],
        },
    ),
    ToolSpec(
        name="update_interests",
        description=(
            "The one way to change what the listener's briefs cover: add a topic, remove one, more or less"
            ' of one, pin or unpin, keep them posted on something. Also for reactions to a story ("more'
            ' like this", "less of this", "stop covering this"): name the story\'s topic as the label and'
            " pass its story_id. Applies at once and returns what changed."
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
                            "kind": {
                                "type": "string",
                                "enum": ["topic", "entity", "keep_posted"],
                                "description": 'keep_posted for "keep me posted on X"',
                            },
                            "story_id": {
                                "type": "string",
                                "description": "the story the request reacts to, if any (provenance)",
                            },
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
        description=(
            "Control the brief. The brief itself speaks: say nothing before or after this call, and never"
            " retell or sum up a story yourself. Actions: resume_brief = go back to the brief at the"
            " start of the sentence where it stopped; skip_story = drop the rest of the current story"
            " (or story_id) and go on with the next one; next_story = play story_id (or the next story)"
            " from its start; previous_story = play the story before the current one from its start;"
            ' repeat = play the current story (or story_id) again from its first sentence ("start this'
            ' story again", "from the top"); end_session = end the session.'
        ),
        parameters={
            "type": "object",
            "properties": {"action": {"type": "string", "enum": NAV_ACTIONS}, "story_id": _story},
            "required": ["action"],
        },
    ),
    ToolSpec(
        name="offer",
        description=(
            "Offer to do something for the listener, or ask them to choose, and wait for their answer."
            ' Use it every time you would ask "Want me to search for that?", "Shall I bookmark it?",'
            ' "Should I save it?", "Want me to add that to your interests?" or "Which one, X or Y?". The'
            " brief stays paused until they reply. `ask` is spoken for you, word for word: don't also say"
            " it. If they say yes, exactly the action you describe here runs (a search with your query, a"
            " bookmark of your question, ...); if they say no, the brief goes on. Call it last in your turn."
        ),
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": OFFER_ACTIONS},
                "ask": {
                    "type": "string",
                    "description": 'the short question to ask, e.g. "Want me to look that up?"',
                },
                "query": {
                    "type": "string",
                    "description": "quick_search: the query; bookmark_question: the question to research",
                },
                "story_id": _story,
                "changes": {
                    "type": "array",
                    "description": "update_interests: the changes yes would apply ({op, label, ...})",
                    "items": {"type": "object"},
                },
            },
            "required": ["action", "ask"],
        },
    ),
]
