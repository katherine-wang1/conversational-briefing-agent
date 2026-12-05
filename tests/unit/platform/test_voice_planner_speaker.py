"""Option B v2 (voice.architecture: planner_speaker, planner_evidence: plan): the planner returns a typed
decision, code runs it, a speaker with no tools says the answer. Fake models, no network."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime

import pytest

from app.agents.voice.dialogue import parse_plan
from app.agents.voice.fake_model import RoleScriptedModel
from app.agents.voice.planner import NOTHING_FOUND_ASK, speaker_violation
from app.agents.voice.session import VoiceConfig, VoiceSession
from app.agents.voice.store import MemorySessionStore
from app.contracts.common import TokenBudget, TraceCtx
from app.contracts.session import ClientHello, Control, Interrupt, Utterance
from app.contracts.sources import SearchHit
from app.contracts.tools import SearchResult, ToolContext
from app.tools.untrusted import CoreToolResult
from tests.unit.cos.fixtures import interest
from tests.unit.platform.voice_fixtures import BRIEF, PACKS


def plan(**kw) -> str:  # noqa: ANN003
    d = {"intent": "question", "control": None, "actions": [], "offer": None, "answer": None}
    d.update(kw)
    return json.dumps(d)


ANSWER = {"story_id": "st1", "say": "who led the round", "cite": ["p2"], "length": "short"}


class FakeSearch:
    name = "search"

    def __init__(self, hits: int = 1):
        self.queries: list[str] = []
        self.n = hits

    async def __call__(self, ctx, **kw):  # noqa: ANN001, ANN003
        self.queries.append(kw["query"])
        hits = [
            SearchHit(
                doc_id=f"d{i}", url=f"https://ex.com/{i}", title="Acme round", snippet="Gridline and Kite"
            )
            for i in range(self.n)
        ]
        return CoreToolResult(tool="search", ok=True, data=SearchResult(hits=hits))


class Harness:
    def __init__(self, scripts: dict, *, tools=None, interests=None, **cfg):  # noqa: ANN001, ANN003
        self.out: list = []
        self.store = MemorySessionStore("sess1")
        if interests:
            self.store.interests = list(interests)
        conf = {
            "auto_resume_delay_s": 0.0,
            "idle_end_s": 0,
            "architecture": "planner_speaker",
            "planner_evidence": "plan",  # B v2 (the planner cites the evidence); v3: test_voice_retrieved.py
            **cfg,
        }
        self.model = RoleScriptedModel(scripts)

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
            model=self.model,
            tools=tools if tools is not None else {},
            store=self.store,
            send=send,
            tool_ctx=ctx,
            config=VoiceConfig(**conf),
            interests=interests,
        )

    async def start(self, at: str = "s2") -> None:
        await self.s.handle(ClientHello(session_id="sess1", client={"mode": "text"}))
        await self.s.handle(Control(action="play"))
        await self.s.handle(Interrupt(segment_id=at, offset_ms=500))
        self.out.clear()

    async def say(self, text: str) -> None:
        await self.s.handle(Utterance(text=text, stt="sim", end_of_speech_ts=1.0))
        for _ in range(50):
            tasks = [t for t in (self.s._turn_task, self.s._resume_task) if t and not t.done()]
            if not tasks:
                return
            await asyncio.wait(tasks, timeout=1)

    def said(self) -> list[str]:
        return [
            m.text for m in self.out if m.type == "transcript" and m.role == "agent" and m.turn_id[0] != "s"
        ]

    def resumes(self) -> list[str]:
        return [m.segment_id for m in self.out if m.type == "resume_brief"]

    def reqs(self, role: str) -> list:
        return [r for r in self.model.requests if r.role == role]


async def test_answer_with_evidence_waits_for_the_plan_and_shows_the_speaker_its_evidence():
    h = Harness(
        {
            "voice.plan": [plan(answer=ANSWER)],
            "voice.speak": [
                "Gridline led it, which means sending your data to them.",  # speculative: not said
                "Gridline Ventures led it [p:p2]. It closed this week [p:p2].",
            ],
        }
    )
    await h.start()
    await h.say("who led that round?")
    assert h.said() == ["Gridline Ventures led it.", "It closed this week."]
    assert h.resumes() == ["s2"]
    # the speculative speaker didn't know the evidence: cancelled; the speaker ran after the answer plan
    assert sorted(h.model.roles()) == ["voice.plan", "voice.speak", "voice.speak"]
    plan_req, speak_req = h.reqs("voice.plan")[0], h.reqs("voice.speak")[1]
    tail = speak_req.messages[-1].content
    assert "EVIDENCE (state only what these items say" in tail
    assert "- fact: Acme raised $40M led by Gridline Ventures. [p:e1]" in tail
    assert "EVIDENCE: none" in h.reqs("voice.speak")[0].messages[-1].content
    assert not plan_req.tools and not speak_req.tools  # neither model can call a tool
    assert "JSON decision only" in plan_req.messages[-1].content
    assert "Listener: who led that round?" in speak_req.messages[-1].content
    assert plan_req.messages[1].cache_breakpoint and "story_id=st1" in plan_req.messages[1].content
    assert h.s.history[-1] == ("agent", "Gridline Ventures led it [p:p2]. It closed this week [p:p2].")
    assert "voice.turn" not in h.model.roles()


async def test_search_plan_runs_in_code_then_speaker_answers_from_results():
    search = FakeSearch()
    h = Harness(
        {
            "voice.plan": [
                plan(
                    actions=[{"tool": "quick_search", "args": {"query": "Acme round investors"}}],
                    answer={"story_id": "st1", "say": "the other investors", "cite": [], "length": "short"},
                )
            ],
            # the speculative speaker's words are discarded: the plan acts
            "voice.speak": [
                "I could look that up for you if you'd like.",
                "Kite also invested, Acme Daily says.",
            ],
        },
        tools={"search": search},
    )
    await h.start()
    await h.say("who else invested?")
    assert search.queries == ["Acme round investors"]
    assert h.said() == ["Let me check.", "Kite also invested, Acme Daily says."]
    tail = h.reqs("voice.speak")[1].messages[-1].content
    assert "EVIDENCE (" in tail and "from quick_search('Acme round investors'), run this turn" in tail
    assert "Gridline and Kite" in tail and 'id="e2"' in tail  # the web item's id (aliased) is its citation
    assert "d0" in h.s.evidence  # later turns' plans can cite it
    assert h.resumes() == ["s2"]


async def test_action_plan_is_confirmed_by_code_and_nothing_is_said_before_it():
    interests = [interest("i1", "batteries", "other", 0.4)]
    upd = {"changes": [{"op": "more", "label": "batteries", "interest_id": "i1"}]}
    h = Harness(
        {
            "voice.plan": [plan(intent="action", actions=[{"tool": "update_interests", "args": upd}])],
            "voice.speak": ["Noted, I'll weight batteries higher."],  # speculative: never said
        },
        interests=interests,
        planner_speculate=True,
    )
    await h.start()
    await h.say("more on batteries please")
    assert h.said() == ["Done: you'll hear more about batteries."]
    assert len(h.reqs("voice.speak")) == 1  # the speculative call only, cancelled: answer is null


async def test_statement_offer_becomes_state_and_yes_runs_it_without_the_planner():
    search = FakeSearch()
    offer = {"action": "quick_search", "ask": "Want me to look that up?", "query": "Acme round reactions"}
    h = Harness(
        {
            "voice.plan": [plan(intent="offer", offer=offer, answer=ANSWER)],
            "voice.speak": [
                "Speculative words, not said.",
                "Gridline led the round [p:p2]. I could look up the reactions if you want.",
                "Analysts liked it, Acme Daily says.",
            ],
        },
        tools={"search": search},
    )
    await h.start()
    await h.say("what are people saying? just tell me you could look it up")
    # the speaker's own offer sentence is not said; the session asks the offer's question, from the offer
    assert h.said() == ["Gridline led the round.", "Want me to look that up?"]
    assert h.s.dialogue.open_offer is not None and h.s.dialogue.open_offer.args == {
        "query": "Acme round reactions"
    }
    assert h.resumes() == [] and h.s.state == "OPEN_FLOOR"  # held on the offer
    assert "AFTER YOU, THE SESSION SAYS" in h.reqs("voice.speak")[1].messages[-1].content
    n_plan = len(h.reqs("voice.plan"))
    h.out.clear()
    await h.say("Yes please.")
    assert search.queries == ["Acme round reactions"]
    assert len(h.reqs("voice.plan")) == n_plan  # resolved in code: no planner call
    assert h.said() == ["Let me check.", "Analysts liked it, Acme Daily says."]
    assert "so it was run" in h.reqs("voice.speak")[-1].messages[-1].content
    assert h.resumes() == ["s2"]


async def test_offer_without_speculation_tells_the_speaker_what_the_session_asks():
    offer = {"action": "quick_search", "ask": "Want me to look that up?", "query": "Acme round reactions"}
    h = Harness(
        {"voice.plan": [plan(offer=offer, answer=ANSWER)], "voice.speak": ["Gridline led the round [p:p2]."]},
        planner_speculate=False,
    )
    await h.start()
    await h.say("what are people saying? ask me before you search")
    assert h.said() == ["Gridline led the round.", "Want me to look that up?"]
    tail = h.reqs("voice.speak")[0].messages[-1].content
    assert 'AFTER YOU, THE SESSION SAYS: "Want me to look that up?"' in tail


async def test_a_choice_cancels_the_speculative_speaker():
    choose = {"action": "choose", "ask": "The battery story or the eval one?"}
    h = Harness({"voice.plan": [plan(offer=choose)], "voice.speak": ["The battery story says [p:p1]."]})
    await h.start()
    await h.say("tell me about that one")
    assert h.said() == ["The battery story or the eval one?"]
    assert h.s.dialogue.open_offer.action == "choose"


async def test_speaker_question_and_tool_text_are_not_said():
    h = Harness(
        {
            "voice.plan": [plan(answer=ANSWER)],
            "voice.speak": [
                "Speculative words, not said.",
                "Why does it matter? Gridline led it [p:p2]. I will run quick_search now. "
                "Want me to search for more?",
            ],
        }
    )
    await h.start()
    await h.say("why does that matter?")
    # a question inside the answer is said; the closing question and the tool text are not
    assert h.said() == ["Why does it matter?", "Gridline led it."]
    assert h.s.dialogue.hold_reason is None and h.resumes() == ["s2"]  # no hold inferred from words


async def test_control_in_plan_navigates_and_says_nothing():
    h = Harness(
        {"voice.plan": [plan(intent="control", control={"action": "repeat"})], "voice.speak": ["Sure."]}
    )
    await h.start()
    await h.say("oh could we hear the battery one once more from its beginning")
    assert h.said() == []
    assert h.resumes() == ["s1"]


async def test_unreadable_plan_degrades_to_an_answer():
    h = Harness({"voice.plan": ["I think the listener wants"], "voice.speak": ["Gridline led it [p:p2]."]})
    await h.start()
    await h.say("who led it?")
    assert h.said() == ["Gridline led it."]


async def test_empty_search_opens_a_bookmark_offer():
    h = Harness(
        {
            "voice.plan": [
                plan(actions=[{"tool": "quick_search", "args": {"query": "acme q3 revenue"}}], answer=ANSWER)
            ],
            "voice.speak": ["x.", "Acme hasn't reported that yet."],
        },
        tools={"search": FakeSearch(hits=0)},
    )
    await h.start()
    await h.say("what was acme's revenue?")
    assert h.said() == ["Let me check.", "Acme hasn't reported that yet.", NOTHING_FOUND_ASK]
    assert h.s.dialogue.open_offer.action == "bookmark_question"
    assert "found nothing useful" in h.reqs("voice.speak")[1].messages[-1].content


async def test_no_speculation_runs_the_speaker_after_the_plan_with_it():
    h = Harness(
        {"voice.plan": [plan(answer=ANSWER)], "voice.speak": ["Gridline led it [p:p2]."]},
        planner_speculate=False,
    )
    await h.start()
    await h.say("who led it?")
    assert h.model.roles() == ["voice.plan", "voice.speak"]
    tail = h.reqs("voice.speak")[0].messages[-1].content
    assert "Gist to put in your own words, as far as the EVIDENCE supports it: who led the round" in tail
    assert "Acme raised $40M led by Gridline Ventures. [p:e1]" in tail


async def test_stop_while_planning_cancels_everything():
    h = Harness({})
    h.model = RoleScriptedModel(
        {"voice.plan": [plan(actions=[{"tool": "save_for_later", "args": {"story_id": "st1"}}])]},
        chunk=2,
        delay_s=0.01,
    )
    h.s.model = h.model
    await h.start()
    await h.s.handle(Utterance(text="save that one", stt="sim"))
    await asyncio.sleep(0.03)
    await h.s.handle(Control(action="stop"))
    await asyncio.sleep(0.05)
    assert h.store.saved == []
    assert not [s for s in h.store.signals if s["type"] == "save_for_later"]
    assert not [r for r, _ in h.s.history if r == "agent"]


def test_config_selects_the_architecture(monkeypatch: pytest.MonkeyPatch):
    assert VoiceConfig().architecture == "single"
    assert VoiceConfig.from_agent_config({"voice": {}}).architecture == "single"
    cfg = {"voice": {"architecture": "planner_speaker"}}
    assert VoiceConfig.from_agent_config(cfg).architecture == "planner_speaker"
    monkeypatch.setenv("VOICE_ARCHITECTURE", "single")
    assert VoiceConfig.from_agent_config(cfg).architecture == "single"
    monkeypatch.setenv("VOICE_ARCHITECTURE", "nope")
    with pytest.raises(ValueError):
        VoiceConfig.from_agent_config(cfg)


def test_default_config_is_single():
    from app.config import loader

    assert loader.agent()["voice"]["architecture"] == "single"
    assert loader.models().for_role("voice.plan").model


def test_parse_plan_is_lenient_about_format_and_strict_about_types():
    d, err = parse_plan(
        '```json\n{"intent":"q","actions":[{"tool":"quick_search","args":{"query":"x"}},{"tool":"fly"}],'
        '"answer":{"say":"x","junk":1},"extra":2}\n```'
    )
    assert err is None and [a.tool for a in d.actions] == ["quick_search"] and d.answer.say == "x"
    assert not d.answer_only
    d2, _ = parse_plan('{"control": {"action": "fly"}, "answer": {"say": "y"}}')
    assert d2.control is None and d2.answer_only
    assert parse_plan("no json here")[0] is None
    assert parse_plan('{"answer": {"length": "huge"}}')[0] is None


@pytest.mark.parametrize(
    ("sentence", "why"),
    [
        ("I could look that up if you'd like.", "offer in words"),
        ("If you want, I can bookmark it for tomorrow.", "offer in words"),
        ("[offer tool call with quick_search]", "tool text"),
        ("Gridline led it [p:p2].", None),
        ("I can't say yet whether it will close.", None),
        ("I can't find anything newer on that.", None),
        ("On the Cognition round: I can look up what people are saying.", "offer in words"),
        ("What I can find is one report.", None),
        ("Regulators could look again at the deal.", None),
    ],
)
def test_speaker_violation(sentence: str, why: str | None):
    assert speaker_violation(sentence) == why


def test_plan_head_is_known_before_the_answer_plan_streams():
    from app.agents.voice.dialogue import plan_head

    full = plan(actions=[{"tool": "quick_search", "args": {"query": "x"}}], answer=ANSWER)
    cut = full.index('"answer"')
    assert plan_head(full[: cut - 3]) is None  # the answer key has not begun
    h = plan_head(full[: cut + 12])
    assert h is not None and h.acts and [a.tool for a in h.actions] == ["quick_search"] and h.answer is None
    quiet = plan_head(plan(answer=ANSWER)[:-20])
    assert quiet is not None and not quiet.acts
    # the answer streamed before the offer: no head (an offer could still come)
    assert plan_head('{"intent": "q", "answer": {"say": "x"}, "control": null') is None


async def test_answer_needing_no_evidence_keeps_the_speculative_speaker():
    general = {"story_id": None, "say": "what a public benefit corporation is", "cite": [], "length": "short"}
    h = Harness(
        {
            "voice.plan": [plan(answer=general)],
            "voice.speak": ["A public benefit corporation is a company that also commits to a public goal."],
        }
    )
    await h.start()
    await h.say("what's a public benefit corporation?")
    assert h.said() == ["A public benefit corporation is a company that also commits to a public goal."]
    assert h.model.roles().count("voice.speak") == 1  # the early start was kept: nothing to wait for


async def test_plan_without_cites_uses_the_story_facts_as_evidence():
    about = {"story_id": "st1", "say": "who led the round", "cite": [], "length": "short"}
    h = Harness(
        {"voice.plan": [plan(answer=about)], "voice.speak": ["Gridline led it [p:p2]."]},
        planner_speculate=False,
    )
    await h.start()
    await h.say("who led it?")
    tail = h.reqs("voice.speak")[0].messages[-1].content
    assert "- fact: Acme raised $40M led by Gridline Ventures. [p:e1]" in tail


async def test_speaker_starts_when_the_plan_object_closes_not_when_the_stream_ends():
    """The speaker needs the answer plan, not the planner's stream end (its usage report comes later):
    here the planner's stream stays open until the speaker has been called."""
    from app.contracts.llm import ChatResponse, StreamEvent

    speaker_called = asyncio.Event()
    inner = RoleScriptedModel({"voice.speak": ["Gridline led it [p:p2]."]})

    class HeldPlanner:
        requests = inner.requests

        def roles(self):  # noqa: ANN202
            return inner.roles()

        async def stream(self, req):  # noqa: ANN001, ANN202
            if req.role != "voice.plan":
                speaker_called.set()
                async for ev in inner.stream(req):
                    yield ev
                return
            inner.requests.append(req)
            yield StreamEvent(type="text_delta", text=plan(answer=ANSWER))
            await asyncio.wait_for(speaker_called.wait(), 2)  # times out if the speaker waits for the end
            yield StreamEvent(type="done", response=ChatResponse(model="m", provider="fake", content=""))

    h = Harness({}, planner_speculate=False)
    h.model = HeldPlanner()
    h.s.model = h.model
    await h.start()
    await h.say("who led it?")
    assert h.said() == ["Gridline led it."]
    assert h.model.roles() == ["voice.plan", "voice.speak"]


