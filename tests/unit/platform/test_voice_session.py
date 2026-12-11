from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest

from app.agents.voice.context import SPOKEN_REMINDER, is_meta_sentence, spoken_form
from app.agents.voice.fake_model import CorpusEchoModel, ScriptedModel, UnavailableModel, tool_call
from app.agents.voice.session import VoiceConfig, VoiceSession, _seconds
from app.agents.voice.store import MemorySessionStore
from app.contracts.common import TokenBudget, TraceCtx
from app.contracts.session import (
    ClientHello,
    Control,
    DebugSubscribe,
    Interrupt,
    Playback,
    Utterance,
    UtteranceAudio,
)
from app.contracts.tools import ToolContext
from app.speech.fake import FakeSTT, FakeTTS
from app.speech.sentence_splitter import SentenceSplitter, split_sentences, strip_citations
from app.tools import build_tools
from tests.unit.platform.voice_fixtures import BRIEF, PACKS


class Harness:
    def __init__(self, model, *, text_mode=True, tts=None, stt=None, tools=None, **cfg):  # noqa: ANN001
        self.out: list = []
        self.store = MemorySessionStore("sess1")
        conf = {"auto_resume_delay_s": 0.0, "idle_end_s": 0, **cfg}

        async def send(m):  # noqa: ANN001
            self.out.append(m)

        def ctx(budget: TokenBudget) -> ToolContext:
            return ToolContext(
                mode="replay", now=datetime(2026, 11, 5, tzinfo=UTC), budget=budget, trace=TraceCtx()
            )

        self.s = VoiceSession(
            session_id="sess1",
            user_id=None,
            brief=BRIEF,
            packs=PACKS,
            model=model,
            tools=tools if tools is not None else {},
            store=self.store,
            send=send,
            tool_ctx=ctx,
            tts=tts,
            stt=stt,
            config=VoiceConfig(**conf),
        )
        self.mode = {"mode": "text"} if text_mode else {"mode": "voice", "tts": "server"}

    async def settle(self) -> None:
        for _ in range(50):
            tasks = [t for t in (self.s._turn_task, self.s._resume_task) if t and not t.done()]
            if not tasks:
                return
            await asyncio.wait(tasks, timeout=1)

    def states(self) -> list[str]:
        return [m.state for m in self.out if m.type == "state"]

    def of(self, t: str) -> list:
        return [m for m in self.out if m.type == t]


async def test_scripted_text_session_interrupt_answer_resume_end():
    model = ScriptedModel(["The round was led by Gridline Ventures [p:p2]. It closed this week [p:p2]."])
    h = Harness(model)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Control(action="play"))
    brief_lines = [m for m in h.of("transcript") if m.turn_id.startswith("s")]
    assert [m.turn_id for m in brief_lines] == ["s0", "s1", "s2", "s3", "s4"]
    assert brief_lines[1].text == "Acme shipped its Voltaic battery." and brief_lines[1].citations == ["p1"]

    await h.s.handle(Interrupt(segment_id="s2", offset_ms=900))
    assert h.s.state == "LISTENING"
    h.out.clear()
    await h.s.handle(Utterance(text="who led that round?", stt="sim", end_of_speech_ts=1.0))
    await h.settle()

    answer = [m for m in h.of("transcript") if m.role == "agent" and not m.turn_id.startswith("s")]
    assert [m.text for m in answer] == ["The round was led by Gridline Ventures.", "It closed this week."]
    assert answer[0].citations == ["p2"]
    assert h.of("resume_brief")[0].segment_id == "s2"  # from the start of the interrupted sentence
    # the floor is open while the resume delay runs (the listener may go on talking: VO-11)
    assert h.states() == ["THINKING", "SPEAKING_ANSWER", "OPEN_FLOOR", "PLAYING_BRIEF"]
    resumed = [m.turn_id for m in h.of("transcript") if m.role == "agent" and m.turn_id.startswith("s")]
    assert resumed == ["s2", "s3", "s4"]
    assert not h.of("tts_chunk")  # text mode

    # the request carried the cached prefix + position
    req = model.requests[0]
    assert req.messages[1].cache_breakpoint and "story_id=st1" in req.messages[1].content
    assert "story 1 (story_id=st1" in req.messages[-1].content and "sentence 2" in req.messages[-1].content

    await h.s.handle(Playback(segment_id="s4", offset_ms=1200, completed=True))
    assert h.s.state == "OPEN_FLOOR"
    await h.s.handle(Control(action="end"))
    assert h.s.state == "ENDED"
    assert h.store.session["end_reason"] == "natural"
    assert ("memory_update", {"session_id": "sess1"}) in h.store.jobs
    roles = [(t["role"], t.get("action")) for t in h.store.turns]
    assert roles == [("system", "interrupt"), ("user", None), ("agent", "answer")]
    assert h.store.turns[2]["citations"] == ["p2"]
    assert h.store.turns[0]["playback_pos"]["segment_id"] == "s2"
    assert [s["type"] for s in h.store.signals] == ["dive"]


async def test_voice_mode_streams_tts_chunks_per_sentence():
    tts = FakeTTS()
    h = Harness(ScriptedModel(["First point [p:p1]. Second point."]), text_mode=False, tts=tts)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Control(action="play"))
    assert not h.of("transcript")  # voice mode: the client plays the manifest itself
    await h.s.handle(Interrupt(segment_id="s1", offset_ms=10))
    await h.s.handle(Utterance(text="more?"))
    await h.settle()
    chunks = h.of("tts_chunk")
    assert [c.seq for c in chunks] == [1, 2]
    assert tts.calls == ["First point.", "Second point."]  # citation markers never reach TTS
    assert chunks[0].sentence_id.endswith("-1")


async def test_interrupt_during_answer_cancels_and_keeps_brief_position():
    model = ScriptedModel(["A long answer sentence one. " * 20], chunk=3, delay_s=0.001)
    h = Harness(model, auto_resume=True, auto_resume_delay_s=5)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Control(action="play"))
    await h.s.handle(Interrupt(segment_id="s3", offset_ms=0))
    await h.s.handle(Utterance(text="what?"))
    for _ in range(100):
        if h.s.state == "SPEAKING_ANSWER":
            break
        await asyncio.sleep(0.005)
    await h.s.handle(Interrupt(segment_id=None, offset_ms=0))
    assert h.s.state == "LISTENING"
    assert h.s.interrupted_at["segment_id"] == "s3"  # brief position kept
    agent_turn = [t for t in h.store.turns if t["role"] == "agent"][0]
    assert agent_turn["action"] == "interrupted"
    await h.s.handle(Control(action="resume"))
    assert h.of("resume_brief")[-1].segment_id == "s3"


