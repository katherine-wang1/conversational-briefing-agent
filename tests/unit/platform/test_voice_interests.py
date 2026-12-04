"""Voice: the listener's interests in context, the update_interests tool, and the voice.turn prompt rules
from Kate's 2026-12-01 session (docs/feedback/2026-12-01)."""

from __future__ import annotations

import pytest

from app.agents.voice.context import turn_messages, voice_prompt
from app.agents.voice.fake_model import ScriptedModel, tool_call
from app.agents.voice.session import RECORD_TOOLS
from app.agents.voice.tools import VOICE_TOOLS
from app.contracts.session import ClientHello, Control, DebugSubscribe, Playback, Utterance
from tests.unit.cos.fixtures import interest
from tests.unit.platform.test_voice_session import Harness

INTERESTS = [
    interest("i_open", "open-weight models", "open-models", 0.45),
    interest("i_robots", "humanoid robots", "humanoids", 0.3),
]


def harness(model) -> Harness:  # noqa: ANN001
    h = Harness(model)
    h.s.interests = list(INTERESTS)
    h.store.interests = list(INTERESTS)
    return h


async def open_floor(h: Harness) -> None:
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(DebugSubscribe(enabled=True))
    await h.s.handle(Control(action="play"))
    await h.s.handle(Playback(segment_id="s4", offset_ms=0, completed=True))


# ---- prompt rules (voice.turn v8) ----------------------------------------------------------------------


def test_prompt_version_and_transcript_review_rules():
    text, version = voice_prompt()
    assert int(version) >= 9
    for rule in (
        "Your first sentence answers the exact question asked",  # (a) answer first
        "repeats or rephrases a question",  # (b) rephrase = search now
        "even if you already searched earlier in this conversation",  # (b) live 2026-12-01
        "yes runs exactly what you offered",  # (c) yes means do it (now resolved in code)
        "unless a tool result in this turn says so",  # live 2026-12-01: claimed an unsaved interest
        "is a request\n  for news",  # (d) news, not definitions
        "There are no background searches",  # (e)
        "Add no characterisation that isn't in your sources",  # (f)
        "Never say you have no memory of their interests",  # (g)
        '"My interests" never means today\'s stories',
        "update_interests(changes)",
        # live 2026-12-02 (docs/feedback/2026-12-02-run2)
        "Never talk about the listener in the third person",  # reasoning said aloud
        "Don't ask which story they meant after answering",
        "call navigate(resume_brief) at once and say nothing",  # "continue with the brief" retold the story
        "Don't restate those facts",  # answers repeated the brief
        "Don't fill the answer by repeating the brief",
        "explain it in one or two plain sentences of general",  # 2026-12-03: refused to define a PBC
    ):
        assert rule in text, rule


def test_update_interests_tool_spec():
    spec = next(t for t in VOICE_TOOLS if t.name == "update_interests")
    item = spec.parameters["properties"]["changes"]["items"]
    assert item["properties"]["op"]["enum"] == ["add", "remove", "more", "less", "pin", "unpin"]
    assert "business-and-funding" in item["properties"]["subtopic"]["enum"]
    assert item["required"] == ["op", "label"]
    assert "update_interests" in RECORD_TOOLS


def test_turn_message_lists_interests():
    msgs = turn_messages([], [], "POSITION: x", "what are my interests?", "", "a (topic, high, id=i_a)")
    assert (
        "LISTENER'S INTERESTS (long-term list, strongest first): a (topic, high, id=i_a)" in msgs[-1].content
    )


# ---- session -------------------------------------------------------------------------------------------


async def test_every_turn_carries_the_interests_list():
    model = ScriptedModel(["You follow open-weight models and humanoid robots."])
    h = harness(model)
    await open_floor(h)
    await h.s.handle(Utterance(text="what are my interests?"))
    await h.settle()
    last = model.requests[0].messages[-1].content
    assert "LISTENER'S INTERESTS" in last and "open-weight models (topic, high, id=i_open)" in last