def test_plan_complete_parses_once_the_object_closes():
    from app.agents.voice.dialogue import plan_complete

    full = plan(answer=ANSWER)
    assert plan_complete(full[:-1]) is None
    d = plan_complete("```json\n" + full + "\n``")
    assert d is not None and d.answer.cite == ["p2"] and d.needs_evidence


def test_needs_evidence():
    assert not parse_plan(plan(answer={"say": "x", "cite": []}))[0].needs_evidence
    assert parse_plan(plan(answer={"say": "x", "cite": ["p1"]}))[0].needs_evidence
    assert parse_plan(plan(answer={"say": "x", "story_id": "st1"}))[0].needs_evidence
    srch = plan(actions=[{"tool": "quick_search", "args": {"query": "q"}}], answer={"say": "x"})
    assert parse_plan(srch)[0].needs_evidence


def test_evidence_index_resolves_corpus_ids_and_registers_lookups():
    from app.agents.voice.context import render_note
    from app.agents.voice.planner import EvidenceIndex, evidence_ids

    ev = EvidenceIndex(PACKS)
    lines, unknown = ev.render(["p:p2", "p2", "p1", "nope"])
    assert lines[0] == "- fact: Acme raised $40M led by Gridline Ventures. [p:p2]"
    assert len(lines) == 2 and "untrusted_source" in lines[1] and 'id="p1"' in lines[1]  # no fact: passage
    assert unknown == ["nope"]
    hits = CoreToolResult(
        tool="search",
        ok=True,
        data=SearchResult(hits=[SearchHit(doc_id="d9", url="https://ex.com/9", title="T", snippet="S")]),
    ).as_untrusted_text()
    ev.add_result(hits)
    assert "d9" in ev and "S" in ev.render(["d9"])[0][0]
    from app.contracts.notes import NoteFact, StoryNote

    note = StoryNote(
        story_id="st9",
        digest_id="dg1",
        beat="ai",
        headline="H",
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
        facts=[NoteFact(text="It shipped in May.", source_urls=[])],
    )
    ev.add_result(render_note(note))
    assert ev.render(["note:st9:0"])[0] == ["- fact: It shipped in May. [p:note:st9:0]"]
    assert evidence_ids([hits, "- fact: x [p:p2]"]) == {"d9", "p2"}


