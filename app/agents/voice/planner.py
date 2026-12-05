"""Option B: planner / speaker (docs/design/planner-speaker.md).

`voice.architecture: planner_speaker` splits a voice turn the router sent to the model in two:

1. the **planner** (role `voice.plan`, a fast model) returns only a `PlannerDecision` as JSON: control,
   tool actions, an offer, and an answer plan. It never speaks.
2. code runs the decision (tools through the session's own tool code, the offer as `DialogueState`, control
   through `_navigate`) and speaks the confirmations it derives from the results;
3. the **speaker** (role `voice.speak`, no tools) words the answer from the plan and its EVIDENCE (the
   passages, note facts and search results the plan rests on, with their ids), streamed sentence by
   sentence as before. Every factual sentence cites that evidence (speaker prompt v2).

So speech can't carry an action, an offer or a control step: those are fields of the decision, and the
speaker has no tools and is told what has been done. The router, the dialogue state, the tools and the
streaming / TTS path are Option A's, shared by both architectures.

This module holds the pure parts: prompts, the messages for each model, the evidence set the speaker is
given (`EvidenceIndex`), and the speaker's output guard.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from app.agents.voice.context import PASSAGE_CHARS, fact_labels, load_prompt
from app.agents.voice.dialogue import Offer, PlannerDecision
from app.contracts.brief import SourcePack
from app.contracts.llm import ToolCall
from app.speech.sentence_splitter import strip_citations
from app.tools.untrusted import wrap_untrusted

PLAN_PROMPT = "voice.plan.md"
COVER_PROMPT = "voice.cover.md"  # B v3: the planner judges the retrieved evidence (coverage)
SPEAK_PROMPT = "voice.speak.md"
PLAN_REMINDER = "\n\n(Reply with the JSON decision only.)"
RESULT_CHARS = 6000  # per tool result shown to the speaker
MAX_EVIDENCE = 12  # ids from the answer plan shown to the speaker as its evidence
NOTHING_FOUND_ASK = "Want me to bookmark that question for your next brief?"
# B v3: asked after an answer the planner judged "partly" covered by the retrieved evidence
SEARCH_OFFER_ASK = "Want me to look up the rest?"
# get_story's answer when no note is stored and the corpus has nothing (context.render_stored_fallback)
NO_NOTE = "No detailed note is stored for this story"
# Said when the speaker twice produced nothing sayable and there is no evidence fact to fall back on.
NOTHING_SAID = "Sorry, I don't have a clear answer to that from what I have."


_CITED = re.compile(r"\[p:([^\]]+)\]")
_ITEM = re.compile(r"<untrusted_source\b([^>]*)>\n?(.*?)\n?</untrusted_source>", re.DOTALL)
_ATTR_ID = re.compile(r'\bid="([^"]+)"')
_ATTR_TOOL = re.compile(r'\btool="([^"]+)"')


class EvidenceIndex:
    """Citation id -> the text it stands for, for everything an answer can rest on: CORPUS facts and
    passages (from the source packs), and, as tools return them, note facts (`note:<story>:<n>`), stored
    summaries (`stored:<story>`) and search results (their doc ids). The speaker is shown its turn's
    evidence from here, so it knows which facts it may state and which ids to cite."""

    def __init__(self, packs: Iterable[SourcePack] = ()):
        packs = list(packs)
        self._facts: dict[str, list[str]] = {}  # passage id or fact label -> the first-party fact lines
        self._items: dict[str, str] = {}  # id -> one wrapped item (passage, search hit) or a cited line
        self._story_facts: dict[str, list[str]] = {}  # story_ref -> its fact lines
        for label, p, kind, pids, text in fact_labels(packs):
            line = f"- {kind}: {text} " + " ".join(f"[p:{x}]" for x in pids)
            self._story_facts.setdefault(p.story_ref, []).append(line)
            self._facts[label] = [line]
            for x in pids:
                self._facts.setdefault(x, []).append(line)
        for p in packs:
            for ps in p.passages:
                self._items[ps.passage_id] = wrap_untrusted(
                    ps.text[:PASSAGE_CHARS], tool="source_pack", id=ps.passage_id, source=ps.source
                )

    def __contains__(self, cid: object) -> bool:
        c = str(cid).strip().removeprefix("p:")
        return c in self._facts or c in self._items

    def add_result(self, text: str) -> None:
        """Register the citable parts of a tool result: lines carrying [p:id] markers (note facts, a stored
        summary) and wrapped items with an id and no markers of their own (search hits)."""
        for m in _ITEM.finditer(text):
            attrs, body = m.group(1), m.group(2)
            ident = _ATTR_ID.search(attrs)
            if ident and not _CITED.search(body):
                tool = _ATTR_TOOL.search(attrs)
                self._items.setdefault(
                    ident.group(1),
                    wrap_untrusted(body, tool=tool.group(1) if tool else "result", id=ident.group(1)),
                )
            for line in body.splitlines():
                for cid in _CITED.findall(line):
                    self._items.setdefault(cid, line.strip())

    def story_facts(self, story_ref: str | None) -> list[str]:
        return list(self._story_facts.get(story_ref or "", []))

    def render(self, ids: Iterable[str]) -> tuple[list[str], list[str]]:
        """(evidence lines for these ids, in order and without repeats; the ids that aren't known)."""
        out: list[str] = []
        unknown: list[str] = []
        for raw in ids:
            cid = str(raw).strip().removeprefix("p:")
            lines = self._facts.get(cid) or ([self._items[cid]] if cid in self._items else [])
            if not lines:
                unknown.append(cid)
            for line in lines:
                if line not in out:
                    out.append(line)
        return out, unknown


def evidence_ids(texts: Iterable[str]) -> set[str]:
    """The citable ids in evidence lines and tool results: [p:id] markers and wrapped items' id attributes."""
    out: set[str] = set()
    for t in texts:
        out.update(_CITED.findall(t))
        out.update(_ATTR_ID.findall(t))
    return out


def fallback_fact(evidence: list[str]) -> str | None:
    """A first-party fact from the evidence, as a sentence to say (with its markers), or None."""
    for line in evidence:
        if line.startswith("- fact: "):
            return line.removeprefix("- fact: ").strip()
    return None


def plan_prompt() -> tuple[str, str]:
    return load_prompt(PLAN_PROMPT)


def speak_prompt() -> tuple[str, str]:
    return load_prompt(SPEAK_PROMPT)


def cover_prompt() -> tuple[str, str]:
    return load_prompt(COVER_PROMPT)


def coverage_tail(evidence: list[str]) -> str:
    """The end of the planner's (v3) last message: the evidence retrieved for this turn, the items the
    speaker is already answering from, for the coverage verdict."""
    if not evidence:
        return "\n\n---\nEVIDENCE: none retrieved for this question."
    block, _ = _short_ids(list(evidence))
    return (
        "\n\n---\nEVIDENCE (retrieved for this question; the speaker is answering from these):\n"
        + "\n".join(block)
    )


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
        return ["PLAN: answer what they asked; short unless they ask for more."]
    a = decision.answer
    out = ["PLAN: " + (f"about story_id={a.story_id}; " if a.story_id else "") + f"length {a.length}."]
    if a.say:
        out.append(f"Gist to put in your own words, as far as the EVIDENCE supports it: {a.say}")
    return out


def speaker_tail(
    decision: PlannerDecision | None,
    ran: list[tuple[ToolCall, str]],
    *,
    evidence: list[str] = (),  # type: ignore[assignment]
    said: list[str] = (),  # type: ignore[assignment]
    ask_after: str | None = None,
    nothing_found: bool = False,
    note: str = "",
    retrieved: bool = False,
) -> tuple[str, dict[str, str]]:
    """The end of the speaker's last message: the plan, its EVIDENCE (the facts and results the answer
    may state, with the ids to cite), what the session has already said, and the question the session
    asks after the answer. Evidence ids are shown as short aliases (e1, e2, ...: a passage id is ~20
    tokens, and the speaker writes one per factual sentence); returns (tail, alias -> id) for
    `unalias`."""
    lines = ["", "", "---", *_plan_lines(decision)]
    if note:
        lines.append(note)
    looked = [(c, r) for c, r in ran if c.name in ("quick_search", "get_story")]
    aliases: dict[str, str] = {}
    if evidence or looked:
        block = list(evidence)
        for c, r in looked:
            arg = (
                c.arguments.get("query") or c.arguments.get("story_ref") or c.arguments.get("story_id") or ""
            )
            block.append(f"- from {c.name}({arg!r}), run this turn:\n{r[:RESULT_CHARS]}")
        block, aliases = _short_ids(block)
        lines.append(
            (
                "EVIDENCE (retrieved for this question: not every item bears on it, use only those that"
                " do, and never mention these items, the evidence or what you have; "
                if retrieved
                else "EVIDENCE ("
            )
            + "state only what these items say; end every factual sentence with the [p:ID] markers"
            " of the items it rests on; a quoted item's ID is its id attribute):"
        )
        lines.extend(block)
    else:
        lines.append(
            "EVIDENCE: none for this turn. State no news fact, number, name or date unless a CORPUS or"
            " STORED STORIES line says it, cited by its id; otherwise answer from the conversation, their"
            " interests or a general explanation, or say plainly that you don't have it."
        )
    failed = [
        (c, r) for c, r in ran if c.name not in ("quick_search", "get_story") and r.startswith("<tool_error>")
    ]
    for c, r in failed:
        lines.append(f"FAILED, NOT DONE: {c.name}: {r[:300]} Say plainly that it couldn't be done.")
    if nothing_found:
        lines.append(
            "The search found nothing useful (or timed out): say so in one sentence, with anything the"
            " EVIDENCE does support."
        )
    if said:
        lines.append("ALREADY SAID BY THE SESSION (don't repeat it): " + " ".join(f'"{s}"' for s in said))
    if ask_after:
        lines.append(
            f"AFTER YOU, THE SESSION SAYS: \"{ask_after}\" Don't say it or anything like it: don't mention"
            " looking anything up, searching, saving or what you could do. Just answer what you can now."
        )
    return "\n".join(lines), aliases


def _short_ids(block: list[str]) -> tuple[list[str], dict[str, str]]:
    """Replace each citable id in the evidence ([p:id] markers, id="..." attributes) by e1, e2, ..."""
    alias: dict[str, str] = {}
    for t in block:
        for m in re.finditer(r'\[p:([^\]]+)\]|\bid="([^"]+)"', t):
            cid = m.group(1) or m.group(2)
            if cid not in alias:
                alias[cid] = f"e{len(alias) + 1}"

    def sub(t: str) -> str:
        t = _CITED.sub(lambda m: f"[p:{alias[m.group(1)]}]", t)
        return _ATTR_ID.sub(lambda m: f'id="{alias[m.group(1)]}"', t)

    return [sub(t) for t in block], {v: k for k, v in alias.items()}


_ALIAS = re.compile(r"\[p:(e\d+)\]")


def unalias(sentence: str, aliases: dict[str, str]) -> str:
    """The speaker's sentence with its evidence aliases back to the real citation ids."""
    if not aliases:
        return sentence
    return _ALIAS.sub(lambda m: f"[p:{aliases.get(m.group(1), m.group(1))}]", sentence)


def speculative_tail() -> str:
    """The speaker started before the plan is known. Its words are kept only when the plan needs no
    evidence (no action, no cited passage, no story), so it is told there is none."""
    return speaker_tail(None, [])[0]


def retry_note(dropped: list[tuple[str, str]]) -> str:
    """For the speaker's second try when nothing it wrote could be said (every sentence was an offer, a
    closing question or tool text, or it wrote nothing): the listener is never left with silence."""
    why = "; ".join(f'"{s[:120]}" ({w})' for s, w in dropped[:3]) or "it was empty"
    return (
        f"YOUR LAST ATTEMPT COULD NOT BE SAID: {why}. Say the answer itself now, as plain statements: no"
        " question, no offer, no mention of tools or searching. If the EVIDENCE doesn't answer it, say so"
        " in one sentence and give what it does say."
    )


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


# The speaker is told never to talk about its material, and still says "the evidence I have doesn't
# say…" when the retrieved items only partly answer (B v3 smoke, 2026-12-05). Said as "what I have".
_MATERIAL = re.compile(
    r"\bthe (?:evidence|items|material|sources) (?:that )?i(?: was given| have| retrieved| found)\b"
    r"|^the evidence\b|\bthe evidence (?=(?:doesn['’]t|does not|only|here)\b)",
    re.IGNORECASE,
)


def speaker_form(sentence: str) -> str:
    """The speaker's sentence with talk about its material said as "what I have"."""
    return _MATERIAL.sub(lambda m: "What I have" if m.group(0)[0] == "T" else "what I have", sentence)


def speaker_violation(sentence: str) -> str | None:
    """Why a speaker sentence must not be said ("tool" text, an offer in words), or None."""
    clean, _ = strip_citations(sentence)
    if _TOOLISH.search(clean) or "[" in clean:
        return "tool text"
    if _OFFERISH.search(clean.strip()) or _WILL_ACT.search(clean):
        return "offer in words"
    return None


__all__ = [
    "COVER_PROMPT",
    "NOTHING_FOUND_ASK",
    "SEARCH_OFFER_ASK",
    "cover_prompt",
    "coverage_tail",
    "NOTHING_SAID",
    "NO_NOTE",
    "EvidenceIndex",
    "evidence_ids",
    "fallback_fact",
    "retry_note",
    "PLAN_REMINDER",
    "plan_prompt",
    "planner_offer_note",
    "speak_prompt",
    "speaker_form",
    "speaker_tail",
    "speaker_violation",
    "speculative_tail",
    "unalias",
]
