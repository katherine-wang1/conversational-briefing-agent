from __future__ import annotations

import json

import pytest

from app.contracts.brief import BriefScript, BriefSentence, BriefStory
from eval.voice_eval import exports as X
from eval.voice_eval.harness import CONTEXTS, load_context
from eval.voice_eval.t3 import ITEMS


def _brief() -> BriefScript:
    stories = [
        BriefStory(
            story_ref="ergo",
            slot="for_you",
            headline="Amazon releases Ergo, an open-weight model",
            why_tag="for you",
            aliases=["Amazon", "Ergo"],
        ),
        BriefStory(
            story_ref="oai",
            slot="for_you",
            headline="OpenAI struggles to close its funding round",
            why_tag="for you",
            aliases=["OpenAI"],
        ),
    ]
    sents = [
        BriefSentence(sid="s0", text="Good morning.", kind="intro"),
        BriefSentence(
            sid="s1", text="Amazon released Ergo, an open-weight model.", story_ref="ergo", kind="story"
        ),
        BriefSentence(sid="s2", text="It beats OpenAI on Amazon's tasks.", story_ref="ergo", kind="story"),
        BriefSentence(
            sid="s3", text="OpenAI is struggling to close a funding round.", story_ref="oai", kind="story"
        ),
        BriefSentence(sid="s4", text="Investors want a lower valuation.", story_ref="oai", kind="story"),
    ]
    return BriefScript(
        brief_id="br_x",
        user_id="u",
        local_date="2026-12-03",
        arm="full",
        stories=stories,
        sentences=sents,
        est_duration_s=60,
    )


def _export(name: str, rows: list[tuple[str, str, str]]) -> X.Export:
    conv = [{"session": "se1", "role": r, "text": t, "at": at, "citations": []} for r, t, at in rows]
    files = {
        "brief.json": {"id": "br_x", "script": _brief().model_dump(mode="json")},
        "conversation.json": conv,
    }
    return X.Export(name=name, path=f"docs/feedback/{name}", ref=None, commit="abc", files=files)


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("Sure", "bare reply"),
        ("Sure that would be great", "bare reply"),
        ("No it's fine you can resume", "bare reply"),
        ("Go on", "go on / back to the brief"),
        ("Oops that's what I meant you can continue with the brief now", "go on / back to the brief"),
        ("That's okay I think I'm done for the day", "ending the session"),
        ("So add World models", "interest or memory edit"),
        ("Can we go through what you have as my interests", "interest or memory edit"),
        ("Um I'm curious on", "fragment"),
        ("What's the Sierra news", None),
        ("Open AI", None),
        ("Save the question for the next brief are there any other top stories", None),
    ],
)
def test_skip_reason(text: str, reason: str | None) -> None:
    assert X.skip_reason(text) == reason


def test_kind_of() -> None:
    assert X.kind_of("Sure can you stick that as a background item for tomorrow") == "request"
    assert X.kind_of("Are you running that search") == "request"
    assert X.kind_of("What does a public benefit corporation mean") == "question"


def test_infer_position_and_last_question() -> None:
    b = _brief()
    assert X.infer_position(b, "how does Amazon's Ergo compare", "") == "s2"  # last sentence of the story
    assert X.infer_position(b, "what other stories do you have", "On the Ergo story: ...") is None
    # no distinctive word in the question: the logged answer's opening names the story
    assert X.infer_position(b, "why do they need so much money", "On the OpenAI funding round: it") == "s4"
    assert X.last_question("It rose. Want me to search? I can also bookmark it.") == "Want me to search?"
    assert X.last_question("It rose. That's all.") is None


def test_build_items_dedupes_overlapping_exports_and_keeps_provenance() -> None:
    a = _export(
        "2026-12-03-run2",
        [
            ("user", "How does Amazon's Ergo compare?", "t1"),
            ("agent", "It beats OpenAI on Amazon's tasks. Want me to search for outside tests?", "t2"),
            ("user", "Sure", "t3"),
            ("agent", "Let me check. Nothing new.", "t4"),
        ],
    )
    b = _export(
        "2026-12-03-run3",
        [
            *[(r["role"], r["text"], r["at"]) for r in a.conversation],
            ("user", "Why is that", "t5"),
            ("agent", "Because.", "t6"),
        ],
    )
    items, skipped = X.build_items([a, b])
    assert [i["question"] for i in items] == ["How does Amazon's Ergo compare?", "Why is that"]
    assert [i["id"] for i in items] == ["t3-001", "t3-002"]
    assert skipped == [{"export": "2026-12-03-run2", "text": "Sure", "reason": "bare reply"}]
    first, second = items
    assert first["memory_id"] == "2026-12-03-run2" and first["history"] == []
    assert first["position"] == {"segment_id": "s2"} and not first["brief_completed"]
    assert first["logged_answer"].startswith("It beats OpenAI")
    assert second["memory_id"] == "2026-12-03-run3"
    assert len(second["history"]) == 4 and second["history"][-1] == ["agent", "Let me check. Nothing new."]
    assert second["awaiting_reply"] is None
    assert second["position"] == {"segment_id": "s2"}  # a follow-up stays on the story
    assert second["provenance"]["commit"] == "abc" and second["provenance"]["at"] == "t5"


def test_committed_items_and_contexts_load() -> None:
    items = [json.loads(x) for x in ITEMS.read_text().splitlines() if x.strip()]
    assert 30 <= len(items) <= 40
    assert len({i["id"] for i in items}) == len(items)
    for it in items:
        assert it["question"] and it["context_id"] and it["memory_id"] and "logged_answer" in it
        assert "2026-12-02-ab" not in it["provenance"]["export"]
        assert "narrative-days" not in it["provenance"]["export"]
    for cid, mid in {(i["context_id"], i["memory_id"]) for i in items}:
        ctx = load_context(cid, mid, CONTEXTS)
        assert ctx.brief.sentences and ctx.packs and ctx.interests
        for it in items:
            if it["context_id"] == cid and it["position"]:
                assert it["position"]["segment_id"] in ctx.sids