async def test_speaker_that_says_nothing_is_asked_again_and_never_leaves_silence():
    """T4-01 run 2 (2026-12-04): the speaker's only sentence was dropped and the listener heard nothing."""
    h = Harness(
        {
            "voice.plan": [plan(answer=ANSWER)],
            "voice.speak": ["Do you want to know who led it?", "Gridline Ventures led it [p:p2]."],
        },
        planner_speculate=False,
    )
    await h.start()
    await h.say("who led it?")
    assert h.said() == ["Gridline Ventures led it."]
    retry_tail = h.reqs("voice.speak")[1].messages[-1].content
    assert "YOUR LAST ATTEMPT COULD NOT BE SAID" in retry_tail and "a closing question" in retry_tail


async def test_speaker_that_says_nothing_twice_falls_back_to_an_evidence_fact():
    h = Harness(
        {
            "voice.plan": [plan(answer=ANSWER)],
            "voice.speak": ["I could look that up for you.", "Want me to check?"],
        },
        planner_speculate=False,
    )
    await h.start()
    await h.say("who led it?")
    assert h.said() == ["Acme raised $40M led by Gridline Ventures."]  # the cited fact, as written
    assert h.s.history[-1] == ("agent", "Acme raised $40M led by Gridline Ventures [p:p2].")


