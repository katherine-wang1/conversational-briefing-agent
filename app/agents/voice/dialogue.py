"""Explicit dialogue state and turn decisions for the voice session (Option A,
docs/design/agent-root-causes.md).

The session used to rebuild the conversation's state each turn from wording (a `?` at the end of the
answer, regexes on the listener's words in two places, the model rereading its own history). This module
holds that state as data, and the decisions a turn makes as typed values:

- `ActionOutcome`: an action tool's result and the words that confirm it, derived from the result.
  Nothing about an action is spoken before its result is back.
- `Offer` / `DialogueState`: an open offer is data (what is offered, with its arguments), opened by the
  `offer` tool. The brief is held while an offer is open, whatever the punctuation.
- `route` / `RouteDecision`: what the listener's utterance is, decided in code before any model call. A bare
  "yes" / "no" to an open offer is resolved here (`plan_reply`): yes runs the offered action, no closes
  the offer and the brief goes on. Neither goes to the model as a fresh question.
- `TurnPlan`: what a turn does before (or instead of) the model: actions to run, words to say.

The types do not depend on who produces them: in Option A the voice model produces them through tool
calls and the router through the listener's words; a later planner (Option B) can produce the same.
"""

from __future__ import annotations

import re
from itertools import count
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.llm import ToolCall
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


# ---- offers ------------------------------------------------------------------------------------------

# What an offer can be for. `choose` asks the listener to pick (which story, which of two things): the
# brief waits for the answer, which goes to the model; "yes" alone runs nothing.
OfferAction = Literal["quick_search", "bookmark_question", "save_for_later", "update_interests", "choose"]
OFFER_ACTIONS: list[str] = list(OfferAction.__args__)


class Offer(BaseModel):
    """An open offer: the question the listener heard and the exact action "yes" runs."""

    model_config = ConfigDict(extra="forbid")

    action: OfferAction
    ask: str  # the question, as spoken
    args: dict[str, Any] = {}  # the offered tool's arguments
    turn_id: str | None = None

    def tool_call(self, call_id: str) -> ToolCall | None:
        """The offered action as a tool call (None for `choose`)."""
        if self.action == "choose":
            return None
        return ToolCall(id=call_id, name=self.action, arguments=dict(self.args))

    def describe(self) -> str:
        if self.action == "choose":
            return "a choice"
        args = ", ".join(f"{k}={v!r}" for k, v in self.args.items())
        return f"{self.action}({args})"


def offer_from_args(args: dict[str, Any], valid_story: Any = None) -> tuple[Offer | None, str | None]:
    """Validate the `offer` tool's arguments: (offer, None) or (None, error for the model)."""
    action = args.get("action")
    ask = " ".join(str(args.get("ask") or "").split())[:300]
    if action not in OFFER_ACTIONS:
        return None, f"action must be one of {OFFER_ACTIONS}"
    if not ask:
        return None, "ask is required: the short question to ask, word for word"
    out: dict[str, Any] = {}
    if action in ("quick_search", "bookmark_question"):
        q = " ".join(str(args.get("query") or "").split())[:500]
        if not q:
            return None, f"query is required for {action}"
        out["query" if action == "quick_search" else "question"] = q
        if args.get("story_id"):
            sid = valid_story(args["story_id"]) if valid_story else args["story_id"]
            if sid:
                out["story_id"] = sid
    elif action == "save_for_later":
        sid = valid_story(args.get("story_id")) if valid_story else args.get("story_id")
        if not sid:
            return None, "story_id is required for save_for_later: one from the brief or stored list"
        out["story_id"] = sid
    elif action == "update_interests":
        changes = args.get("changes")
        if not isinstance(changes, list) or not changes:
            return None, "changes is required for update_interests: a non-empty list of {op, label}"
        out["changes"] = changes
    return Offer(action=action, ask=ask, args=out), None


HoldReason = Literal["offer", "question", "stopped"]


class DialogueState(BaseModel):
    """What the conversation is waiting for. One owner (the session); the client renders it."""

    model_config = ConfigDict(extra="forbid")

    open_offer: Offer | None = None
    # Fallback only: an answer ended by asking something but opened no offer (the model didn't use the
    # tool). Kept so a real question is never talked over by the brief; logged as a fallback hold.
    open_question: str | None = None
    # The listener said "stop" / pressed stop: nothing resumes until they ask.
    stopped: bool = False

    @property
    def hold_reason(self) -> HoldReason | None:
        if self.stopped:
            return "stopped"
        if self.open_offer is not None:
            return "offer"
        if self.open_question:
            return "question"
        return None

    @property
    def hold_text(self) -> str | None:
        """What the brief is waiting on, in words (the open offer's question, or the fallback question)."""
        if self.open_offer is not None:
            return self.open_offer.ask
        return self.open_question

    def clear(self) -> None:
        self.open_offer = None
        self.open_question = None
        self.stopped = False


