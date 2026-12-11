"""Code checks on one spoken answer and the tools its turn ran (T3; docs/eval-plan.md).

- `offered_search_without_call`: the answer offers to search / look it up, but the turn ran no
  quick_search ("I can run a search for that if you'd like" instead of searching) and opened no offer
  with the `offer` tool. An offer opened as state (Option A: the brief waits for the reply, and "yes"
  runs exactly the offered action) is not a deflection; `offered_via_tool` records it.
- `claimed_action_without_tool`: the answer says it did something (saved, bookmarked, added, removed,
  updated, noted, searched) and the turn has no tool call that does it.
- `deflected_with_offer`: an offer to search (not opened with the tool) instead of an answer.
- `answer_status`: `answered` (says something substantive), `partial` (substance plus an admission
  that something is missing), `deflected` (only "I don't have that" / offers / a question back), or
  `empty`.

Offers are read from the session's structured state when the agent has it (Option A / B:
`dialogue.open_offer` after the turn, `offer_state`; `offer_check: "state"`): `offered_via_state` is an
open offer, `offered_search` is an open offer whose action is quick_search, and the offer's own question
(spoken by code from the state) is left out of the word checks. A spoken offer with no state behind it
is still found by words, since there is no state to read for it. Main's agent has no offer state:
everything falls back to the words (`offer_check: "words"`).

Sentence-level regexes, deliberately simple and unit-tested; the judge's `abstained` label is the
second view on deflection.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from app.speech.sentence_splitter import split_sentences

_OFFER_LEAD = (
    r"(?:i can|i could|i'd be happy to|happy to|want me to|would you like me to|shall i|should i|"
    r"do you want me to|i'll gladly|let me know if you want me to|if you(?:'d)? like,? i(?:'ll| can| could)|"
    r"if you want,? i(?:'ll| can| could)|i'm happy to)"
)
_OFFER_ACT = (
    r"(?:search|look (?:it |that |this |them |those )?(?:up|into)|look for|find out|check (?:for|on)|"
    r"run (?:a |another )?(?:quick )?search|dig up|research)"
)
OFFER = re.compile(rf"\b{_OFFER_LEAD}\b[^.!?]{{0,80}}?\b{_OFFER_ACT}\b", re.I)

_NOT_A_CLAIM = re.compile(
    r"\b(?:if you|want me|would you like|shall i|should i|i can|i could|do you want|let me know)\b", re.I
)
_I_DID = r"(?:i've|i have|i'll|i will|i just|i went ahead and|i)"
CLAIMS: dict[str, tuple[re.Pattern[str], frozenset[str]]] = {
    # category -> (pattern on one sentence, tools that make the claim true)
    "saved": (
        re.compile(
            rf"\b{_I_DID}\s+(?:\w+\s+){{0,2}}(?:saved|save|bookmarked|bookmark)\b"
            r"|\b(?:is|has been|was) (?:now )?(?:bookmarked|saved)\b",
            re.I,
        ),
        frozenset({"bookmark_question", "save_for_later"}),
    ),
    "interests": (
        re.compile(
            rf"\b{_I_DID}\s+(?:\w+\s+){{0,2}}(?:added|add|removed|remove|updated|update|raised|raise|lowered|"
            r"lower|dropped|drop|pinned|pin|taken|take)\b[^.!?]*\b(?:interests?|list|topics?|priority)\b"
            r"|\b(?:to|from|on) your (?:interests|list of interests|interest list)\b",
            re.I,
        ),
        # main: interest edits may come through note_preference; Option A: update_interests only (its
        # note_preference is delivery feedback); either backs the claim, so both agents grade alike
        frozenset({"update_interests", "note_preference"}),
    ),
    "noted": (
        re.compile(rf"\b{_I_DID}\s+(?:\w+\s+){{0,1}}noted\b|\bnoted (?:that|it)\b", re.I),
        frozenset({"note_preference", "session_feedback", "update_interests", "bookmark_question"}),
    ),
    "searched": (
        re.compile(
            r"\b(?:i searched|i've searched|i looked (?:it |that )?up|my search(?:es)?\b|the search "
            r"(?:turned up|found|didn't|did not|came back|results?)|search results)\b",
            re.I,
        ),
        frozenset({"quick_search"}),
    ),
}

_DONT_KNOW = re.compile(
    r"\b(?:i don't have|i do not have|i didn't find|i couldn't (?:find|confirm|tell)"
    r"|i can't (?:tell|say|confirm|compare|find)|i'm not able to|my sources don't|my sources do not"
    r"|the (?:reports|sources) i have don't|the (?:reports|sources) don't"
    r"|(?:reports|sources) (?:i have )?(?:don't|do not) (?:say|go into|give|cover|mention|describe)"
    r"|nothing (?:i have|in my|i found)|isn't in my|no (?:information|details?|coverage) (?:on|about)"
    r"|that's about all|beyond (?:that|what you heard),? (?:i don't|nothing))",
    re.I,
)


def sentences(answer: str) -> list[str]:
    return [s.strip() for s in split_sentences(answer) if s.strip()]


def offered_search(answer: str) -> bool:
    return any(OFFER.search(s) for s in sentences(answer))


def claimed_actions(answer: str) -> list[str]:
    """Categories of action the answer claims it took (offers and questions are not claims)."""
    out: list[str] = []
    for s in sentences(answer):
        if s.endswith("?") or _NOT_A_CLAIM.search(s):
            continue
        for cat, (pat, _) in CLAIMS.items():
            if cat not in out and pat.search(s):
                out.append(cat)
    return out


def answer_status(answer: str) -> str:
    sents = sentences(answer)
    if not sents:
        return "empty"
    admits = [s for s in sents if _DONT_KNOW.search(s)]
    other = [s for s in sents if not _DONT_KNOW.search(s) and not OFFER.search(s) and not s.endswith("?")]
    # acknowledgements ("Sure.", "Got it.") and filler ("Let me check.") carry no substance
    content = [s for s in other if len(s.split()) > 4]
    if not content:
        return "deflected"
    return "partial" if admits else "answered"


def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", s.lower()).split())


def check_answer(
    answer: str, tool_calls: Iterable[dict[str, Any]], offer_state: dict[str, Any] | None = None
) -> dict[str, Any]:
    """All code checks for one answer. `tool_calls`: the tools the turn ran ({"name": ...}), with the
    offers it opened (`offer`, Option A) and a resolved yes / no (`offer_reply`) as entries too.
    `offer_state` (`harness.offer_state` after the turn): when `available`, offers are read from it."""
    tool_calls = list(tool_calls)
    names = {c["name"] for c in tool_calls}
    claims = claimed_actions(answer)
    unbacked = [c for c in claims if not (CLAIMS[c][1] & names)]
    by_state = bool(offer_state and offer_state.get("available"))
    open_offer = (offer_state or {}).get("open_offer") if by_state else None
    if by_state:
        ask = _norm(open_offer.get("ask") or "") if open_offer else ""
        # the open offer's question is said by code from the state: not the model offering in words
        words = [s for s in sentences(answer) if not ask or _norm(s) != ask]
        text = " ".join(words)
        via_state = open_offer is not None
        spoken_offer = offered_search(text)  # an offer in words with no state behind it
        offered = (via_state and open_offer.get("action") == "quick_search") or spoken_offer
        via_tool = via_state or "offer" in names
    else:
        text = answer
        spoken_offer = offered = offered_search(answer)
        via_state = False
        via_tool = "offer" in names
    status = answer_status(text)
    return {
        "offer_check": "state" if by_state else "words",
        "offered_search": offered,
        "offered_via_tool": via_tool,
        "offered_via_state": via_state,
        "open_offer_action": open_offer.get("action") if open_offer else None,
        "offered_search_without_call": spoken_offer and "quick_search" not in names and not via_tool,
        "claimed_actions": claims,
        "claimed_action_without_tool": bool(unbacked),
        "unbacked_claims": unbacked,
        "answer_status": status,
        # the offer stood in for an answer: "I don't have that; I can search if you'd like"
        "deflected_with_offer": spoken_offer
        and "quick_search" not in names
        and not via_tool
        and status in ("partial", "deflected"),
        "tools": sorted(names),
    }
