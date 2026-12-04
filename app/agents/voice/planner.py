"""Option B: planner / speaker (docs/design/planner-speaker.md).

`voice.architecture: planner_speaker` splits a voice turn the router sent to the model in two:

1. the **planner** (role `voice.plan`, a fast model) returns only a `PlannerDecision` as JSON: control,
   tool actions, an offer, and an answer plan. It never speaks.
2. code runs the decision (tools through the session's own tool code, the offer as `DialogueState`, control
   through `_navigate`) and speaks the confirmations it derives from the results;
3. the **speaker** (role `voice.speak`, no tools) words the answer from the plan, the material and the
   results, streamed sentence by sentence as before.

So speech can't carry an action, an offer or a control step: those are fields of the decision, and the
speaker has no tools and is told what has been done. The router, the dialogue state, the tools and the
streaming / TTS path are Option A's, shared by both architectures.

This module holds the pure parts: prompts, the messages for each model, and the speaker's output guard.
"""

from __future__ import annotations

import re

from app.agents.voice.context import load_prompt
from app.agents.voice.dialogue import Offer, PlannerDecision
from app.contracts.llm import ToolCall
from app.speech.sentence_splitter import strip_citations

PLAN_PROMPT = "voice.plan.md"
SPEAK_PROMPT = "voice.speak.md"
PLAN_REMINDER = "\n\n(Reply with the JSON decision only.)"
RESULT_CHARS = 6000  # per tool result shown to the speaker
NOTHING_FOUND_ASK = "Want me to bookmark that question for your next brief?"
# get_story's answer when no note is stored and the corpus has nothing (context.render_stored_fallback)
NO_NOTE = "No detailed note is stored for this story"


def plan_prompt() -> tuple[str, str]:
    return load_prompt(PLAN_PROMPT)


def speak_prompt() -> tuple[str, str]:
    return load_prompt(SPEAK_PROMPT)


def planner_offer_note(offer: Offer | None) -> str:
    """What the planner is told about the offer the listener's words reply to (closed by now)."""
    if offer is None:
        return ""
    return (
        f'THE SESSION\'S LAST TURN OFFERED: "{offer.ask}" ({offer.describe()}). The offer is now closed.'
        " If their reply asks for it, put exactly that action in actions;"
        " otherwise decide from what they said."
    )


def _plan_lines(decision: PlannerDecision | None) -> list[str]:
    if decision is None or decision.answer is None:
        return ["PLAN: answer what they asked from the material; short unless they ask for more."]
    a = decision.answer
    out = ["PLAN: " + (f"about story_id={a.story_id}; " if a.story_id else "") + f"length {a.length}."]
    if a.say:
        out.append(f"Gist to put in your own words: {a.say}")
    if a.cite:
        out.append("It rests on: " + ", ".join(f"[p:{c}]" for c in a.cite[:12]))
    return out


def speaker_tail(
    decision: PlannerDecision | None,
    ran: list[tuple[ToolCall, str]],
    *,
    said: list[str] = (),  # type: ignore[assignment]
    ask_after: str | None = None,
    nothing_found: bool = False,
    note: str = "",
) -> str:
    """The end of the speaker's last message: the plan, what ran this turn and its results, what the
    session has already said, and the question the session asks after the answer."""
    lines = ["", "", "---", *_plan_lines(decision)]
    if note:
        lines.append(note)
    looked = [(c, r) for c, r in ran if c.name in ("quick_search", "get_story")]
    if looked:
        lines.append("RESULTS (run this turn):")
        for c, r in looked:
            arg = (
                c.arguments.get("query") or c.arguments.get("story_ref") or c.arguments.get("story_id") or ""
            )
            lines.append(f"- {c.name}({arg!r}):\n{r[:RESULT_CHARS]}")
    failed = [
        (c, r) for c, r in ran if c.name not in ("quick_search", "get_story") and r.startswith("<tool_error>")
    ]
    for c, r in failed:
        lines.append(f"FAILED, NOT DONE: {c.name}: {r[:300]} Say plainly that it couldn't be done.")
    if nothing_found:
        lines.append(
            "The search found nothing useful (or timed out): say so in one sentence, with anything the"
            " material does support."
        )
    if said:
        lines.append("ALREADY SAID BY THE SESSION (don't repeat it): " + " ".join(f'"{s}"' for s in said))
    if ask_after:
        lines.append(
            f"AFTER YOU, THE SESSION SAYS: \"{ask_after}\" Don't say it or anything like it: don't mention"
            " looking anything up, searching, saving or what you could do. Just answer what you can now."
        )
    return "\n".join(lines)


def speculative_tail() -> str:
    """The speaker started before the plan is known (only kept if the plan turns out to be answer-only)."""
    return speaker_tail(None, [])


# The speaker has no tools and is told never to offer or ask: these guard that contract. A sentence that
# breaks it is not said (and is logged), whatever its wording; nothing is inferred from it.
_TOOLISH = re.compile(
    r"\btool[ _]call\b|\b(?:quick_search|get_story|bookmark_question|save_for_later|update_interests|"
    r"note_preference|session_feedback)\b|\boffer\(",
    re.IGNORECASE,
)
_OFFERISH = re.compile(
    r"^(?:(?:and|but|so|or),?\s+)?(?:i\s+(?:could|can)(?!['’]t|not)|i'd be happy to|happy to|want me to"
    r"|shall i|should i"
    r"|if you(?:'d)? (?:like|want),? i(?:\s+could|\s+can|'ll|\s+will)?"
    r"|let me know if you(?:'d)? (?:like|want))\b"
    r".{0,80}\b(?:look|search|check|dig|find|bookmark|save|add|keep|follow|pull)\b",
    re.IGNORECASE,
)
# anywhere in the sentence: the speaker announcing it would act ("…: I can look up what people say")
_WILL_ACT = re.compile(
    r"\bi\s*(?:\s(?:could|can)|'ll|\swill)\s+(?:also\s+|then\s+)?"
    r"(?:look|search|check|dig|bookmark|save|add|pull|run a search|keep (?:you|an eye))\b",
    re.IGNORECASE,
)


def speaker_violation(sentence: str) -> str | None:
    """Why a speaker sentence must not be said ("tool" text, an offer in words), or None."""
    clean, _ = strip_citations(sentence)
    if _TOOLISH.search(clean) or "[" in clean:
        return "tool text"
    if _OFFERISH.search(clean.strip()) or _WILL_ACT.search(clean):
        return "offer in words"
    return None


__all__ = [
    "NOTHING_FOUND_ASK",
    "NO_NOTE",
    "PLAN_REMINDER",
    "plan_prompt",
    "planner_offer_note",
    "speak_prompt",
    "speaker_tail",
    "speaker_violation",
    "speculative_tail",
]