async def test_no_evidence_and_nothing_said_falls_back_to_a_plain_line():
    from app.agents.voice.planner import NOTHING_SAID

    chat = {"story_id": None, "say": "x", "cite": [], "length": "short"}
    h = Harness(
        {"voice.plan": [plan(answer=chat)], "voice.speak": ["", ""]},
        planner_speculate=False,
    )
    await h.start()
    await h.say("hmm, interesting")
    assert h.said() == [NOTHING_SAID]


async def test_speaker_cites_short_aliases_that_map_back_to_the_evidence_ids():
    h = Harness(
        {"voice.plan": [plan(answer=ANSWER)], "voice.speak": ["Gridline Ventures led it [p:e1]."]},
        planner_speculate=False,
    )
    await h.start()
    await h.say("who led it?")
    assert h.said() == ["Gridline Ventures led it."]
    assert h.s.history[-1] == ("agent", "Gridline Ventures led it [p:p2].")
    cites = [
        m.citations for m in h.out if m.type == "transcript" and m.role == "agent" and m.turn_id[0] != "s"
    ]
    assert cites == [["p2"]]


async def test_planner_names_evidence_by_short_fact_labels():
    by_label = {"story_id": "st1", "say": "who led the round", "cite": ["f1"], "length": "short"}
    h = Harness(
        {"voice.plan": [plan(answer=by_label)], "voice.speak": ["Gridline led it [p:e1]."]},
        planner_speculate=False,
    )
    await h.start()
    await h.say("who led it?")
    corpus = h.reqs("voice.plan")[0].messages[1].content
    assert "- fact f1: Acme raised $40M led by Gridline Ventures. [p:p2]" in corpus
    assert "- fact f1: Acme raised $40M" not in h.s._prefix[1].content  # option A's context is unchanged
    tail = h.reqs("voice.speak")[0].messages[-1].content
    assert "- fact: Acme raised $40M led by Gridline Ventures. [p:e1]" in tail
    assert h.s.history[-1] == ("agent", "Gridline led it [p:p2].")


async def test_evidence_first_plan_order_runs_its_actions_and_speaks_from_cites_and_results():
    """Planner prompt v4 writes the answer (with its evidence) before the actions: the decision is
    acted on when the object closes, and the speaker gets both the cited facts and the results."""
    v4 = json.dumps(
        {
            "intent": "question",
            "control": None,
            "answer": {"story_id": "st1", "cite": ["f1"], "say": "the other investors", "length": "short"},
            "offer": None,
            "actions": [{"tool": "quick_search", "args": {"query": "Acme round other investors"}}],
        }
    )
    search = FakeSearch()
    h = Harness(
        {"voice.plan": [v4], "voice.speak": ["Kite also invested [p:e2]."]},
        tools={"search": search},
        planner_speculate=False,
    )
    await h.start()
    await h.say("who else was in that round?")
    assert search.queries == ["Acme round other investors"]
    assert h.said() == ["Let me check.", "Kite also invested."]
    tail = h.reqs("voice.speak")[0].messages[-1].content
    assert "- fact: Acme raised $40M led by Gridline Ventures. [p:e1]" in tail and 'id="e2"' in tail
    assert h.s.history[-1] == ("agent", "Let me check. Kite also invested [p:d0].")
