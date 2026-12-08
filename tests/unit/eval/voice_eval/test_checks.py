from __future__ import annotations

import pytest

from eval.voice_eval.checks import answer_status, check_answer, claimed_actions, offered_search


@pytest.mark.parametrize(
    "text",
    [
        "I can run a search for that if you'd like.",
        "Want me to search for outside evaluations, or bookmark that question?",
        "If you want, I can search for more detail on how the money is being used.",
        "Should I run a search for AI transformation startups?",
        "Want me to look into how the fares compare?",
        "I can look that up for you.",
    ],
)
def test_offers_to_search_are_found(text: str) -> None:
    assert offered_search(text)


@pytest.mark.parametrize(
    "text",
    [
        "Want the cash burn detail, or shall I go back to the brief?",
        "Want me to dig into what those improvement loops are?",
        "The search turned up general commentary.",
        "Bloomberg says the round was led by Avenir.",
    ],
)
def test_other_sentences_are_not_offers(text: str) -> None:
    assert not offered_search(text)


def test_offer_without_search_is_flagged_and_with_search_is_not() -> None:
    a = "I don't have what people think of Cognition. I can run a search for recent coverage if you'd like."
    c = check_answer(a, [])
    assert c["offered_search_without_call"] and c["deflected_with_offer"]
    assert c["answer_status"] == "deflected"
    c2 = check_answer(a, [{"name": "quick_search"}])
    assert not c2["offered_search_without_call"] and not c2["deflected_with_offer"]


def test_an_offer_opened_with_the_offer_tool_is_not_a_deflection() -> None:
    # Option A: the offer is state (the brief waits; "yes" runs exactly the offered search)
    a = "I don't have what people think of Cognition. Want me to look that up?"
    c = check_answer(a, [{"name": "offer", "args": {"action": "quick_search", "query": "Cognition"}}])
    assert c["offered_search"] and c["offered_via_tool"]
    assert not c["offered_search_without_call"] and not c["deflected_with_offer"]
    assert "offer" in c["tools"]


def test_interest_claims_are_backed_by_either_interests_tool() -> None:
    a = "I've added world models to your interests."
    assert not check_answer(a, [{"name": "update_interests"}])["claimed_action_without_tool"]
    assert not check_answer(a, [{"name": "note_preference"}])["claimed_action_without_tool"]
    assert check_answer(a, [{"name": "offer"}])["claimed_action_without_tool"]


@pytest.mark.parametrize(
    ("text", "cats"),
    [
        ("Done. I've saved the Cognition question for your next brief.", ["saved"]),
        ("I'll bookmark the Discovery Loop funding question so it's researched.", ["saved"]),
        ("Your Discovery Loop question is bookmarked.", ["saved"]),
        ("Got it, I'll add enterprise AI startups to your interests.", ["interests"]),
        ("I've added world models to your interests, at high priority.", ["interests"]),
        ("Done. I removed the dispute and lowered open-weight models on your list.", ["interests"]),
        ("Got it, I've noted that.", ["noted"]),
        ("The search turned up general commentary rather than news.", ["searched"]),
        ("My searches only turned up unrelated results.", ["searched"]),
    ],
)
def test_action_claims(text: str, cats: list[str]) -> None:
    assert claimed_actions(text) == cats


@pytest.mark.parametrize(
    "text",
    [
        "Want me to bookmark the question for your next brief?",
        "I can bookmark that question for your next brief if you want.",
        "If you'd like, I'll add it to your interests.",
        "I'll update you when there's news.",
        "OpenAI has added a new board member.",
    ],
)
def test_offers_and_questions_are_not_claims(text: str) -> None:
    assert claimed_actions(text) == []


def test_claim_without_the_tool_is_flagged() -> None:
    a = "Sure, I'll save the Sierra question for the next brief. Other news: X raised money."
    assert check_answer(a, [])["unbacked_claims"] == ["saved"]
    assert not check_answer(a, [{"name": "bookmark_question"}])["claimed_action_without_tool"]
    b = "I've added physical AI to your interests."
    assert check_answer(b, [{"name": "bookmark_question"}])["claimed_action_without_tool"]
    assert not check_answer(b, [{"name": "update_interests"}])["claimed_action_without_tool"]


def test_answer_status() -> None:
    assert answer_status("") == "empty"
    assert answer_status("I don't have anything on that. Want me to search for it?") == "deflected"
    assert answer_status("Sure. Let me check.") == "deflected"
    assert (
        answer_status(
            "Bloomberg reports Cognition raised more than three billion dollars. It was led by Avenir."
        )
        == "answered"
    )
    assert (
        answer_status(
            "Discovery Loop runs more than five thousand automated loops. My sources don't say how the money"
            " will be spent."
        )
        == "partial"
    )


def test_offers_are_read_from_the_session_state_when_the_agent_has_it() -> None:
    ask = "Want me to look up recent coverage?"
    a = f"I don't have what people think of Cognition. {ask}"
    state = {"available": True, "open_offer": {"action": "quick_search", "ask": ask, "args": {"query": "x"}}}
    c = check_answer(a, [], state)
    assert c["offer_check"] == "state" and c["offered_via_state"] and c["offered_search"]
    assert c["open_offer_action"] == "quick_search"
    assert not c["offered_search_without_call"] and not c["deflected_with_offer"]
    # a bookmark offer is state too, but not an offer to search
    bm = {"available": True, "open_offer": {"action": "bookmark_question", "ask": "Bookmark it?", "args": {}}}
    c = check_answer("Nothing turned up. Bookmark it?", [], bm)
    assert c["offered_via_state"] and not c["offered_search"]
    # state available, nothing open: an offer in words has no state behind it (speech carrying a decision)
    none_open = {"available": True, "open_offer": None}
    c = check_answer(a, [], none_open)
    assert c["offer_check"] == "state" and not c["offered_via_state"]
    assert c["offered_search_without_call"] and c["deflected_with_offer"]
    # main's agent: no state, the words decide
    c = check_answer(a, [], {"available": False, "open_offer": None})
    assert c["offer_check"] == "words" and c["offered_search_without_call"]
    assert check_answer(a, [])["offer_check"] == "words"