async def test_tools_bookmark_save_preference_and_story_validation():
    model = ScriptedModel(
        [
            [
                tool_call("bookmark_question", question="Who else bid?", story_id="st1"),
                tool_call("save_for_later", story_id="st1"),
                tool_call("note_preference", kind="time_available", value="5 minutes"),
                tool_call("save_for_later", story_id="someone-elses-story"),
            ],
            "I'll follow up on that tomorrow.",
        ]
    )
    h = Harness(model)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Control(action="play"))
    await h.s.handle(Interrupt(segment_id="s1", offset_ms=0))
    await h.s.handle(Utterance(text="remind me who else bid, and save this"))
    await h.settle()
    assert len(h.of("bookmark_created")) == 1
    assert h.store.questions[0]["story_ref"] == "st1"
    assert ("followup_research", {"question_id": h.store.questions[0]["id"]}) in h.store.jobs
    assert h.store.saved == ["st1"]
    assert h.store.session["time_available_s"] == 300
    types = [s["type"] for s in h.store.signals]
    assert types[:3] == ["bookmark", "save_for_later", "time_available"]
    tool_msgs = [m for m in model.requests[1].messages if m.role == "tool"]
    assert "unknown story_id" in tool_msgs[-1].content


async def test_session_feedback_tool_stores_feedback_and_logs_it():
    model = ScriptedModel(
        [
            [
                tool_call("session_feedback", text="  that transition was   forced ", story_id="st2"),
                tool_call("note_preference", kind="delivery_feedback", value="shorter transitions"),
            ],
            "Got it, I've noted that.",
            [tool_call("session_feedback", text="   ")],
            "Okay.",
            [tool_call("session_feedback", text="wrong story", story_id="someone-elses-story")],
            "Okay.",
            [tool_call("session_feedback", text="the app keeps freezing")],
            "Noted.",
        ]
    )
    h = Harness(model)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(DebugSubscribe(enabled=True))
    await h.s.handle(Control(action="play"))
    await h.s.handle(Interrupt(segment_id="s1", offset_ms=0))
    await h.s.handle(Utterance(text="that transition was forced, keep them shorter"))
    await h.settle()
    fb = h.store.feedback
    assert len(fb) == 1
    row = dict(fb[0])
    assert row.pop("id").startswith("fb_")
    assert row == {
        "text": "that transition was forced",
        "source": "voice",
        "moment": "in_conversation",
        "topic": "brief_writing",
        "brief_id": "br1",
        "session_id": "sess1",
        "story_ref": "st2",
    }
    # the preference still goes to memory, separately
    assert [s["type"] for s in h.store.signals if s["type"] == "delivery_feedback"] == ["delivery_feedback"]
    tool_msgs = [m for m in model.requests[1].messages if m.role == "tool"]
    assert tool_msgs[0].content.startswith("feedback saved")
    logs = [m.text for m in h.of("debug") if m.kind == "tool"]
    assert any(t.startswith("feedback saved (brief_writing): that transition was forced") for t in logs)
    answer = [m.text for m in h.of("transcript") if m.role == "agent" and not m.turn_id.startswith("s")]
    assert answer == ["Got it, I've noted that."]

    # empty text and a foreign story id are rejected; nothing is stored
    await h.s.handle(Utterance(text="hmm"))
    await h.settle()
    tool_msgs = [m for m in model.requests[-1].messages if m.role == "tool"]
    assert "text is required" in tool_msgs[-1].content
    assert len(h.store.feedback) == 1
    await h.s.handle(Utterance(text="wrong story"))
    await h.settle()
    tool_msgs = [m for m in model.requests[-1].messages if m.role == "tool"]
    assert "unknown story_id" in tool_msgs[-1].content
    assert len(h.store.feedback) == 1
    await h.s.handle(Utterance(text="the app keeps freezing"))
    await h.settle()
    assert [f["text"] for f in h.store.feedback] == ["that transition was forced", "the app keeps freezing"]
    assert h.store.feedback[1]["topic"] == "app" and h.store.feedback[1]["story_ref"] is None


async def test_an_acknowledgement_is_said_once_and_only_after_the_record_call():
    """Live 2026-11-30: the model said the acknowledgement in the same round as session_feedback, then
    said it again after the tool result. Now the one before the call is never said (Option A item 2):
    the round after the result says it, once."""
    model = ScriptedModel(
        [
            ["Got it, I've noted that.", tool_call("session_feedback", text="the voice is a bit fast")],
            "Got it, I've noted that.",
        ]
    )
    h = Harness(model)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Control(action="play"))
    await h.s.handle(Interrupt(segment_id="s1", offset_ms=0))
    await h.s.handle(Utterance(text="the voice is a bit fast"))
    await h.settle()
    assert len(model.requests) == 2
    answer = [m.text for m in h.of("transcript") if m.role == "agent" and not m.turn_id.startswith("s")]
    assert answer == ["Got it, I've noted that."]
    assert [f["text"] for f in h.store.feedback] == ["the voice is a bit fast"]

    model = ScriptedModel(
        [
            ["Noted.", tool_call("session_feedback", text="x", story_id="someone-elses-story")],
            [tool_call("session_feedback", text="that story was off")],
        ]
    )
    h = Harness(model)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Control(action="play"))
    await h.s.handle(Interrupt(segment_id="s1", offset_ms=0))
    await h.s.handle(Utterance(text="that story was off"))
    await h.settle()
    assert len(model.requests) >= 2
    assert [f["text"] for f in h.store.feedback] == ["that story was off"]


async def test_quick_search_filler_timeout_and_limit():
    class SlowSearch:
        name = "search"

        async def __call__(self, ctx, **kw):  # noqa: ANN001,ANN003
            await asyncio.sleep(1)

    model = ScriptedModel(
        [
            [
                tool_call("quick_search", query="a"),
                tool_call("quick_search", query="b"),
                tool_call("quick_search", query="c"),
            ],
            "I couldn't check that.",
        ]
    )
    h = Harness(model, tools={"search": SlowSearch()}, quick_search_timeout_s=0.05)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Utterance(text="check the price"))
    await h.settle()
    texts = [m.text for m in h.of("transcript") if m.role == "agent"]
    assert texts == ["Let me check.", "I couldn't check that."]
    results = [m.content for m in model.requests[1].messages if m.role == "tool"]
    assert "timed out" in results[0] and "timed out" in results[1] and "limit reached" in results[2]
    assert h.s.state == "OPEN_FLOOR"  # brief never started: nothing to resume


