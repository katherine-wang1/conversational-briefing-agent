"""Spoken-brief finishing after C8: code rules that keep the script listenable.

Since ARCH-1 (`docs/design/dropped-sentences.md`) C8 checks, repairs and drops whole stories
(`story_check.py`), so no story loses its opening sentence and nothing here patches one in. In order:

1. **Near-duplicates** are reported, not removed: two story sentences of one story that say the same
   thing (rapidfuzz `token_set_ratio` at or above `DUP_THRESHOLD`) are logged in the notes. Removing them
   used to cut sentences; kept as a check for a few runs.
2. **Rundown.** The intro's preview of the stories is built here, from the checked teasers of the stories
   that survived, so it never names a story the listener won't hear and the count is always right.
3. Transitions of removed stories go; the script ends with an outro.

Nothing here adds an uncited news claim: the rundown is made only of checked teasers.
"""

from __future__ import annotations

from dataclasses import dataclass

from rapidfuzz import fuzz, utils

from app.agents.cos.write import DEFAULT_OUTRO, Teaser
from app.contracts.brief import BriefSentence, BriefStory

DUP_THRESHOLD = 85
DUP_MIN_WORDS = 4
NUMBER_WORDS = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]


@dataclass
class Finished:
    sentences: list[BriefSentence]
    stories: list[BriefStory]
    notes: list[str]


RUNDOWN_NAMED = 3


def _number(n: int) -> str:
    return NUMBER_WORDS[n] if 0 <= n < len(NUMBER_WORDS) else str(n)


def _join(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + f", and {items[-1]}"


def _then(items: list[str]) -> str:
    """ "a, then b and c": the order the listener will hear them."""
    if len(items) <= 1:
        return "".join(items)
    return f"{items[0]}, then {_join(items[1:])}"


def rundown_sentence(stories: list[BriefStory], teasers: dict[str, Teaser]) -> BriefSentence | None:
    if not stories:
        return None
    n = len(stories)
    what = "story" if n == 1 else "stories"
    have = [teasers[st.story_ref] for st in stories if st.story_ref in teasers]
    # A spoken rundown names at most RUNDOWN_NAMED stories: six teasers in one breath sound like a list
    # (F16); the rest are heard in the brief itself.
    have = have[:RUNDOWN_NAMED]
    phrases = [t.text for t in have]
    count = _number(n).capitalize()
    if not phrases:
        text = f"{count} {what} this morning."
    elif len(have) == n:
        text = f"{count} {what} this morning: {_join(phrases)}."
    else:
        # "starting with" only when the named stories really are the first ones heard.
        first = [st.story_ref for st in stories[: len(have)]] == [t.story_ref for t in have]
        text = (
            f"{count} {what} this morning, starting with {_then(phrases)}."
            if first
            else f"{count} {what} this morning, among them {_join(phrases)}."
        )
    cites = list(dict.fromkeys(c for t in have for c in t.cites))
    return BriefSentence(sid="rundown", text=text, kind="intro", cites=cites)


def _content_words(text: str) -> int:
    return len(utils.default_process(text).split())


def near_duplicates(sentences: list[BriefSentence], threshold: float = DUP_THRESHOLD) -> list[str]:
    """Notes for story sentences that repeat an earlier story sentence of the same story (nothing removed)."""
    notes: list[str] = []
    earlier: dict[str, list[BriefSentence]] = {}
    for s in sentences:
        if s.kind != "story" or not s.story_ref:
            continue
        for prev in earlier.setdefault(s.story_ref, []):
            if min(_content_words(prev.text), _content_words(s.text)) < DUP_MIN_WORDS:
                continue
            sc = fuzz.token_set_ratio(prev.text, s.text, processor=utils.default_process)
            if sc >= threshold:
                notes.append(f"near-duplicate ({sc:.0f}) kept: {prev.sid} and {s.sid}")
                break
        earlier[s.story_ref].append(s)
    return notes


def finish_script(
    sentences: list[BriefSentence],
    stories: list[BriefStory],
    teasers: dict[str, Teaser],
    rundown_line: BriefSentence | None = None,
) -> Finished:
    """Apply the spoken-script rules above to the post-C8 sentences."""
    notes = near_duplicates(sentences)
    live = {s.story_ref for s in sentences if s.kind == "story"}
    stories = [st for st in stories if st.story_ref in live]
    sents = [s for s in sentences if s.story_ref is None or s.story_ref in live]
    rundown = rundown_line or rundown_sentence(stories, teasers)
    if rundown is not None:
        intro_end = 1 if sents and sents[0].kind == "intro" else 0
        sents.insert(intro_end, rundown)
    if not sents or sents[-1].kind != "outro":
        sents.append(BriefSentence(sid="outro", text=DEFAULT_OUTRO, kind="outro"))
    return Finished(sents, stories, notes)
