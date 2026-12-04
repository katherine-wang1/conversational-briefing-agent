"""Dialogue state and turn decisions (Option A, docs/design/agent-root-causes.md): pure functions."""

from __future__ import annotations

from app.agents.voice.dialogue import (
    ActionOutcome,
    confirmation,
    interests_confirmation,
    merge_confirmations,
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