async def test_quick_search_uses_search_tool_and_unavailable_live(tmp_path):
    from tests.unit.platform.archive_fixture import build_fixture_archive

    tools = build_tools(
        archive=build_fixture_archive(tmp_path / "a.sqlite"), search_provider="", search_api_key=""
    )
    model = ScriptedModel([tool_call("quick_search", query="Voltaic battery"), "Found it."])
    h = Harness(model, tools=tools)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Utterance(text="search voltaic"))
    await h.settle()
    tool_msg = [m for m in model.requests[1].messages if m.role == "tool"][0].content
    assert "<untrusted_source" in tool_msg and "Voltaic" in tool_msg


async def test_navigation_skip_and_end_and_not_reached():
    model = ScriptedModel([tool_call("navigate", action="end_session")])
    h = Harness(model)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Control(action="play"))
    await h.s.handle(Playback(segment_id="s1", offset_ms=0))
    await h.s.handle(Control(action="skip"))
    assert h.of("resume_brief")[-1].segment_id == "s3"
    await h.s.handle(Interrupt(segment_id="s3", offset_ms=10))
    await h.s.handle(Utterance(text="we are finished here, thanks"))
    await h.settle()
    assert h.s.state == "ENDED" and h.store.session["end_reason"] == "cut_short"
    types = [(s["type"], s["story_ref"]) for s in h.store.signals]
    assert ("skip", "st1") in types
    assert not any(t == "not_reached" for t, _ in types)  # st2 was reached (s3)


async def test_idle_timeout_ends_session():
    h = Harness(ScriptedModel([]), idle_end_s=0.05)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Control(action="play"))
    await h.s.handle(Playback(segment_id="s4", offset_ms=0, completed=True))
    await asyncio.sleep(0.15)
    assert h.s.state == "ENDED" and h.store.session["end_reason"] == "idle"


async def test_server_stt_and_unavailable_model():
    h = Harness(UnavailableModel(), stt=FakeSTT())
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    import base64

    await h.s.handle(UtteranceAudio(format="webm/opus", data_b64=base64.b64encode(b"hello there").decode()))
    await h.settle()
    assert h.of("transcript")[0].text == "hello there"
    assert h.of("error")[0].code == "turn_failed"
    h2 = Harness(ScriptedModel([]))
    await h2.s.handle(UtteranceAudio(format="webm/opus", data_b64=""))
    assert h2.of("error")[0].code == "stt_unavailable"


async def test_corpus_echo_dev_model_answers_with_citation():
    h = Harness(CorpusEchoModel())
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Control(action="play"))
    await h.s.handle(Interrupt(segment_id="s2", offset_ms=0))
    await h.s.handle(Utterance(text="who led it?"))
    await h.settle()
    ans = [m for m in h.of("transcript") if m.role == "agent" and not m.turn_id.startswith("s")]
    assert "Gridline" in ans[0].text and ans[0].citations == ["p2"]


def test_sentence_splitter():
    sp = SentenceSplitter()
    out = sp.feed("Dr. Smith raised $3.5M from U.S. investors [p:a1]. Then")
    assert out == ["Dr. Smith raised $3.5M from U.S. investors [p:a1]."]
    assert sp.feed(" more. ") == []  # wait: a citation may still follow the period
    assert sp.feed("[p:z] And e.g. this") == ["Then more. [p:z]"]
    assert sp.flush() == ["And e.g. this"]
    assert split_sentences("One. Two! Three?") == ["One.", "Two!", "Three?"]
    assert strip_citations("Acme raised $5M [p:d1.2] [p:x].") == ("Acme raised $5M.", ["d1.2", "x"])
    assert _seconds("5 minutes") == 300 and _seconds("90") == 90


@pytest.mark.parametrize("bad", ["hello", '{"type":"nope"}'])
def test_protocol_rejects_garbage(bad):
    from pydantic import TypeAdapter, ValidationError

    from app.contracts.session import ClientMessage

    with pytest.raises(ValidationError):
        TypeAdapter(ClientMessage).validate_json(bad)


# Seen live (docs/smoke/2026-11-06/web-e2e): Haiku with reasoning off narrated its plan, and every
# sentence was spoken.
@pytest.mark.parametrize(
    "text",
    [
        "The listener is asking about China blocking a deal, and their position is on story 2.",
        "The deal they mean is SoftBank's acquisition of ABB Robotics, so I'll answer from that story.",
        "I should answer about the China block and note the mismatch briefly.",
        'The "that deal" most plausibly refers to the SoftBank and ABB Robotics block, which is story 6.',
        # live 2026-11-30 (docs/smoke/2026-11-30/feedback-live), said before a session_feedback call
        "This is feedback about the brief itself, so I'll record it.",
        "That's a preference, so I'll note it.",
        'The listener said "sure," which answers my offer.',
        'The "that" here is the MemoraX sweep, so you\'re asking whether anyone independent is backing it.',
        # live 2026-12-02 (docs/feedback/2026-12-02-run2): asked about story 1 while story 2 played
        "The listener's interrupt position is on the Nvidia story, but they're asking about cryptography "
        "and quantum computing, which is the first story.",
        "I'll answer that directly, in plain language, from what I have without needing a search.",
    ],
)
def test_meta_sentences_are_detected(text):  # noqa: ANN001
    assert is_meta_sentence(text)


@pytest.mark.parametrize(
    "text",
    [
        "China's regulators prohibited the acquisition.",
        "This is the story about Anthropic launching new Claude models.",
        "I should have more on that tomorrow.",
        "The user base grew 40 percent.",
        "It likely refers to a 2025 law.",
        "Got it, I've noted that.",
        "This is the feedback loop regulators worried about.",
        "I'll look into that before your next brief.",
        "I'll look for that in your next brief.",
        "So I'll keep an eye on it for you.",
        "Okay, that's the brief for today.",
        "Sure, the deal closed in March.",
        "I can run a search for a Mem0 comparison if you'd like.",
        "The search turned up general commentary rather than specific news.",
        "The deal is worth 2 billion dollars.",
        # unanchored patterns used to cut these (ARCH-1): they carry the answer
        "MemoraX leads the benchmark, so you're asking whether anyone independent backs it, and no one has.",
        "The term most plausibly refers to the 2025 export rule, which bans the sale.",
        "The listener count for the show doubled this year.",
        "I'll answer that in your next brief once the filing is public.",
        "They searched without a warrant, the lawsuit says.",
    ],
)
def test_normal_sentences_are_spoken(text):  # noqa: ANN001
    assert not is_meta_sentence(text)