# ---- routing the listener's words --------------------------------------------------------------------

ReplyKind = Literal["accept", "decline"]

_ACCEPT = (
    r"yes|yeah|yep|yup|sure|ok|okay|alright|all right|please|go ahead|do it|sounds good|yes please|"
    r"sure thing|definitely|of course|why not|i guess|go for it|please do|absolutely|let's do it|lets do it"
)
_DECLINE = (
    r"no|nope|nah|no thanks|no thank you|not now|not really|maybe later|that's okay|that's ok|that's fine|"
    r"i'm good|im good|i'm fine|no need|don't bother|dont bother|never mind|nevermind"
)
_TAIL = r"(?:,?\s+(?:please|thanks|thank you|go ahead|do it|sure|that's fine|that's ok|that's okay))*"
_LEAD = r"^(?:(?:um|uh|oh|well|hmm|mm|ah),?\s+)?"
_ACCEPT_RE = re.compile(rf"{_LEAD}(?:{_ACCEPT}){_TAIL}[.!?]*$", re.IGNORECASE)
_DECLINE_RE = re.compile(rf"{_LEAD}(?:{_DECLINE}){_TAIL}[.!?]*$", re.IGNORECASE)


def reply_kind(text: str) -> ReplyKind | None:
    """A bare reply ("yes", "sure", "no thanks"): accept / decline; None for anything else."""
    t = " ".join(text.strip().replace("\u2019", "'").split())
    if _DECLINE_RE.match(t):
        return "decline"
    if _ACCEPT_RE.match(t):
        return "accept"
    return None


class ReplyDecision(BaseModel):
    """A bare yes/no, resolved against what the conversation is waiting for."""

    type: Literal["reply"] = "reply"
    kind: ReplyKind
    offer: Offer | None = None  # None: a reply to the fallback question


class AnswerDecision(BaseModel):
    """Anything else: the answer model takes the turn (told about any open offer)."""

    type: Literal["answer"] = "answer"
    open_offer: Offer | None = None
    open_question: str | None = None


RouteDecision = Annotated[ReplyDecision | AnswerDecision, Field(discriminator="type")]


def route(text: str, state: DialogueState) -> ReplyDecision | AnswerDecision:
    """Decide in code what the listener's utterance is, before any model call."""
    kind = reply_kind(text)
    if kind and (state.open_offer is not None or state.open_question):
        return ReplyDecision(kind=kind, offer=state.open_offer)
    return AnswerDecision(open_offer=state.open_offer, open_question=state.open_question)


# ---- what a turn does --------------------------------------------------------------------------------

_plan_ids = count(1)


class TurnPlan(BaseModel):
    """What the turn does before (or instead of) the answer model. Produced by code from the dialogue
    state today; by a planner in Option B."""

    model_config = ConfigDict(extra="forbid")

    calls: list[ToolCall] = []  # actions to run first, as if the model had asked for them
    say: list[str] = []  # words the session says itself
    call_model: bool = True  # then let the model speak (from the results)
    note: str = ""  # context for the model about why it is speaking


DECLINE_ACK = "No problem."


def plan_reply(d: ReplyDecision) -> TurnPlan:
    """yes → run exactly the offered action; no → close the offer, acknowledge, carry on."""
    if d.kind == "decline":
        return TurnPlan(say=[DECLINE_ACK], call_model=False)
    if d.offer is None:  # yes to a question that opened no offer: the model works out what it meant
        return TurnPlan()
    call = d.offer.tool_call(f"offer_{next(_plan_ids)}")
    if call is None:  # yes to a choice: the model asks again or picks
        return TurnPlan(note=f'You asked: "{d.offer.ask}" and the listener just said yes.')
    note = (
        f'You offered: "{d.offer.ask}" and the listener said yes, so it has been done:'
        f" {d.offer.describe()}. Answer from the result."
    )
    # A search needs words from its results; an action is confirmed from its result by code.
    return TurnPlan(calls=[call], call_model=call.name == "quick_search", note=note)


def offer_note(offer: Offer | None) -> str:
    if offer is None:
        return ""
    return (
        f'YOUR LAST TURN OFFERED SOMETHING: "{offer.ask}" ({offer.describe()}). The offer is now closed.'
        " If their reply asks for it, call that tool now; otherwise answer what they said."
    )
