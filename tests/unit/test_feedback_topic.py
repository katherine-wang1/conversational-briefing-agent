"""classify_topic: keyword rules for session feedback (docs/feedback/CONTRACT.md)."""

from __future__ import annotations

import pytest

from app.feedback import TOPICS, classify_topic


@pytest.mark.parametrize(
    ("text", "topic"),
    [
        ("The transitions felt forced", "brief_writing"),
        ("Too much jargon in the intro", "brief_writing"),
        ("The script was repetitive", "brief_writing"),
        ("I don't care about the crypto story, pick better ones", "story_choice"),
        ("You missed the big Nvidia news", "story_choice"),
        ("More about batteries please", "story_choice"),
        ("That was way too long", "length"),
        ("Make it shorter", "length"),
        ("It dragged on in the middle", "length"),
        ("Your answer didn't address my question", "voice_answers"),
        ("When I asked about the funding you made it up", "voice_answers"),
        ("The voice sounds robotic", "audio"),
        ("It reads too fast", "audio"),
        ("You mispronounced Anthropic", "audio"),
        ("It didn't hear me at all", "speech_input"),
        ("You keep mishearing me", "speech_input"),
        ("The transcription was garbage", "speech_input"),
        ("You cut me off before I finished", "speech_input"),
        ("The play button doesn't work", "app"),
        ("The app froze on the menu screen", "app"),
        ("great job", None),
        ("", None),
        ("   ", None),
    ],
)
def test_classify_topic(text: str, topic: str | None):
    assert classify_topic(text) == topic


def test_classify_topic_handles_curly_apostrophes_and_case():
    assert classify_topic("It DIDN’T HEAR ME") == "speech_input"


def test_classify_topic_first_rule_wins():
    # a too-long story is about length, not story choice
    assert classify_topic("The story about chips was too long") == "length"
    # an answer that was too long is still about length
    assert classify_topic("your answer was too long") == "length"


def test_topics_are_the_contract_set():
    assert set(TOPICS) == {
        "brief_writing", "story_choice", "length", "voice_answers", "audio", "speech_input", "app",
    }  # fmt: skip