# live 2026-12-01 (docs/smoke/2026-12-01/live): plans said before a quick_search call. Since ARCH-1 they
# are dropped because a lookup call follows them, not by their wording.
PLANS = [
    "I'll search for recent news on vertical AI startups.",
    "I'll run one more search, narrowed to Mem0 and the leaderboard.",
    "Mem0 is the comparison you're after, so I'll search for a direct benchmark on the two.",
    "I'll check whether MemoraX has published a paper on its system.",
    "Okay, I'll look for a direct MemoraX versus Mem0 comparison now.",
]


@pytest.mark.parametrize("plan", PLANS)
async def test_the_sentence_before_a_lookup_is_not_said(plan):  # noqa: ANN001
    tts = FakeTTS()
    model = ScriptedModel(
        [["Good question. " + plan, tool_call("get_story", story_id="st1")], "It was Gridline [p:p2]."]
    )
    h = Harness(model, text_mode=False, tts=tts)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Utterance(text="who led it?"))
    await h.settle()
    assert tts.calls == ["Good question.", "It was Gridline."]
    said = [m for m in model.requests[1].messages if m.role == "assistant"][-1].content
    assert said == "Good question."  # the history holds what was said, not the dropped plan


async def test_the_same_sentence_without_a_lookup_is_said():
    tts = FakeTTS()
    model = ScriptedModel([PLANS[0] + " Then I'll tell you what I find."])
    h = Harness(model, text_mode=False, tts=tts)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Utterance(text="anything on vertical AI?"))
    await h.settle()
    assert tts.calls[0] == PLANS[0]


async def test_an_announcement_before_an_action_is_not_said_and_the_result_is_confirmed():
    """Option A item 2: nothing about an action is spoken before its result is back. The announcement
    before update_interests is dropped; the next round speaks after the result."""
    tts = FakeTTS()
    ack = "Got it, I'll keep you posted on Ergo."
    model = ScriptedModel(
        [
            [
                ack,
                tool_call(
                    "update_interests", changes=[{"op": "add", "label": "Ergo", "kind": "keep_posted"}]
                ),
            ],
            "Done, I'll keep you posted on Ergo.",
        ]
    )
    h = Harness(model, text_mode=False, tts=tts)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Utterance(text="keep me posted on Ergo"))
    await h.settle()
    assert tts.calls == ["Done, I'll keep you posted on Ergo."]
    tool_msg = next(m for m in model.requests[1].messages if m.role == "tool")
    assert "applied: added Ergo" in tool_msg.content and "I'll keep you posted on Ergo" in tool_msg.content


async def test_text_after_an_action_call_in_the_same_round_is_not_said_before_it_runs():
    model = ScriptedModel(
        [
            [
                tool_call("save_for_later", story_id="st1"),
                "Saved it for you.",
            ],
            "",
        ]
    )
    h = Harness(model)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Utterance(text="save this"))
    await h.settle()
    said = [m.text for m in h.of("transcript") if m.role == "agent"]
    # the model's own "Saved it" came before the result: dropped; it said nothing after, so the
    # confirmation derived from the result is said
    assert said == ["I've saved that story for later."]
    assert h.store.saved == ["st1"]


async def test_a_failed_action_is_never_confirmed():
    model = ScriptedModel(
        [
            ["Saved.", tool_call("save_for_later", story_id="someone-elses-story")],
            "",
        ]
    )
    h = Harness(model)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Utterance(text="save this"))
    await h.settle()
    said = [m.text for m in h.of("transcript") if m.role == "agent"]
    assert said == [] and h.store.saved == []


async def test_tts_gets_the_previous_sentence_as_context():
    class CtxTTS(FakeTTS):
        def __init__(self):
            super().__init__()
            self.contexts: list[str | None] = []

        async def synthesize(self, text, *, voice=None, context=None):  # noqa: ANN001
            self.contexts.append(context)
            return await super().synthesize(text, voice=voice)

    tts = CtxTTS()
    model = ScriptedModel(["Ergo raised money. She is an adviser to the board."])
    h = Harness(model, text_mode=False, tts=tts)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Utterance(text="tell me more"))
    await h.settle()
    assert tts.contexts == [None, "Ergo raised money."]


def test_spoken_form_hides_the_word_corpus():
    assert spoken_form("The corpus doesn't name them, and nothing in the corpus gives a date.") == (
        "What I have doesn't name them, and nothing in what I have gives a date."
    )


async def test_meta_sentences_are_not_spoken_and_the_turn_asks_for_spoken_words():
    tts = FakeTTS()
    model = ScriptedModel(
        ["The listener is asking about the round. I should answer from story 1. It was Gridline [p:p2]."]
    )
    h = Harness(model, text_mode=False, tts=tts)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Control(action="play"))
    await h.s.handle(Interrupt(segment_id="s1", offset_ms=10))
    await h.s.handle(Utterance(text="who led it?"))
    await h.settle()
    assert tts.calls == ["It was Gridline."]
    assert [m.text for m in h.of("transcript") if m.role == "agent"] == ["It was Gridline."]
    assert model.requests[0].messages[-1].content.endswith(SPOKEN_REMINDER)


def test_voice_turn_budget_fits_every_tool_round():
    """Live 2026-11-30: one voice.turn round was ~27k input tokens (20 stored stories with notes), and
    the 30k per-turn budget refused the round after any tool call ("Sorry, I can't look into that
    right now." instead of the acknowledgement). The configured budget must fit max_tool_rounds such
    rounds."""
    from app.config import loader

    cfg = VoiceConfig.from_agent_config(loader.agent())
    assert cfg.turn_input_tokens >= cfg.max_tool_rounds * 30_000


# ---- VO-11: conversation-aware resume ---------------------------------------------------------------


async def _interrupted(model, **cfg):  # noqa: ANN001,ANN003
    h = Harness(model, **cfg)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Control(action="play"))
    await h.s.handle(Interrupt(segment_id="s2", offset_ms=400))
    return h


async def test_answer_ending_with_a_question_holds_the_brief():
    model = ScriptedModel(["Gridline led it [p:p2]. Want me to search for the other investors?"])
    h = await _interrupted(model)
    await h.s.handle(Utterance(text="who led the round?"))
    await h.settle()
    assert h.of("resume_brief") == []  # nothing resumes by itself
    assert h.s.state == "OPEN_FLOOR" and h.s.interrupted_at["segment_id"] == "s2"
    assert h.of("state")[-1].awaiting_reply is True


