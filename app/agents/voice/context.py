"""Context assembly per turn (TDD §12.2).

[system]  voice role prompt (stable)                        ┐
[system]  BRIEF (all sentences + story ids + aliases)       │ cached prefix (cache_breakpoint)
          STORED STORIES (today's wider set, one line each) │
          CORPUS (source packs, compact)                    ┘
[user/assistant]  transcript so far (compact)
[user]    POSITION + the listener's interests + open questions + the latest utterance
          (per turn, not cached: update_interests can change the interests mid-session)
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from app.agents.voice.dialogue import command_action, reply_kind
from app.contracts.brief import BriefScript, SourcePack
from app.contracts.llm import Message
from app.contracts.notes import StoredStory, StoryNote, UserStorySet
from app.speech.sentence_splitter import strip_citations
from app.tools.untrusted import wrap_untrusted

PROMPTS = Path(__file__).parent / "prompts"
PROMPT_PATH = PROMPTS / "voice.turn.md"
PASSAGE_CHARS = 700
STORED_LINE_CHARS = 140
TRANSCRIPT_TURNS = 12


@lru_cache
def voice_prompt() -> tuple[str, str]:
    """(prompt text, version) from the front-matter file."""
    return load_prompt(PROMPT_PATH.name)


@lru_cache
def load_prompt(name: str) -> tuple[str, str]:
    """(prompt text, version) of a versioned prompt file under prompts/ (front matter `version:`)."""
    raw = (PROMPTS / name).read_text()
    version = "0"
    if raw.startswith("---"):
        _, fm, body = raw.split("---", 2)
        for line in fm.splitlines():
            if line.startswith("version:"):
                version = line.split(":", 1)[1].strip()
        raw = body
    return raw.strip(), version


def render_brief(brief: BriefScript | None) -> str:
    if brief is None:
        return "BRIEF: (no brief today)"
    lines = ["BRIEF", "Stories:"]
    for i, st in enumerate(brief.stories, 1):
        alias = f" aliases: {', '.join(st.aliases)}" if st.aliases else ""
        lines.append(f"  {i}. story_id={st.story_ref} [{st.why_tag}] {st.headline}{alias}")
    lines.append("Script (segment id | story | text):")
    for s in brief.sentences:
        text, cites = strip_citations(s.text)
        c = f" cites={','.join(s.cites or cites)}" if (s.cites or cites) else ""
        lines.append(f"  {s.sid} | {s.story_ref or '-'} | {text}{c}")
    return "\n".join(lines)


def _one_line(text: str, n: int) -> str:
    t = " ".join(text.split())
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def render_stored(story_set: UserStorySet | None) -> str:
    """L1: one line per stored story. Detail for any of them comes from `get_story` (L2)."""
    if story_set is None or not story_set.stories:
        return ""
    lines = ["STORED STORIES (today's wider set; [in brief] = covered by the spoken brief)"]
    for s in story_set.stories:
        flag = "[in brief] " if s.in_brief else ""
        line = f"  story_id={s.story_ref} {flag}{_one_line(s.headline, 120)}"
        if s.summary:
            line += f" — {_one_line(s.summary, STORED_LINE_CHARS)}"
        lines.append(line)
    return "\n".join(lines)


def note_cite_id(story_ref: str, i: int) -> str:
    return f"note:{story_ref}:{i}"


def stored_cite_id(story_ref: str) -> str:
    return f"stored:{story_ref}"


def render_note(note: StoryNote) -> str:
    """get_story result when a shared note exists: cited facts plus context, wrapped as untrusted
    (it was written from fetched web text). Fact cite ids are `note:<story_id>:<n>`."""
    out = [f"Headline: {note.headline}"]
    snippet = {src.url: src.outlet or "the outlet" for src in note.sources if src.status == "snippet"}
    for i, f in enumerate(note.facts):
        tag = ""
        if f.source_urls and all(u in snippet for u in f.source_urls):
            tag = f" (from {snippet[f.source_urls[0]]}'s own summary)"
        out.append(f"- fact: {f.text}{tag} [p:{note_cite_id(note.story_id, i)}]")
    if note.entities:
        out.append("Involved: " + ", ".join(note.entities[:12]))
    if note.context:
        out.append(f"Context: {note.context}")
    if note.why_it_matters:
        out.append(f"Why it matters: {note.why_it_matters}")
    for q in note.open_questions[:5]:
        out.append(f"- not known yet: {q}")
    if note.status == "summary":
        out.append(
            "(summary-level note: the articles could not be read; these facts are only the outlets' own"
            " headlines and summaries. Attribute them and add no detail.)"
        )
    elif note.status != "ok":
        out.append(f"(note status: {note.status}; some sources could not be read)")
    return wrap_untrusted("\n".join(out), tool="get_story", id=note.story_id)


def render_stored_fallback(story: StoredStory, *, in_corpus: bool = False) -> str:
    """get_story result when no note is stored: only the headline, summary and links (plus a pointer
    to the CORPUS when this run built a source pack for the story)."""
    body = [
        f"Headline: {story.headline}",
        f"Summary: {story.summary or '(none)'} [p:{stored_cite_id(story.story_ref)}]",
        "Sources: " + (", ".join(story.urls[:3]) or "(none)"),
    ]
    if in_corpus:
        body.append(
            f"No detailed note is stored, but the CORPUS has passages for story_id={story.story_ref}:"
            " answer from those first."
        )
    else:
        body.append(
            "No detailed note is stored for this story. Say only what the headline and summary support;"
            " for more, call quick_search or offer to bookmark the question."
        )
    return wrap_untrusted("\n".join(body), tool="get_story", id=story.story_ref)


def fact_labels(packs: list[SourcePack]) -> list[tuple[str, SourcePack, str, list[str], str]]:
    """Every CORPUS fact and reaction with a short label (f1, f2, ... in corpus order): (label, pack,
    kind, passage ids, text). The planner names an answer's evidence by these labels: a passage id is
    ~20 tokens, a label 2, and the planner's output is on the critical path of every answer."""
    out = []
    for p in packs:
        for f in p.facts:
            out.append((f"f{len(out) + 1}", p, "fact", f.passage_ids, f.text))
        if p.reaction:
            out.append((f"f{len(out) + 1}", p, "reaction", p.reaction_passage_ids, p.reaction))
    return out


