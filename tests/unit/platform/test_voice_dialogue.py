"""Dialogue state and turn decisions (Option A, docs/design/agent-root-causes.md): pure functions."""

from __future__ import annotations

from app.agents.voice.dialogue import (
    ActionOutcome,
    AnswerDecision,
    ControlDecision,
    DialogueState,
    Offer,
    ReplyDecision,
    command_action,
    confirmation,
    interests_confirmation,
    merge_confirmations,
    offer_from_args,
    plan_reply,
    reply_kind,
    route,
)
from app.contracts.memory import InterestChange


def test_interest_confirmations_come_from_the_applied_changes():
    applied = [
        InterestChange(op="add", label="chip export controls"),
        InterestChange(op="more", label="agent memory research"),
        InterestChange(op="remove", label="Nvidia governance"),
    ]
    assert interests_confirmation(applied) == (
        "Done: I've added chip export controls to your interests, you'll hear more about agent memory"
        " research and I've taken Nvidia governance off your interests."
    )
    assert interests_confirmation([InterestChange(op="add", label="Ergo", kind="keep_posted")]) == (
        "Done: I'll keep you posted on Ergo."
    )
    assert "nothing changed" in interests_confirmation([])


def test_only_actions_have_confirmations():
    assert confirmation("quick_search", {"query": "x"}) is None
    assert confirmation("navigate", {"action": "repeat"}) is None
    assert "next brief" in (confirmation("bookmark_question", {"question": "q"}) or "")


def test_feedback_and_a_delivery_preference_are_confirmed_once_and_failures_never():
    def o(name: str, ok: bool = True) -> ActionOutcome:
        return ActionOutcome(name=name, ok=ok, result="", confirmation=confirmation(name, {}))

    lines = merge_confirmations([o("session_feedback"), o("note_preference"), o("save_for_later", ok=False)])
    assert lines == ["Got it, thanks, I've noted that."]


# ---- the router ----------------------------------------------------------------------------------------


def test_control_commands_are_short_and_phrased_as_commands():
    cases = {
        "Can you start this story again from the top?": "repeat",
        "From the top.": "repeat",
        "Skip this one.": "skip_story",
        "I want to skip this story": "skip_story",
        "next": "skip_story",
        "Okay, go on.": "resume_brief",
        "Oops, that's not what I meant, you can continue with the brief now.": "resume_brief",
        "previous story": "previous_story",
        "stop": "stop",
        "Pause it please.": "stop",
        "Goodbye.": "end_session",
        "Say that again.": "resume_brief",  # while the brief spoke: replay the sentence it stopped in
    }
    for text, action in cases.items():
        assert command_action(text) == action, text
    for text in (
        "why did they skip it?",
        "go on about Nvidia",
        "what's next?",
        "is that all?",
        "No thanks.",
        "sure",
        "why did they stop the launch?",
        "continue with the Ergo comparison",
        "stop, no, go on",  # two commands: the model sorts it out
    ):
        assert command_action(text) is None, text
    # after an answer, "say that again" means the answer: only the model has it
    assert command_action("Say that again.", after_answer=True) is None


def test_bare_replies():
    for t in ("sure", "Sure.", "yes please", "Yeah, go ahead.", "okay", "please do"):
        assert reply_kind(t) == "accept", t
    for t in ("no thanks", "No thank you.", "not now", "nah", "maybe later", "I'm good"):
        assert reply_kind(t) == "decline", t
    for t in ("sure, what about Nvidia?", "yes I want more on Ergo", "go on", "no, the other one"):
        assert reply_kind(t) is None, t


OFFER = Offer(action="quick_search", ask="Want me to look that up?", args={"query": "Cognition reaction"})


def test_route_resolves_replies_only_against_something_open():
    assert isinstance(route("sure", DialogueState()), AnswerDecision)  # nothing open: the model
    d = route("Sure.", DialogueState(open_offer=OFFER))
    assert isinstance(d, ReplyDecision) and d.kind == "accept" and d.offer == OFFER
    d = route("no thanks", DialogueState(open_question="Which one?"))
    assert isinstance(d, ReplyDecision) and d.kind == "decline" and d.offer is None
    d = route("go on", DialogueState(open_offer=OFFER))  # a command beats the offer
    assert isinstance(d, ControlDecision) and d.action == "resume_brief"
    d = route("tell me about Avenir instead", DialogueState(open_offer=OFFER))
    assert isinstance(d, AnswerDecision) and d.open_offer == OFFER


def test_plan_reply_runs_exactly_the_offer_or_closes_it():
    yes = plan_reply(ReplyDecision(kind="accept", offer=OFFER))
    assert [(c.name, c.arguments) for c in yes.calls] == [("quick_search", {"query": "Cognition reaction"})]
    assert yes.call_model  # a search is spoken from its results
    save = Offer(action="save_for_later", ask="Save it?", args={"story_id": "st1"})
    plan = plan_reply(ReplyDecision(kind="accept", offer=save))
    assert [c.name for c in plan.calls] == ["save_for_later"] and not plan.call_model
    no = plan_reply(ReplyDecision(kind="decline", offer=OFFER))
    assert no.calls == [] and no.say == ["No problem."] and not no.call_model
    choose = Offer(action="choose", ask="The Nvidia story or the reactor one?")
    plan = plan_reply(ReplyDecision(kind="accept", offer=choose))
    assert plan.calls == [] and plan.call_model and "Nvidia" in plan.note


def test_offer_validation():
    ok, err = offer_from_args({"action": "quick_search", "ask": "Look it up?", "query": "x"})
    assert ok is not None and err is None and ok.args == {"query": "x"}
    for bad in (
        {"action": "quick_search", "ask": "Look it up?"},
        {"action": "save_for_later", "ask": "Save?", "story_id": "nope"},
        {"action": "navigate", "ask": "Go?"},
        {"action": "choose", "ask": ""},
    ):
        offer, err = offer_from_args(bad, valid_story=lambda s: s if s == "st1" else None)
        assert offer is None and err, bad


def test_hold_reason_is_state():
    st = DialogueState()
    assert st.hold_reason is None
    st.open_offer = OFFER
    assert st.hold_reason == "offer" and st.hold_text == "Want me to look that up?"
    st.stopped = True
    assert st.hold_reason == "stopped"
    st.clear()
    assert st.hold_reason is None and st.hold_text is None