async def test_bare_yes_answers_the_question_and_is_not_an_interruption():
    model = ScriptedModel(
        ["Gridline led it [p:p2]. Want me to search for the other investors?", "Searching found two more."]
    )
    h = await _interrupted(model)
    await h.s.handle(Utterance(text="who led the round?"))
    await h.settle()
    await h.s.handle(Utterance(text="Sure."))
    await h.settle()
    last = model.requests[1].messages[-1].content
    asked = '"Want me to search for the other investors?"'
    assert f"YOUR LAST TURN ENDED WITH A QUESTION TO THE LISTENER: {asked}" in last
    assert h.of("resume_brief")[-1].segment_id == "s2"  # no question this time: back to the same sentence


async def test_go_on_resumes_at_the_interrupted_sentence_without_a_model_call():
    model = ScriptedModel(["Gridline led it [p:p2]. Want me to search for the other investors?"])
    h = await _interrupted(model)
    await h.s.handle(Utterance(text="who led the round?"))
    await h.settle()
    await h.s.handle(Utterance(text="Okay, go on."))
    await h.settle()
    assert len(model.requests) == 1
    assert h.of("resume_brief")[-1].segment_id == "s2" and h.s.state == "PLAYING_BRIEF"
    assert h.s.awaiting_reply is None


async def test_a_longer_remark_ending_in_continue_with_the_brief_resumes_without_a_model_call():
    # live 2026-12-02 (docs/feedback/2026-12-02-run2): this went to the model, which retold the story first
    model = ScriptedModel(["Gridline led it [p:p2]. Want me to search for the other investors?"])
    h = await _interrupted(model)
    await h.s.handle(Utterance(text="who led the round?"))
    await h.settle()
    await h.s.handle(Utterance(text="Oops that's what I meant you can continue with the brief now"))
    await h.settle()
    assert len(model.requests) == 1
    assert h.of("resume_brief")[-1].segment_id == "s2" and h.s.state == "PLAYING_BRIEF"


async def test_history_keeps_the_citation_markers_the_listener_never_hears():
    """Option A item 5: the model's own earlier answers keep their [p:...] markers, so it keeps citing."""
    model = ScriptedModel(["Gridline led it [p:p2]. It was a surprise.", "Two more firms joined [p:p1]."])
    h = await _interrupted(model, auto_resume=False)
    await h.s.handle(Utterance(text="who led it?"))
    await h.settle()
    await h.s.handle(Utterance(text="who else?"))
    await h.settle()
    prior = [m.content for m in model.requests[1].messages if m.role == "assistant"]
    assert prior == ["Gridline led it [p:p2]. It was a surprise."]
    said = [m.text for m in h.of("transcript") if m.role == "agent" and not m.turn_id.startswith("s")]
    assert said[0] == "Gridline led it."  # what is shown and spoken has none


def test_prompt_contradictions_from_the_root_cause_doc_are_gone():
    from app.agents.voice.context import voice_prompt

    text, version = voice_prompt()
    assert int(version) >= 18
    assert 'Say "my sources" or "the reports I have"' not in text  # vs "never talk about your material"
    assert "shall I go\n  back to the brief" not in text and "shall I go back to the brief" not in text
    assert "except the [p:...] citation\nmarkers" in text  # "spoken word for word" vs the markers
    assert "or offer to look into it" not in text  # one offers policy
    assert "Then say one short acknowledgement" not in text  # actions are confirmed after the result


async def test_control_commands_are_routed_in_code_with_no_model_call():
    """Option A item 4: one server-side router for voice and typed input."""
    model = ScriptedModel([])
    h = await _interrupted(model)  # stopped in st1 at s2
    await h.s.handle(Utterance(text="Can you start this story again from the top?"))
    await h.settle()
    rb = h.of("resume_brief")[-1]
    assert (rb.segment_id, rb.immediate) == ("s1", True) and h.s.state == "PLAYING_BRIEF"
    await h.s.handle(Interrupt(segment_id="s2", offset_ms=0))
    await h.s.handle(Utterance(text="Skip this one."))
    await h.settle()
    assert h.of("resume_brief")[-1].segment_id == "s3"
    assert ("skip", "st1") in [(s["type"], s["story_ref"]) for s in h.store.signals]
    await h.s.handle(Interrupt(segment_id="s3", offset_ms=0))
    await h.s.handle(Utterance(text="previous story"))
    await h.settle()
    assert h.of("resume_brief")[-1].segment_id == "s1"
    assert model.requests == []
    users = [m.text for m in h.of("transcript") if m.role == "user"]
    assert users[-1] == "previous story"  # the client's pending line is answered
    assert [t["action"] for t in h.store.turns if t["role"] == "user"][-1] == "control:previous_story"


async def test_stop_holds_until_resumed_and_cancels_a_turn_in_flight():
    model = ScriptedModel(["A long answer. " * 40, "x"], chunk=2, delay_s=0.002)
    h = await _interrupted(model)
    await h.s.handle(Utterance(text="tell me more"))
    await asyncio.sleep(0.01)
    await h.s.handle(Control(action="stop"))  # the client's stop control / "stop" said / headphones
    await h.settle()
    assert h.s.dialogue.hold_reason == "stopped" and h.of("state")[-1].awaiting_reply is True
    agent = [t for t in h.store.turns if t["role"] == "agent"]
    assert agent and agent[-1]["action"] == "interrupted"
    await asyncio.sleep(0.05)
    assert h.of("resume_brief") == []  # nothing resumes by itself
    await h.s.handle(Utterance(text="stop"))  # typed or said: the same hold
    assert h.s.dialogue.hold_reason == "stopped"
    await h.s.handle(Control(action="resume"))
    assert h.of("resume_brief")[-1].segment_id == "s2" and h.s.dialogue.hold_reason is None


async def test_say_that_again_after_an_answer_goes_to_the_model():
    model = ScriptedModel(["Gridline led it [p:p2].", "Gridline Ventures led the round [p:p2]."])
    h = await _interrupted(model, auto_resume=False)
    await h.s.handle(Utterance(text="who led it?"))
    await h.settle()
    await h.s.handle(Utterance(text="Say that again."))
    await h.settle()
    assert len(model.requests) == 2


async def test_the_model_navigate_call_plays_at_once():
    model = ScriptedModel([tool_call("navigate", action="previous_story")])
    h = Harness(model)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Control(action="play"))
    await h.s.handle(Interrupt(segment_id="s3", offset_ms=0))
    await h.s.handle(Utterance(text="hmm can we hear the battery one once more"))
    await h.settle()
    rb = h.of("resume_brief")[-1]
    assert (rb.segment_id, rb.immediate) == ("s1", True)