def render_corpus(packs: list[SourcePack], *, labels: bool = False) -> str:
    """`labels`: each fact line carries its short label ("- fact f3: ...", planner_speaker prefixes)."""
    if not packs:
        return "CORPUS: (empty)"
    labelled = {(id(p), kind, text): lab for lab, p, kind, _, text in fact_labels(packs)} if labels else {}
    out = ["CORPUS"]
    for p in packs:
        out.append(f"## story_id={p.story_ref}: {p.headline}")
        for f in p.facts:
            lab = labelled.get((id(p), "fact", f.text))
            out.append(
                f"- fact{' ' + lab if lab else ''}: {f.text} [{', '.join('p:' + x for x in f.passage_ids)}]"
            )
        if p.reaction:
            lab = labelled.get((id(p), "reaction", p.reaction))
            pids = ", ".join("p:" + x for x in p.reaction_passage_ids)
            out.append(f"- reaction{' ' + lab if lab else ''}: {p.reaction} [{pids}]")
        for r in p.related:
            out.append(f"- related earlier: {r.headline} ({r.shown_on or 'earlier'})")
        for ps in p.passages:
            out.append(
                wrap_untrusted(
                    ps.text[:PASSAGE_CHARS],
                    tool="source_pack",
                    id=ps.passage_id,
                    url=ps.url,
                    source=ps.source,
                    kind=ps.kind,
                )
            )
    return "\n".join(out)


def prefix_messages(
    brief: BriefScript | None,
    packs: list[SourcePack],
    story_set: UserStorySet | None = None,
    prompt: str | None = None,
    *,
    labels: bool = False,
) -> list[Message]:
    """System prompt + the cached context (brief, stored set, corpus). `prompt`: another role's system
    prompt over the same context (the planner and the speaker of the planner_speaker architecture)."""
    if prompt is None:
        prompt, _ = voice_prompt()
    parts = [render_brief(brief), render_stored(story_set), render_corpus(packs, labels=labels)]
    return [
        Message(role="system", content=prompt),
        Message(role="system", content="\n\n".join(p for p in parts if p), cache_breakpoint=True),
    ]


def position_line(brief: BriefScript | None, segment_id: str | None, completed: bool) -> str:
    if brief is None:
        return "POSITION: no brief."
    if completed:
        return "POSITION: the brief has finished; this is open conversation."
    if segment_id is None:
        return "POSITION: the brief hasn't started yet."
    sids = [s.sid for s in brief.sentences]
    if segment_id not in sids:
        return f"POSITION: segment {segment_id}."
    sent = brief.sentences[sids.index(segment_id)]
    if sent.story_ref is None:
        return f"POSITION: interrupted during segment {segment_id} ({sent.kind}), not inside a story."
    refs = [st.story_ref for st in brief.stories]
    n = refs.index(sent.story_ref) + 1 if sent.story_ref in refs else "?"
    head = next((st.headline for st in brief.stories if st.story_ref == sent.story_ref), "")
    in_story = [s for s in brief.sentences if s.story_ref == sent.story_ref]
    k = [s.sid for s in in_story].index(segment_id) + 1
    # The story's sentences they've heard, spelled out (live 2026-12-02: answers retold them; the rule
    # alone wasn't enough, the model couldn't tell what had been heard).
    heard = " ".join(f"«{strip_citations(s.text)[0]}»" for s in in_story[:k] if s.kind == "story")
    # Where the brief stopped, not what the question is about: the listener may ask about any story
    # (live 2026-12-02: asked about story 1 while story 2 played, and the model reasoned aloud about the
    # mismatch).
    return (
        f"POSITION: the brief stopped in story {n} (story_id={sent.story_ref}, '{head}'), "
        f"sentence {k} (segment {segment_id}). The listener has heard every earlier story in full and, "
        f"from this one: {heard or '(only its introduction)'} Their question can be about any story: answer "
        "the story they name, without remarking on where the brief stopped."
    )


