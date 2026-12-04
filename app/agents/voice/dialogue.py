"""Explicit dialogue state and turn decisions for the voice session (Option A,
docs/design/agent-root-causes.md).

The session used to rebuild the conversation's state each turn from wording (a `?` at the end of the
answer, regexes on the listener's words in two places, the model rereading its own history). This module
holds that state as data, and the decisions a turn makes as typed values:

- `ActionOutcome`: an action tool's result and the words that confirm it, derived from the result.
  Nothing about an action is spoken before its result is back.

The types do not depend on who produces them: in Option A the voice model produces them through tool
calls and the router through the listener's words; a later planner (Option B) can produce the same.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict

from app.contracts.memory import InterestChange

# Tools that record or change something for the listener (an action). What the model says right before
# one is its announcement ("Noted, I'll weight that higher."): it is never spoken; the confirmation is
# spoken after the result, from the result.
ACTION_TOOLS = frozenset(
    {"session_feedback", "note_preference", "save_for_later", "bookmark_question", "update_interests"}
)


class ActionOutcome(BaseModel):
    """One action tool run: what the model gets back and what the listener hears."""

    model_config = ConfigDict(extra="forbid")

    name: str
    args: dict[str, Any] = {}
    ok: bool
    result: str  # the tool result as the model sees it
    confirmation: str | None = None  # spoken to the listener after the result; None: nothing to say


def _join(parts: list[str]) -> str:
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def _interest_part(c: InterestChange) -> str:
    if c.op == "add":
        if c.kind == "keep_posted":
            return f"I'll keep you posted on {c.label}"
        return f"I've added {c.label} to your interests"
    return {
        "more": f"you'll hear more about {c.label}",
        "less": f"you'll hear less about {c.label}",
        "remove": f"I've taken {c.label} off your interests",
        "pin": f"I've pinned {c.label}",
        "unpin": f"I've unpinned {c.label}",
    }[c.op]


def interests_confirmation(applied: list[InterestChange]) -> str:
    if not applied:
        return "I couldn't find that in your interests, so nothing changed."
    return f"Done: {_join([_interest_part(c) for c in applied])}."


def confirmation(name: str, args: dict[str, Any], applied: list[InterestChange] | None = None) -> str | None:
    """The words that confirm a successful action, from its result. None for tools that aren't actions."""
    if name == "update_interests":
        return interests_confirmation(applied or [])
    if name == "bookmark_question":
        return "I've saved that question, and you'll have an answer in your next brief."
    if name == "save_for_later":
        return "I've saved that story for later."
    if name == "session_feedback":
        return "Got it, thanks, I've noted that."
    if name == "note_preference":
        if args.get("kind") == "time_available":
            return "Got it, I've noted how much time you have."
        return "Got it, I've noted that."
    return None


def merge_confirmations(outcomes: list[ActionOutcome]) -> list[str]:
    """What to say after a round's actions: one line per distinct confirmation, in call order. Feedback
    and a delivery preference given in one breath are confirmed once."""
    out: list[str] = []
    noted = False
    for o in outcomes:
        if not o.ok or not o.confirmation:
            continue
        if o.name in ("session_feedback", "note_preference"):
            if noted:
                continue
            noted = True
        if o.confirmation not in out:
            out.append(o.confirmation)
    return out