async def test_the_wind_up_before_resuming_the_brief_is_not_said():
    tts = FakeTTS()
    model = ScriptedModel([["Back to the Gridline story now.", tool_call("navigate", action="resume_brief")]])
    h = await _interrupted(model, text_mode=False, tts=tts)
    await h.s.handle(Utterance(text="sorry, carry on, I pressed that by accident"))
    await h.settle()
    assert tts.calls == []
    assert h.of("resume_brief")[-1].segment_id == "s2"


def test_resume_and_reply_matchers():
    from app.agents.voice.context import is_bare_reply, is_resume_command

    for t in (
        "go on",
        "Okay, go on.",
        "continue please",
        "back to the brief",
        "let's keep going",
        "Oops that's what I meant you can continue with the brief now",
        "got it thanks, go back to the brief",
    ):
        assert is_resume_command(t), t
    for t in (
        "go on about Nvidia",
        "continue with the Ergo comparison",
        "sure",
        "tell me more",
        "Continue the brief but first what is Megaspeed",
        "what did the brief say before you go back to the brief",
        "why did you skip that? go back to the brief",
    ):
        assert not is_resume_command(t), t
    for t in ("sure", "Sure.", "yes please", "no thanks", "Yeah, go ahead.", "not now"):
        assert is_bare_reply(t), t
    for t in ("sure, what about Nvidia?", "yes I want more on Ergo", "go on"):
        assert not is_bare_reply(t), t


async def test_a_question_followed_by_more_sentences_holds_the_brief_through_the_offer_state():
    """Live 2026-12-01: "Which one would you like? You offered both, and…" asks, then explains. The hold
    comes from the open offer (a choice), not from where the question mark is (Option A item 3)."""
    model = ScriptedModel(
        [
            [
                "You offered both, so I want to pick the right one. It matters for the search.",
                tool_call("offer", action="choose", ask="Which one would you like?"),
            ]
        ]
    )
    h = await _interrupted(model)
    await h.s.handle(Utterance(text="sure"))
    await h.settle()
    assert h.of("resume_brief") == [] and h.s.awaiting_reply == "Which one would you like?"
    assert h.of("state")[-1].awaiting_reply is True
    said = [m.text for m in h.of("transcript") if m.role == "agent" and not m.turn_id.startswith("s")]
    assert said[-1] == "Which one would you like?"


async def test_without_an_offer_only_a_final_question_holds_and_a_rhetorical_one_does_not():
    # fallback (no offer tool used): the last sentence asks → hold
    h = await _interrupted(ScriptedModel(["Gridline led it [p:p2]. Want the other investors?"]))
    await h.s.handle(Utterance(text="who led it?"))
    await h.settle()
    assert h.s.dialogue.hold_reason == "question" and h.of("resume_brief") == []
    # a rhetorical question inside a closed answer → resume (it used to hold the brief: section D2)
    h = await _interrupted(
        ScriptedModel(["Why does it matter? Because the round doubles its runway [p:p2]."])
    )
    await h.s.handle(Utterance(text="why does it matter?"))
    await h.settle()
    assert h.s.dialogue.hold_reason is None and h.of("resume_brief")[-1].segment_id == "s2"


# ---- Option A item 3: the open offer is state; yes / no are resolved in code ---------------------------


def _search_offer(ask: str = "I can look up the other investors if you'd like.") -> list:
    return [
        "Gridline led it [p:p2].",
        tool_call("offer", action="quick_search", ask=ask, query="Acme Voltaic round other investors"),
    ]


class _Search:
    name = "search"

    def __init__(self):
        self.queries: list[str] = []

    async def __call__(self, ctx, **kw):  # noqa: ANN001,ANN003
        from app.tools.untrusted import CoreToolResult

        self.queries.append(kw["query"])
        return CoreToolResult(tool="search", ok=False, error="offline")


async def test_an_offer_phrased_as_a_statement_holds_the_brief():
    h = await _interrupted(ScriptedModel([_search_offer()]))
    await h.s.handle(Utterance(text="who led the round?"))
    await h.settle()
    assert h.s.dialogue.hold_reason == "offer"
    assert h.s.dialogue.open_offer.args == {"query": "Acme Voltaic round other investors"}
    assert h.of("resume_brief") == [] and h.of("state")[-1].awaiting_reply is True
    said = [m.text for m in h.of("transcript") if m.role == "agent" and not m.turn_id.startswith("s")]
    assert said == ["Gridline led it.", "I can look up the other investors if you'd like."]


async def test_yes_runs_exactly_the_offered_search_before_any_model_call():
    search = _Search()
    model = ScriptedModel([_search_offer(), "Nothing more turned up on the other investors."])
    h = await _interrupted(model, tools={"search": search})
    await h.s.handle(Utterance(text="who led the round?"))
    await h.settle()
    await h.s.handle(Utterance(text="Sure."))
    await h.settle()
    assert search.queries == ["Acme Voltaic round other investors"]  # the offered query, not a new one
    assert len(model.requests) == 2  # the offer, then one call to speak from the search result
    msgs = model.requests[1].messages
    assert msgs[-2].role == "assistant" and msgs[-2].tool_calls[0].name == "quick_search"
    assert msgs[-1].role == "tool"
    assert "You offered:" in msgs[-3].content and "Listener: Sure." in msgs[-3].content
    said = [m.text for m in h.of("transcript") if m.role == "agent" and not m.turn_id.startswith("s")]
    assert said[-2:] == ["Let me check.", "Nothing more turned up on the other investors."]
    assert h.s.dialogue.open_offer is None and h.of("resume_brief")[-1].segment_id == "s2"


async def test_no_closes_the_offer_without_a_model_call_and_the_brief_goes_on():
    model = ScriptedModel([_search_offer()])
    h = await _interrupted(model)
    await h.s.handle(Utterance(text="who led the round?"))
    await h.settle()
    await h.s.handle(Utterance(text="No thanks."))
    await h.settle()
    assert len(model.requests) == 1
    said = [m.text for m in h.of("transcript") if m.role == "agent" and not m.turn_id.startswith("s")]
    assert said[-1] == "No problem."
    assert h.s.dialogue.hold_reason is None
    assert h.of("resume_brief")[-1].segment_id == "s2" and h.s.state == "PLAYING_BRIEF"


async def test_yes_to_an_offered_action_runs_it_and_confirms_from_the_result():
    model = ScriptedModel(
        [
            [
                "It raised forty million [p:p2].",
                tool_call(
                    "offer", action="save_for_later", ask="Want me to save this story?", story_id="st1"
                ),
            ]
        ]
    )
    h = await _interrupted(model)
    await h.s.handle(Utterance(text="how much did they raise?"))
    await h.settle()
    await h.s.handle(Utterance(text="yes please"))
    await h.settle()
    assert len(model.requests) == 1 and h.store.saved == ["st1"]
    said = [m.text for m in h.of("transcript") if m.role == "agent" and not m.turn_id.startswith("s")]
    assert said[-1] == "I've saved that story for later."
    assert h.of("resume_brief")[-1].segment_id == "s2"