def is_resume_command(text: str) -> bool:
    """Compatibility: the control router (`dialogue.command_action`) owns the phrase lists now."""
    return command_action(text) == "resume_brief"


def is_bare_reply(text: str) -> bool:
    """Compatibility: a bare yes / no (`dialogue.reply_kind`)."""
    return reply_kind(text) is not None


def turn_messages(
    prefix: list[Message],
    history: list[tuple[str, str]],
    position: str,
    utterance: str,
    open_questions: str = "",
    interests: str = "",
    asked: str = "",
    note: str = "",
    reminder: str | None = None,
    tail: str = "",
) -> list[Message]:
    """`reminder` replaces the spoken-words reminder (the planner answers in JSON); `tail` is added after
    the utterance (the speaker's plan and results)."""
    msgs = list(prefix)
    for role, text in history[-TRANSCRIPT_TURNS:]:
        msgs.append(Message(role="user" if role == "user" else "assistant", content=text))
    extra = f"\nLISTENER'S INTERESTS (long-term list, strongest first): {interests}" if interests else ""
    extra += f"\nOPEN QUESTIONS: {open_questions}" if open_questions else ""
    if asked:
        extra += (
            f'\nYOUR LAST TURN ENDED WITH A QUESTION TO THE LISTENER: "{asked}" The brief is paused. A short '
            '"yes", "sure", "no" or "go ahead" answers that question; act on it, not on the brief.'
        )
    if note:
        extra += f"\n{note}"
    end = SPOKEN_REMINDER if reminder is None else reminder
    msgs.append(Message(role="user", content=f"{position}{extra}\n\nListener: {utterance}{tail}{end}"))
    return msgs


# Haiku-class models with reasoning off sometimes "think out loud" in the answer (live run,
# docs/smoke/2026-11-06/web-e2e): every sentence is spoken, so remind them on each turn, and drop
# sentences that are clearly narration about the listener or the prompt (is_meta_sentence).
SPOKEN_REMINDER = "\n\n(Reply with only the words you say to the listener, addressed as you.)"

# Since ARCH-1 the plan said right before a lookup ("I'll search for that.") is dropped by structure in the
# session (held until the next streamed event), so this list keeps only narration anchored at the start of
# a sentence, plus two internal tokens. Unanchored patterns could cut a sentence that also carried the
# answer ("…, so you're asking whether…").
_META = re.compile(
    r"^(?:(?:okay|ok|sure|alright|right|great),?\s+)?"
    r"(?:the (?:listener|user) (?:is|was|wants|asked|asks|means|might|seems|probably|said|says|just)\b"
    r"|the (?:listener|user)(?:'s|’s) (?:interrupt|position|question|request|last|current)\b"
    r"|i(?:'ll| will) (?:answer|respond to|address) (?:that|this|it|the question),? "
    r"(?:directly|from|based|without|in plain|plainly)\b"
    r"|they(?:'re| are) asking\b|their (?:position|question) is\b"
    r"|i should (?:answer|respond|reply|say|note|mention|ask|clarify|call|use|explain)\b"
    r"|i(?:'ll| will) answer (?:from|based)\b"
    r"|the (?:deal|story|company|one|question) they mean\b"
    r"|(?:this|that)(?:'s| is) (?:feedback|a preference)\b"
    r"|the [\"“'](?:that|this|it)\b[^\"”']{0,30}[\"”'] (?:here )?"
    r"(?:is|means|refers to|(?:most )?(?:likely|plausibly) refers to)\b)"
    r"|\bposition line\b|\bstory_id\b|\binterrupt position\b"
    # live 2026-12-02 (docs/feedback/2026-12-02-run2): "…from what I have without needing a search."
    r"|\bwithout (?:needing |doing |running )?a search\b",
    re.IGNORECASE,
)
_CORPUS = re.compile(r"\bthe corpus\b", re.IGNORECASE)


def is_meta_sentence(text: str) -> bool:
    """True for a sentence that narrates the model's reasoning instead of talking to the listener."""
    return bool(_META.search(text.strip()))


def spoken_form(text: str) -> str:
    """Replace the prompt's word "the corpus" with "what I have" before it is spoken."""
    return _CORPUS.sub(lambda m: "What I have" if m.group(0)[0] == "T" else "what I have", text)
