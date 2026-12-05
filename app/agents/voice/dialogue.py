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
calls and the router through the listener's words. In Option B (`voice.architecture: planner_speaker`,
`planner.py`) a planner model produces a `PlannerDecision` (control, actions, offer, answer plan) as
JSON, and code runs it.
"""

from __future__ import annotations

import json
import re
from itertools import count
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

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
        q = " ".join(str(args.get("query") or args.get("question") or "").split())[:500]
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
#
# One router, on the server, for every control command said or typed; the web client sends the words and
# plays what the server decides. Commands are short: a command phrase plus filler words only, so a
# question that merely contains one ("go on about Nvidia", "why did they skip it?") goes to the model.

NavAction = Literal["resume_brief", "skip_story", "next_story", "previous_story", "repeat", "end_session"]
NAV_ACTIONS: list[str] = list(NavAction.__args__)
ControlAction = Literal[
    "resume_brief", "skip_story", "next_story", "previous_story", "repeat", "end_session", "stop"
]
CONTROL_ACTIONS: list[str] = list(ControlAction.__args__)

_FILLER = frozenset(
    (
        "ok okay so um uh oh please yeah yes now let's lets just then and well can you could we the alright"
        " right hey i i'd want to like would for a me"
    ).split()
)
_COMMANDS: dict[str, tuple[str, ...]] = {
    "stop": ("stop", "pause", "stop talking", "stop it", "pause it", "pause the brief", "hold on", "hang on"),
    "resume_brief": (
        "go on",
        "continue",
        "keep going",
        "carry on",
        "resume",
        "back to the brief",
        "back to it",
        "go back to the brief",
        "continue the brief",
        "resume the brief",
        "play the brief",
        # "say that again" while the brief was speaking: replay the sentence it stopped in (resume starts
        # at that sentence's beginning). After an answer it goes to the model, which repeats its answer.
        "say that again",
        "repeat that",
        "come again",
    ),
    "skip_story": (
        "skip",
        "skip it",
        "skip this",
        "skip that",
        "skip this one",
        "skip this story",
        "skip the story",
        "skip ahead",
        "next",
        "next story",
        "next one",
        "move on",
        "the next story",
        "go to the next story",
    ),
    "previous_story": (
        "previous story",
        "the previous story",
        "previous one",
        "the previous one",
        "go back a story",
        "back a story",
        "the last story",
        "go back to the last story",
        "go back to the previous story",
    ),
    "repeat": (
        "start this story again",
        "start the story again",
        "start it again",
        "start again",
        "start over",
        "from the top",
        "start from the top",
        "from the beginning",
        "repeat this story",
        "repeat the story",
        "replay this story",
        "replay the story",
        "play this story again",
        "play the story again",
        "play it again",
        "back to the start of this story",
        "go back to the start of this story",
        "back to the start of the story",
    ),
    "end_session": (
        "end the session",
        "end session",
        "end the brief",
        "goodbye",
        "bye",
        "bye bye",
        "that's all",
        "that's all for today",
        "that's it for today",
        "i'm done",
        "i'm done for today",
        "we're done",
    ),
}
_AFTER_ANSWER_TO_MODEL = frozenset({"say that again", "repeat that", "come again"})
_MAX_COMMAND_WORDS = 9


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^a-z' ]+", " ", text.lower().replace("’", "'")).split())


# A longer utterance that ends by asking for the brief back ("oops, that's what I meant, you can continue
# with the brief now", live 2026-12-02). Only at the end, so "continue the brief, but first what's X?" is
# still a question for the model.
_RESUME_TAIL = re.compile(
    r"\b(?:continue|go on|carry on|keep going) with the brief|\b(?:continue|resume|play) the brief"
    r"|\bgo back to the brief|\bback to the brief"
)
_RESUME_END = frozenset("now please then thanks thank you okay ok".split())
_QUESTION_START = frozenset("what who why how when where which whats is are does do did can could".split())


def command_action(text: str, *, after_answer: bool = False) -> ControlAction | None:
    """The control command this utterance is, or None. `after_answer`: the last thing the listener heard
    was an answer, not the brief ("say that again" then means the answer, which only the model has)."""
    t = _norm(text)
    if not t:
        return None
    words = t.split()
    padded = f" {t} "
    found: set[str] = set()
    if len(words) <= _MAX_COMMAND_WORDS:
        for action, phrases in _COMMANDS.items():
            hit = [p for p in phrases if f" {p} " in padded]
            if after_answer and action == "resume_brief":
                hit = [p for p in hit if p not in _AFTER_ANSWER_TO_MODEL]
            if not hit:
                continue
            allowed = _FILLER | {w for p in hit for w in p.split()}
            if all(w in allowed for w in words):
                found.add(action)
    if len(found) == 1:
        return found.pop()  # type: ignore[return-value]
    if found:
        return None  # two commands in one breath ("stop, no, go on"): let the model sort it out
    # A longer remark that ends by asking for the brief back.
    if "?" in text or len(words) > 16 or words[0] in _QUESTION_START:
        return None
    while words and words[-1] in _RESUME_END:
        words.pop()
    tail = " ".join(words[-6:])
    if any(m.end() == len(tail) for m in _RESUME_TAIL.finditer(tail)):
        return "resume_brief"
    return None


def is_resume_command(text: str) -> bool:
    return command_action(text) == "resume_brief"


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


class ControlDecision(BaseModel):
    """A control command, handled in code with no model call."""

    type: Literal["control"] = "control"
    action: ControlAction
    story_id: str | None = None
    source: Literal["router", "model", "client"] = "router"


class AnswerDecision(BaseModel):
    """Anything else: the answer model takes the turn (told about any open offer)."""

    type: Literal["answer"] = "answer"
    open_offer: Offer | None = None
    open_question: str | None = None


RouteDecision = Annotated[ControlDecision | ReplyDecision | AnswerDecision, Field(discriminator="type")]


def route(
    text: str, state: DialogueState, *, after_answer: bool = False
) -> ControlDecision | ReplyDecision | AnswerDecision:
    """Decide in code what the listener's utterance is, before any model call: a control command, a bare
    reply to what is open, or something for the answer model. Control commands come first ("go on"
    while an offer is open closes the offer and resumes)."""
    action = command_action(text, after_answer=after_answer)
    if action is not None:
        return ControlDecision(action=action)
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
        f'You offered: "{d.offer.ask}" and the listener said yes, so it was run:'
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


# ---- the planner's decision (Option B: planner / speaker) -------------------------------------------
#
# In the `planner_speaker` architecture a planner model returns ONLY this decision (JSON, no speech);
# code runs it (tools, offer, control) and a speaker model with no tools turns the decision and the
# results into spoken sentences. Speech can then no longer carry an action, an offer or a control step.

PlanTool = Literal[
    "quick_search",
    "get_story",
    "bookmark_question",
    "save_for_later",
    "note_preference",
    "update_interests",
    "session_feedback",
]
PLAN_TOOLS: list[str] = list(PlanTool.__args__)
MAX_PLANNED_CALLS = 4


class PlannedCall(BaseModel):
    """One tool the planner wants run, with its arguments (the voice tool specs' arguments)."""

    tool: PlanTool
    args: dict[str, Any] = {}


class ControlPlan(BaseModel):
    """The utterance asks to control the brief (said inside a longer remark the router didn't catch)."""

    action: ControlAction
    story_id: str | None = None


class AnswerPlan(BaseModel):
    """What the speaker says: about which story, the gist, which passages carry it, how long."""

    story_id: str | None = None
    say: str = ""  # the gist of the answer, in a few words (the speaker words it)
    cite: list[str] = []  # passage / note ids the answer rests on
    length: Literal["short", "full"] = "short"


class PlannerDecision(BaseModel):
    """A turn's decision, as data. Field order is the planner's output order (prompt v4): the answer and
    its evidence before the actions, so a search is decided from what the cited items leave open."""

    intent: str = "question"  # for the log: question | action | feedback | control | offer | chat
    control: ControlPlan | None = None
    answer: AnswerPlan | None = None
    offer: dict[str, Any] | None = None  # validated with `offer_from_args` (the offer tool's arguments)
    actions: list[PlannedCall] = []

    @property
    def acts(self) -> bool:
        """Something for code to do: control, an action or an offer."""
        return self.control is not None or bool(self.actions) or bool(self.offer)

    @property
    def answer_only(self) -> bool:
        """Nothing to run, no offer, no control: only words (a speculative speaker's words can be used)."""
        return self.control is None and not self.actions and not self.offer and self.answer is not None

    @property
    def needs_evidence(self) -> bool:
        """The answer rests on something the speaker must be shown first: a lookup this turn, cited
        passages, or a story (whose facts are its evidence). Only an answer that needs none (a general
        term, their interests, chit-chat) may be spoken by a speaker started before the plan."""
        if self.actions:
            return True
        a = self.answer
        return a is not None and (bool(a.cite) or a.story_id is not None)

    def tool_calls(self) -> list[ToolCall]:
        return [
            ToolCall(id=f"plan_{next(_plan_ids)}", name=c.tool, arguments=dict(c.args))
            for c in self.actions[:MAX_PLANNED_CALLS]
        ]

    def describe(self) -> str:
        parts = [f"intent={self.intent}"]
        if self.control:
            parts.append(f"control={self.control.action}")
        if self.actions:
            parts.append("actions=" + ", ".join(c.tool for c in self.actions))
        if self.offer:
            parts.append(f"offer={self.offer.get('action')}")
        if self.answer:
            story = f", {self.answer.story_id}" if self.answer.story_id else ""
            parts.append(f"answer({self.answer.length}{story})")
        return " ".join(parts)


def parse_plan(text: str) -> tuple[PlannerDecision | None, str | None]:
    """The planner's JSON -> (decision, None) or (None, why it was rejected). Lenient about code fences,
    unknown keys and unknown tools (dropped); strict about types."""
    from app.llm.structured import extract_json_text

    try:
        raw = json.loads(extract_json_text(text))
    except ValueError as e:
        return None, f"not JSON: {e}"
    if not isinstance(raw, dict):
        return None, "not a JSON object"
    raw = {k: v for k, v in raw.items() if k in PlannerDecision.model_fields}
    acts = raw.get("actions") or []
    if not isinstance(acts, list):
        return None, "actions must be a list"
    raw["actions"] = [
        {"tool": a["tool"], "args": a.get("args") if isinstance(a.get("args"), dict) else {}}
        for a in acts
        if isinstance(a, dict) and a.get("tool") in PLAN_TOOLS
    ]
    ctl = raw.get("control")
    if ctl is not None and not (isinstance(ctl, dict) and ctl.get("action") in CONTROL_ACTIONS):
        raw["control"] = None
    if isinstance(raw.get("answer"), dict):
        raw["answer"] = {k: v for k, v in raw["answer"].items() if k in AnswerPlan.model_fields}
    elif raw.get("answer") is not None:
        raw["answer"] = None
    if raw.get("offer") is not None and not isinstance(raw.get("offer"), dict):
        raw["offer"] = None
    try:
        return PlannerDecision.model_validate(raw), None
    except ValidationError as e:
        return None, f"invalid decision: {str(e)[:300]}"


def plan_complete(text: str) -> PlannerDecision | None:
    """The whole decision as soon as its JSON object has closed in the stream (before the stream's own
    end, which carries the usage report): the speaker can start on the answer plan at once."""
    i = text.find("{")
    if i < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(text[i:])
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    d, _ = parse_plan(json.dumps(obj))
    return d


def plan_head(text: str) -> PlannerDecision | None:
    """The decision without its answer plan, from the planner's streamed JSON so far: available once
    control, actions and offer have all streamed and the "answer" key has begun. Only for a planner that
    writes the answer last (prompt v2/v3 order); with the evidence-first order (v4) the head is the whole
    decision and comes from `plan_complete`."""
    i = text.find('"answer"')
    if i < 0:
        return None
    head = text[:i]
    if not all(f'"{k}"' in head for k in ("control", "actions", "offer")):
        return None
    d, _ = parse_plan(head.rstrip().rstrip(",") + "}")
    return d


# ---- B v3: code-selected evidence, the planner judges coverage, code decides the search ------------
#
# The evidence is retrieved by code at the start of the turn (`retrieval.py`) and the speaker starts on
# it at once. The planner no longer picks the evidence or decides to search: it answers a narrow,
# structured question (does the retrieved evidence answer what they asked: yes / partly / no) and code
# turns the verdict into the turn's step with one explicit rule (`coverage_step`).

Coverage = Literal["yes", "partly", "no", "none_needed"]
# What code does with the speaker it started on the retrieved evidence:
#   answer        its words are said (held until the verdict arrives)
#   answer_offer  said, then the session asks the offer (a search: "partly", or they asked to be asked)
#   expand        not said; a new speaker on the retrieved evidence plus the CORPUS items the planner
#                 named for what retrieval missed ("no", with `also`)
#   search        not said; filler, quick_search now, a new speaker on evidence + results ("no")
#   act           not said; only the plan's actions and their confirmations (no answer)
#   control       not said; the brief is controlled
Step = Literal["answer", "answer_offer", "expand", "search", "act", "control"]


class CoveragePlan(BaseModel):
    """The planner's v3 output (prompt voice.cover.md). Field order is its output order."""

    intent: str = "question"
    control: ControlPlan | None = None
    answer: bool = True  # False: nothing to say beyond the actions' confirmations, or only the offer
    offer: dict[str, Any] | None = None  # validated with `offer_from_args`
    coverage: Coverage = "yes"
    search: str | None = None  # the query for what the evidence leaves open ("partly" / "no")
    also: list[str] = []  # CORPUS fact labels / passage / note ids that answer what retrieval missed
    actions: list[PlannedCall] = []  # never a lookup: code decides those from `coverage`

    def tool_calls(self) -> list[ToolCall]:
        return [
            ToolCall(id=f"plan_{next(_plan_ids)}", name=c.tool, arguments=dict(c.args))
            for c in self.actions[:MAX_PLANNED_CALLS]
        ]

    def describe(self) -> str:
        parts = [f"intent={self.intent}", f"coverage={self.coverage}"]
        if self.control:
            parts.append(f"control={self.control.action}")
        if not self.answer:
            parts.append("no answer")
        if self.actions:
            parts.append("actions=" + ", ".join(c.tool for c in self.actions))
        if self.search:
            parts.append(f"search={self.search!r}")
        if self.also:
            parts.append(f"also={self.also}")
        if self.offer:
            parts.append(f"offer={self.offer.get('action')}")
        return " ".join(parts)


LOOKUP_TOOLS = frozenset({"quick_search", "get_story"})
COVERAGE_VALUES = ("yes", "partly", "no", "none_needed")


def parse_coverage(text: str) -> tuple[CoveragePlan | None, str | None]:
    """The planner's v3 JSON -> (plan, None) or (None, why). Lenient like `parse_plan`; lookups in
    actions are dropped (code decides them), an unknown coverage reads as "yes"."""
    from app.llm.structured import extract_json_text

    try:
        raw = json.loads(extract_json_text(text))
    except ValueError as e:
        return None, f"not JSON: {e}"
    if not isinstance(raw, dict):
        return None, "not a JSON object"
    raw = {k: v for k, v in raw.items() if k in CoveragePlan.model_fields}
    acts = raw.get("actions") or []
    if not isinstance(acts, list):
        return None, "actions must be a list"
    raw["actions"] = [
        {"tool": a["tool"], "args": a.get("args") if isinstance(a.get("args"), dict) else {}}
        for a in acts
        if isinstance(a, dict) and a.get("tool") in PLAN_TOOLS and a.get("tool") not in LOOKUP_TOOLS
    ]
    ctl = raw.get("control")
    if ctl is not None and not (isinstance(ctl, dict) and ctl.get("action") in CONTROL_ACTIONS):
        raw["control"] = None
    if raw.get("coverage") not in COVERAGE_VALUES:
        raw["coverage"] = "yes"
    if raw.get("offer") is not None and not isinstance(raw.get("offer"), dict):
        raw["offer"] = None
    search = raw.get("search")
    raw["search"] = search.strip() if isinstance(search, str) and search.strip() else None
    also = raw.get("also") if isinstance(raw.get("also"), list) else []
    raw["also"] = [str(x).strip().removeprefix("p:") for x in also if isinstance(x, str | int)][:8]
    if not isinstance(raw.get("answer"), bool):
        raw["answer"] = raw.get("answer") is not None
    try:
        return CoveragePlan.model_validate(raw), None
    except ValidationError as e:
        return None, f"invalid decision: {str(e)[:300]}"


def coverage_complete(text: str) -> CoveragePlan | None:
    """The v3 plan as soon as its JSON object has closed in the stream (before the stream's end)."""
    i = text.find("{")
    if i < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(text[i:])
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    d, _ = parse_coverage(json.dumps(obj))
    return d


def coverage_head(text: str) -> CoveragePlan | None:
    """The verdict (control, answer, offer, coverage) from the planner's streamed JSON so far: available
    once those keys have streamed and the "search" key has begun, before the query and the actions."""
    i = text.find('"search"')
    if i < 0:
        return None
    head = text[:i]
    if not all(f'"{k}"' in head for k in ("control", "answer", "offer", "coverage")):
        return None
    d, _ = parse_coverage(head.rstrip().rstrip(",") + "}")
    return d


def coverage_step(plan: CoveragePlan, *, also_known: bool = False) -> tuple[Step, str]:
    """The rule from the planner's verdict to what the turn does, with the reason (logged).

    control set -> control. answer false -> act. An offer to search that they asked for ("ask me
    first") -> answer_offer, whatever the coverage. coverage yes / none_needed -> answer. partly ->
    answer, then offer a search for the rest. no -> expand when the planner named CORPUS items that
    retrieval missed (`also_known`: at least one of them resolves), otherwise search now."""
    if plan.control is not None:
        return "control", f"control {plan.control.action}"
    if not plan.answer:
        return "act", "nothing to answer"
    if plan.offer and plan.offer.get("action") == "quick_search":
        return "answer_offer", f"coverage {plan.coverage}; they asked to be asked before a search"
    if plan.coverage in ("yes", "none_needed"):
        return "answer", f"coverage {plan.coverage}"
    if plan.coverage == "partly":
        return "answer_offer", "coverage partly: answer from the evidence, offer a search for the rest"
    if also_known:
        return "expand", "coverage no; the CORPUS has it: answer from the items retrieval missed"
    return "search", "coverage no: search now"