async def test_an_invalid_offer_opens_nothing():
    model = ScriptedModel(
        [["Gridline led it [p:p2].", tool_call("offer", action="save_for_later", ask="Save?")]]
    )
    h = await _interrupted(model)
    await h.s.handle(Utterance(text="who led it?"))
    await h.settle()
    assert h.s.dialogue.open_offer is None
    said = [m.text for m in h.of("transcript") if m.role == "agent" and not m.turn_id.startswith("s")]
    assert "Save?" not in said


async def test_a_longer_reply_to_an_offer_goes_to_the_model_with_the_offer_and_closes_it():
    model = ScriptedModel([_search_offer(), "Sure, here's the background on Gridline."])
    h = await _interrupted(model)
    await h.s.handle(Utterance(text="who led the round?"))
    await h.settle()
    await h.s.handle(Utterance(text="actually tell me about Gridline instead"))
    await h.settle()
    last = model.requests[1].messages[-1].content
    assert "YOUR LAST TURN OFFERED SOMETHING" in last and "quick_search" in last
    assert h.s.dialogue.open_offer is None


async def test_the_question_said_in_text_before_the_offer_is_not_said_twice():
    ask = "Want me to look up the other investors?"
    model = ScriptedModel(
        [["Gridline led it [p:p2]. " + ask, tool_call("offer", action="quick_search", ask=ask, query="x")]]
    )
    h = await _interrupted(model)
    await h.s.handle(Utterance(text="who led it?"))
    await h.settle()
    said = [m.text for m in h.of("transcript") if m.role == "agent" and not m.turn_id.startswith("s")]
    assert said == ["Gridline led it.", ask]


# ---- answer audio: the first sentence alone, then a few sentences per TTS call (narrative voice) ----------

FIVE = [
    "Gridline led the round [p:p2].",
    "It closed this week.",
    "The money goes to the battery line.",
    "That line is already sold out.",
    "Want the numbers?",
]


async def _voice_turn(model, tts, text="tell me more", **cfg):  # noqa: ANN001,ANN003
    h = Harness(model, text_mode=False, tts=tts, **cfg)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(DebugSubscribe(enabled=True))
    await h.s.handle(Utterance(text=text, end_of_speech_ts=1.0))
    await h.settle()
    return h


async def test_first_sentence_is_voiced_alone_then_groups_of_three():
    tts = FakeTTS()
    h = await _voice_turn(ScriptedModel([" ".join(FIVE)]), tts)
    plain = [strip_citations(s)[0] for s in FIVE]
    assert tts.calls == [plain[0], " ".join(plain[1:4]), plain[4]]
    chunks = h.of("tts_chunk")
    assert [c.seq for c in chunks] == [1, 2, 3]
    assert [c.sentence_id.rsplit("-", 1)[1] for c in chunks] == ["1", "2", "5"]
    assert len({c.sentence_id for c in chunks}) == 3
    # the screen still gets one line per sentence
    assert [m.text for m in h.of("transcript") if m.role == "agent"] == plain
    timings = [t for t in h.store.turns if t["role"] == "agent"][0]["timings"]
    assert "first_sentence_ms" in timings and "first_audio_ms" in timings
    assert h.s.awaiting_reply == "Want the numbers?"  # VO-11 unchanged


async def test_a_group_also_ends_at_about_45_words():
    long = (
        "This sentence is deliberately long, about twenty five words, so that two of them together pass"
        " the forty five word limit for one group of audio."
    )
    assert len(long.split()) * 2 >= 45
    tts = FakeTTS()
    await _voice_turn(ScriptedModel(["Short opener. " + " ".join([long] * 3)]), tts)
    assert tts.calls == ["Short opener.", f"{long} {long}", long]


async def test_filler_is_voiced_alone_and_audio_is_flushed_before_the_tool():
    tts = FakeTTS()
    model = ScriptedModel(
        [
            [
                "Gridline led it [p:p2]. It closed this week. The money goes to batteries. "
                "I'll search for the other investors.",
                tool_call("quick_search", query="other investors"),
            ],
            "Two more firms joined. Both are based in Boston. Neither has invested before.",
        ]
    )
    await _voice_turn(model, tts, text="who else invested?")
    assert tts.calls == [
        "Gridline led it.",
        "It closed this week. The money goes to batteries.",  # flushed at the end of the round
        "Let me check.",  # alone, at once
        "Two more firms joined.",  # after a tool call the next sentence is voiced alone again
        "Both are based in Boston. Neither has invested before.",
    ]


async def test_a_refused_group_falls_back_to_one_sentence_per_call():
    from app.speech.base import SpeechMismatch

    class PickyTTS(FakeTTS):
        def __init__(self):
            super().__init__()
            self.contexts: list[str | None] = []

        async def synthesize(self, text, *, voice=None, context=None):  # noqa: ANN001
            self.contexts.append(context)
            if text.count(".") > 1 or text == "That line is already sold out.":
                self.calls.append("REFUSED " + text)
                raise SpeechMismatch("not read")
            return await super().synthesize(text, voice=voice)

    tts = PickyTTS()
    h = await _voice_turn(ScriptedModel([" ".join(FIVE[:4]) + " That is all."]), tts)
    assert tts.calls == [
        "Gridline led the round.",
        "REFUSED It closed this week. The money goes to the battery line. That line is already sold out.",
        "It closed this week.",
        "The money goes to the battery line.",
        "REFUSED That line is already sold out.",
        "That is all.",
    ]
    assert tts.contexts == [
        None,
        "Gridline led the round.",
        "Gridline led the round.",
        "It closed this week.",
        "The money goes to the battery line.",
        "The money goes to the battery line.",
    ]
    assert [c.sentence_id.rsplit("-", 1)[1] for c in h.of("tts_chunk")] == ["1", "2", "3", "5"]
    errors = h.of("error")
    assert len(errors) == 1 and errors[0].code == "tts_failed"  # only the sentence still refused
    assert len([m for m in h.of("transcript") if m.role == "agent"]) == 5  # all shown


async def test_text_mode_synthesizes_nothing():
    tts = FakeTTS()
    h = Harness(ScriptedModel([" ".join(FIVE)]), text_mode=True, tts=tts)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Utterance(text="more"))
    await h.settle()
    assert tts.calls == [] and not h.of("tts_chunk")
    assert len([m for m in h.of("transcript") if m.role == "agent"]) == 5