async def test_update_interests_applies_and_refreshes_the_list():
    model = ScriptedModel(
        [
            [
                tool_call(
                    "update_interests",
                    changes=[
                        {"op": "add", "label": "Enterprise AI startups", "subtopic": "business-and-funding"},
                        {"op": "add", "label": "forward deployed engineering"},
                        {"op": "remove", "label": "robotics", "interest_id": "i_robots"},
                    ],
                )
            ],
            "Done: I've added enterprise AI startups and forward deployed engineering, and dropped robots.",
            "Anything else?",
        ]
    )
    h = harness(model)
    await open_floor(h)
    await h.s.handle(Utterance(text="add enterprise AI startups and FDE, and drop robotics"))
    await h.settle()

    labels = {i.label: i for i in h.store.interests}
    assert set(labels) == {"open-weight models", "Enterprise AI startups", "forward deployed engineering"}
    assert labels["Enterprise AI startups"].weight == pytest.approx(0.5)
    assert labels["Enterprise AI startups"].subtopic == "business-and-funding"
    assert labels["forward deployed engineering"].subtopic == "other"
    # the session's own list (shown on every turn) is replaced, strongest first
    assert {i.label for i in h.s.interests[:2]} == {"Enterprise AI startups", "forward deployed engineering"}

    # audit signals: explicit, flagged as applied so the post-session update won't redo them
    sigs = [s for s in h.store.signals if s["payload"].get("applied")]
    assert [(s["type"], s["interest_hint"]) for s in sigs] == [
        ("more_like", "Enterprise AI startups"),
        ("more_like", "forward deployed engineering"),
        ("stop_covering", "humanoid robots"),
    ]
    assert all(s["explicit"] and s["payload"]["via"] == "update_interests" for s in sigs)

    # the tool result went back to the model with the new list; the agent confirmed once
    tool_msg = next(m for m in model.requests[1].messages if m.role == "tool")
    assert (
        "added Enterprise AI startups" in tool_msg.content and "removed humanoid robots" in tool_msg.content
    )
    assert "humanoid robots (" not in tool_msg.content.split("are now:")[1]
    # live log event
    debug = [m for m in h.of("debug") if m.kind == "memory" and "interests updated" in m.text]
    assert debug and debug[0].data["name"] == "update_interests"

    # the next turn shows the new list
    await h.s.handle(Utterance(text="what are my interests now?"))
    await h.settle()
    assert "Enterprise AI startups" in model.requests[-1].messages[-1].content


async def test_update_interests_rejects_bad_arguments():
    model = ScriptedModel(
        [
            [tool_call("update_interests", changes=[])],
            "Which interest?",
        ]
    )
    h = harness(model)
    await open_floor(h)
    await h.s.handle(Utterance(text="change my interests"))
    await h.settle()
    tool_msg = next(m for m in model.requests[1].messages if m.role == "tool")
    assert tool_msg.content.startswith("<tool_error>")
    assert h.store.interests == INTERESTS


def test_prompt_reads_interest_requests_by_intent():
    """Kate's 2026-12-01 session: "take it off altogether" was applied as less, a named real interest was
    left unchanged, and a 0.5 add was called "high priority" (voice.turn v10)."""
    text, version = voice_prompt()
    assert int(version) >= 10
    for rule in (
        '"barely an interest,\n    take it off altogether" → remove (not less)',
        '"My real interests are X, Y and Z"',
        "Don't leave one of them out or unchanged",
        'never as a priority level the list doesn\'t state ("at high priority")',
    ):
        assert rule in text, rule


# ---- one tool per state change (Option A, docs/design/agent-root-causes.md cluster 3) -------------------


def test_note_preference_is_delivery_only():
    from app.agents.voice.tools import PREFERENCE_KINDS

    spec = next(t for t in VOICE_TOOLS if t.name == "note_preference")
    assert spec.parameters["properties"]["kind"]["enum"] == PREFERENCE_KINDS
    assert PREFERENCE_KINDS == ["delivery_feedback", "time_available"]
    assert "story_id" not in spec.parameters["properties"]
    item = next(t for t in VOICE_TOOLS if t.name == "update_interests").parameters["properties"]["changes"]
    assert "story_id" in item["items"]["properties"]


async def test_old_interest_kinds_on_note_preference_are_rejected():
    model = ScriptedModel([[tool_call("note_preference", kind="more_like", value="chips")], "Okay."])
    h = harness(model)
    await open_floor(h)
    await h.s.handle(Utterance(text="more like this"))
    await h.settle()
    tool_msg = next(m for m in model.requests[1].messages if m.role == "tool")
    assert tool_msg.content.startswith("<tool_error>kind must be one of")
    assert not h.store.signals


async def test_a_story_reaction_is_an_interests_change_with_the_story_as_provenance():
    model = ScriptedModel(
        [[tool_call("update_interests", changes=[{"op": "more", "label": "batteries", "story_id": "st1"}])]]
    )
    h = harness(model)
    await open_floor(h)
    await h.s.handle(Utterance(text="more like this one"))
    await h.settle()
    sig = [s for s in h.store.signals if s["payload"].get("applied")]
    got = [(s["type"], s["interest_hint"], s["story_ref"]) for s in sig]
    assert got == [("more_like", "batteries", "st1")]
    assert any(i.label == "batteries" for i in h.store.interests)


async def test_a_story_reaction_with_a_foreign_story_id_changes_nothing():
    model = ScriptedModel(
        [[tool_call("update_interests", changes=[{"op": "more", "label": "x", "story_id": "nope"}])], "Okay."]
    )
    h = harness(model)
    await open_floor(h)
    await h.s.handle(Utterance(text="more like this"))
    await h.settle()
    assert h.store.interests == INTERESTS
    assert not h.store.signals
