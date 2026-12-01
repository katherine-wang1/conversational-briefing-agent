"""Session feedback helpers (docs/feedback/CONTRACT.md).

`classify_topic` tags a piece of feedback with a coarse topic by keyword rules: no model call, so
it is free, instant and the same every time. The first matching rule wins; rules go from the most
specific complaints (speech input, audio) to the broadest (the app itself).
"""

from __future__ import annotations

import re

TOPICS = ("brief_writing", "story_choice", "length", "voice_answers", "audio", "speech_input", "app")
SOURCES = ("button", "voice", "typed")
MOMENTS = ("anytime", "brief_end", "session_end", "in_conversation")
MAX_TEXT = 4000

_RULES: list[tuple[str, tuple[str, ...]]] = [
    (
        "speech_input",
        (
            r"(didn'?t|did not|doesn'?t|does not|couldn'?t|could not|can'?t|cannot|never)"
            r" (hear|understand|catch|get) me",
            r"mis-?hear\w*",
            r"misunderst\w*",
            r"mis-?recogni\w*",
            r"transcri\w*",
            r"speech[- ]to[- ]text",
            r"speech recognition",
            r"dictation",
            r"microphone",
            r"\bmic\b",
            r"cut me off",
            r"picked up (what|my)",
            r"heard me",
        ),
    ),
    (
        "audio",
        (
            r"\baudio\b",
            r"\bvolume\b",
            r"robotic",
            r"pronounc\w*",
            r"(the|her|his|your|that) voice",
            r"voice (sounds?|was|is)",
            r"too (fast|slow|loud|quiet)",
            r"(speaking|talking|reading) (too )?(fast|slow)",
            r"playback speed",
            r"\bspeed\b",
            r"stutter\w*",
            r"glitch\w*",
            r"crackl\w*",
        ),
    ),
    (
        "length",
        (
            r"too (long|short)",
            r"\b(shorter|longer)\b",
            r"\blength\b",
            r"dragged",
            r"drag(s|ged)? on",
            r"went on",
            r"\bminutes?\b",
            r"\bquicker\b",
        ),
    ),
    (
        "voice_answers",
        (
            r"\banswer(s|ed|ing)?\b",
            r"\brepl(y|ies|ied)\b",
            r"\brespon(se|ses|ded|d)\b",
            r"when i asked",
            r"my question",
            r"you said",
            r"made (that|it|up)",
            r"hallucinat\w*",
            r"follow[- ]?up",
            r"explain\w*",
        ),
    ),
    (
        "brief_writing",
        (
            r"transition\w*",
            r"\bscript\b",
            r"\bwriting\b",
            r"\bwritten\b",
            r"wording",
            r"phrasing",
            r"repetiti\w*",
            r"repeat(s|ed|ing)? (itself|the same)",
            r"jargon",
            r"\btone\b",
            r"\bintro\w*",
            r"\boutro\b",
            r"greeting",
            r"\bflow\w*",
            r"\bforced\b",
            r"segue\w*",
            r"\bsentences?\b",
            r"cliche\w*|cliché\w*",
            r"\bwordy\b",
        ),
    ),
    (
        "story_choice",
        (
            r"\bstor(y|ies)\b",
            r"\bcover(ed|ing|age)?\b",
            r"\btopics?\b",
            r"\bheadlines?\b",
            r"irrelevant",
            r"not (interested|relevant)",
            r"(more|less) (about|on)\b",
            r"\bmissed\b",
            r"\bpick(s|ed)?\b",
            r"\bchose\b|\bchosen\b|\bchoice\b",
            r"selection",
            r"\bnews\b",
        ),
    ),
    (
        "app",
        (
            r"\bapp\b",
            r"\bbutton\b",
            r"\bscreen\b",
            r"\bmenu\b",
            r"\bpage\b",
            r"\bload(s|ed|ing)?\b",
            r"\bcrash\w*",
            r"\bfroze\b|\bfreez\w*",
            r"\bbug\w*",
            r"\btap(ped)?\b",
            r"\bclick\w*",
            r"\bui\b",
            r"layout",
            r"settings",
            r"\blog ?in\b",
            r"\bbroken\b",
        ),
    ),
]

_COMPILED = [(topic, re.compile("|".join(f"(?:{p})" for p in pats))) for topic, pats in _RULES]


def classify_topic(text: str) -> str | None:
    """The feedback's topic (one of TOPICS) by keyword rules, or None when nothing matches."""
    t = re.sub(r"\s+", " ", (text or "").lower().replace("’", "'")).strip()
    if not t:
        return None
    for topic, rx in _COMPILED:
        if rx.search(t):
            return topic
    return None