async def test_an_interrupt_drops_the_unvoiced_group():
    tts = FakeTTS()
    model = ScriptedModel([" ".join(FIVE[:4]) + " " + "More words here. " * 30], chunk=4, delay_s=0.002)
    h = Harness(model, text_mode=False, tts=tts)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Utterance(text="more"))
    for _ in range(200):
        if len([m for m in h.of("transcript") if m.role == "agent"]) >= 3:
            break
        await asyncio.sleep(0.002)
    await h.s.handle(Interrupt(segment_id=None, offset_ms=0))
    said = [m.text for m in h.of("transcript") if m.role == "agent"]
    voiced = " ".join(tts.calls)
    assert said[0] == tts.calls[0]
    assert len(voiced.split(". ")) < len(said)  # the pending group was never synthesized
    assert h.s.state == "LISTENING"


def test_prompt_asks_for_narrative_answers():
    """Kate, 2026-12-02: answers should sound like the narrative brief (voice.turn v11)."""
    from app.agents.voice.context import voice_prompt

    text, version = voice_prompt()
    assert int(version) >= 11
    for rule in (
        "Name people and companies once, then refer to them naturally",
        "Connect your sentences",
        "Attribute sparingly",
        "One or two numbers",
        "Never a stock closing line",
        "the markers never mean one fact per sentence",
    ):
        assert rule in text, rule
    assert "Keep one idea per sentence" not in text


# ---- review fixes: the dialogue state across stop, cancellation and failures ---------------------------


def _save_offer() -> list:
    return [
        "It raised forty million [p:p2].",
        tool_call("offer", action="save_for_later", ask="Want me to save this story?", story_id="st1"),
    ]


def _said(h: Harness) -> list[str]:
    return [m.text for m in h.of("transcript") if m.role == "agent" and not m.turn_id.startswith("s")]


async def test_a_stopped_session_never_ends_as_idle():
    # Pausing the brief (stop control, headphones, the feedback sheet) used to leave the server playing,
    # with no idle timer. `control: stop` moves it to OPEN_FLOOR: that must not end the session after
    # idle_end_s (cut_short, not_reached signals) while the listener is away.
    h = Harness(ScriptedModel([]), idle_end_s=0.05)
    await h.s.handle(ClientHello(session_id="sess1", client=h.mode))
    await h.s.handle(Control(action="play"))
    await h.s.handle(Control(action="stop"))
    await asyncio.sleep(0.15)
    assert not h.s.ended and h.s.dialogue.hold_reason == "stopped"
    await h.s.handle(Control(action="resume"))
    assert h.s.state == "PLAYING_BRIEF" and h.of("resume_brief")[-1].segment_id == "s0"


async def test_a_stop_after_an_answer_cancels_the_idle_timer_already_armed():
    h = await _interrupted(ScriptedModel([_save_offer()]), idle_end_s=0.08)
    await h.s.handle(Utterance(text="how much did they raise?"))
    await h.settle()
    assert h.s.state == "OPEN_FLOOR"  # the idle timer is armed here
    await h.s.handle(Control(action="stop"))  # the state is unchanged: the timer must still go
    await asyncio.sleep(0.2)
    assert not h.s.ended


async def test_stop_or_opening_the_menu_keeps_an_open_offer():
    # The client's hold() (menu, feedback sheet, pause) sends control: stop while the offer waits.
    h = await _interrupted(ScriptedModel([_save_offer()]))
    await h.s.handle(Utterance(text="how much did they raise?"))
    await h.settle()
    await h.s.handle(Control(action="stop"))
    assert h.s.dialogue.open_offer is not None and h.s.dialogue.hold_reason == "stopped"
    await h.s.handle(Utterance(text="yes please"))
    await h.settle()
    assert h.store.saved == ["st1"] and _said(h)[-1] == "I've saved that story for later."


async def test_go_on_with_an_offer_open_closes_it_and_resumes():
    h = await _interrupted(ScriptedModel([_save_offer()]))
    await h.s.handle(Utterance(text="how much did they raise?"))
    await h.settle()
    await h.s.handle(Utterance(text="okay, go on"))
    await h.settle()
    assert h.s.dialogue.open_offer is None and h.store.saved == []
    assert h.of("resume_brief")[-1].immediate is True and h.s.state == "PLAYING_BRIEF"
    await h.s.handle(Interrupt(segment_id="s3", offset_ms=0))
    await h.s.handle(Utterance(text="yes"))  # the offer is gone: a later "yes" runs nothing
    await h.settle()
    assert h.store.saved == []


async def test_a_yes_cancelled_before_its_action_runs_leaves_the_offer_open():
    h = await _interrupted(ScriptedModel([_save_offer()]))
    await h.s.handle(Utterance(text="how much did they raise?"))
    await h.settle()
    await h.s.handle(Utterance(text="yes"))
    await h.s.handle(Interrupt(segment_id=None, offset_ms=0))  # a barge-in before the turn ran
    await h.settle()
    assert h.store.saved == [] and h.s.dialogue.open_offer is not None
    await h.s.handle(Utterance(text="yes"))
    await h.settle()
    assert h.store.saved == ["st1"]  # once
    assert h.s.dialogue.open_offer is None


async def test_a_yes_whose_offered_action_fails_is_answered_by_the_model_not_silence():
    offer = tool_call(
        "offer",
        action="update_interests",
        ask="Want me to add that to your interests?",
        changes=[{"op": "boost", "label": "batteries"}],
    )
    model = ScriptedModel([["Acme makes batteries [p:p1].", offer], "Sorry, I couldn't change that."])
    h = await _interrupted(model)
    await h.s.handle(Utterance(text="what does Acme make?"))
    await h.settle()
    await h.s.handle(Utterance(text="sure"))
    await h.settle()
    assert len(model.requests) == 2
    last = model.requests[1].messages[-1]
    assert last.role == "tool" and "tool_error" in last.content
    assert _said(h)[-1] == "Sorry, I couldn't change that."


async def test_an_action_in_the_same_round_as_an_offer_is_still_confirmed():
    ask = "Want me to look up who else invested?"
    model = ScriptedModel(
        [
            [
                tool_call("save_for_later", story_id="st1"),
                tool_call("offer", action="quick_search", ask=ask, query="q"),
            ]
        ]
    )
    h = await _interrupted(model)
    await h.s.handle(Utterance(text="save this one"))
    await h.settle()
    assert h.store.saved == ["st1"]
    assert _said(h) == ["I've saved that story for later.", ask]
    assert h.s.dialogue.open_offer is not None
