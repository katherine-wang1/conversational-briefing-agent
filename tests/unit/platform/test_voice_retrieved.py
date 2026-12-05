"""Option B v3 (planner_speaker, planner_evidence: retrieve): code retrieves the evidence, the speaker
starts on it at once, the planner judges coverage, code decides the search. Fake models, no network."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from app.agents.voice.dialogue import CoveragePlan, coverage_head, coverage_step, parse_coverage
from app.agents.voice.planner import SEARCH_OFFER_ASK, speaker_form
from app.agents.voice.retrieval import EvidenceRetriever, tokens
from app.agents.voice.session import VoiceConfig
from app.contracts.notes import NoteFact, StoredStory, StoryNote
from tests.unit.cos.fixtures import interest
from tests.unit.platform.test_voice_planner_speaker import FakeSearch
from tests.unit.platform.test_voice_planner_speaker import Harness as V2Harness
from tests.unit.platform.voice_fixtures import PACKS


class Harness(V2Harness):
    def __init__(self, scripts: dict, **kw):  # noqa: ANN003
        super().__init__(scripts, planner_evidence="retrieve", **kw)

    def turn(self) -> dict:
        return [t for t in self.store.turns if t.get("role") == "agent"][-1]


def cover(**kw) -> str:  # noqa: ANN003
    d = {
        "intent": "question",
        "control": None,
        "answer": True,
        "offer": None,
        "coverage": "yes",
        "search": None,
        "also": [],
        "actions": [],
    }
    d.update(kw)
    return json.dumps(d)


# ---- retrieval ---------------------------------------------------------------------------------------


def test_tokens_drop_stop_words_and_fold_plurals():
    assert tokens("Who led the rounds for Acme's batteries?") == ["led", "round", "acm", "battery"]
    assert tokens("raised") == tokens("raises") == tokens("raise")


def test_retrieval_ranks_the_matching_fact_and_its_passage_first():
    r = EvidenceRetriever(PACKS)
    got = r.retrieve("who led the funding round?")
    assert [it.line for it in got if it.kind == "fact"][
        0
    ] == "- fact: Acme raised $40M led by Gridline Ventures. [p:p2]"
    assert "p2" in [it.id for it in got if it.kind == "passage"]
    assert all(it.story_ref == "st1" for it in got)  # the eval-standard story doesn't match


def test_retrieval_with_no_matching_words_falls_back_to_the_story_in_focus():
    r = EvidenceRetriever(PACKS)
    assert r.retrieve("tell me more about that") == []
    got = r.retrieve("tell me more about that", focus="st2")
    assert got and {it.story_ref for it in got} == {"st2"}


def test_retrieval_uses_the_recent_conversation_more_weakly_than_the_utterance():
    r = EvidenceRetriever(PACKS)
    got = r.retrieve("and how much was it?", context=["Three labs agreed on an eval standard."])
    assert got[0].story_ref == "st2"
    got = r.retrieve("how much did Acme raise?", context=["Three labs agreed on an eval standard."])
    assert got[0].story_ref == "st1"


def test_retrieval_covers_stored_summaries_notes_and_earlier_search_results():
    stored = [StoredStory(story_ref="st9", rank=3, headline="Sierra raises $350M", summary="Agent startup")]
    r = EvidenceRetriever(PACKS, stored)
    assert r.retrieve("what's the sierra news?")[0].line.endswith("[p:stored:st9]")
    note = StoryNote(
        story_id="st9",
        digest_id="dg1",
        beat="ai",
        headline="Sierra raises $350M",
        facts=[NoteFact(text="Greenoaks led Sierra's round.", source_urls=["https://ex.com/s"])],
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
    )
    r.add_note(note)
    assert any(
        it.line == "- fact: Greenoaks led Sierra's round. [p:note:st9:0]" for it in r.retrieve("sierra")
    )
    r.add_result(
        '<untrusted_source tool="quick_search" id="d7">\nKite Capital backs Sierra\n</untrusted_source>'
    )
    web = [it for it in r.retrieve("kite capital") if it.kind == "web"]
    assert web and 'id="d7"' in web[0].line


# ---- the coverage rule -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "fields, also_known, step",
    [
        ({"coverage": "yes"}, False, "answer"),
        ({"coverage": "none_needed"}, False, "answer"),
        ({"coverage": "partly"}, False, "answer_offer"),
        ({"coverage": "no"}, False, "search"),
        ({"coverage": "no", "also": ["f1"]}, True, "expand"),
        (
            {"coverage": "no", "offer": {"action": "quick_search", "ask": "?", "query": "q"}},
            False,
            "answer_offer",
        ),
        ({"coverage": "no", "answer": False}, False, "act"),
        ({"coverage": "yes", "control": {"action": "resume_brief"}}, False, "control"),
    ],
)
def test_coverage_step(fields: dict, also_known: bool, step: str):
    assert coverage_step(CoveragePlan.model_validate(fields), also_known=also_known)[0] == step


def test_parse_coverage_drops_lookups_and_reads_unknown_coverage_as_yes():
    d, err = parse_coverage(
        cover(coverage="maybe", actions=[{"tool": "quick_search", "args": {}}, {"tool": "save_for_later"}])
    )
    assert err is None and d is not None
    assert d.coverage == "yes" and [a.tool for a in d.actions] == ["save_for_later"]
    assert parse_coverage("not json")[0] is None


# ---- the session ------------------------------------------------------------------------------------


async def test_speaker_starts_on_the_retrieved_evidence_in_parallel_with_the_planner():
    h = Harness({"voice.plan": [cover()], "voice.speak": ["Gridline Ventures led it [p:e1]."]})
    await h.start()
    await h.say("who led that round?")
    assert h.said() == ["Gridline Ventures led it."]
    assert h.resumes() == ["s2"]
    # one speaker call, started before the planner's request (no serial planner -> speaker step)
    assert h.model.roles()[:2] == ["voice.speak", "voice.plan"] and h.model.roles().count("voice.speak") == 1
    speak_tail = h.reqs("voice.speak")[0].messages[-1].content
    assert "EVIDENCE (retrieved for this question" in speak_tail
    assert "Acme raised $40M led by Gridline Ventures." in speak_tail
    plan_tail = h.reqs("voice.plan")[0].messages[-1].content
    assert "EVIDENCE (retrieved for this question; the speaker is answering" in plan_tail
    assert "JSON decision only" in plan_tail and "coverage" in h.reqs("voice.plan")[0].messages[0].content
    assert h.s.history[-1] == ("agent", "Gridline Ventures led it [p:p2].")  # aliases mapped back
    t = h.turn()["timings"]
    assert t["coverage"] == "yes" and t["step"] == "answer" and t["evidence_items"] >= 2


async def test_speaker_output_is_held_until_the_verdict_and_dropped_when_it_says_search():
    search = FakeSearch()
    h = Harness(
        {
            "voice.plan": [cover(coverage="no", search="Acme round other investors")],
            "voice.speak": [
                "It isn't clear who else invested [p:e1].",  # started on the evidence: never heard
                "Kite also invested, Acme Daily says [p:e3].",
            ],
        },
        tools={"search": search},
    )
    h.model.models["voice.plan"].delay_s = 0.01  # the speaker is done long before the verdict
    await h.start()
    await h.say("who else invested in Acme?")
    assert search.queries == ["Acme round other investors"]
    assert h.said() == ["Let me check.", "Kite also invested, Acme Daily says."]
    tail = h.reqs("voice.speak")[1].messages[-1].content
    assert "from quick_search('Acme round other investors'), run this turn" in tail
    assert "Acme raised $40M" in tail  # the retrieved evidence stays
    assert h.turn()["timings"]["step"] == "search"


async def test_held_answer_waits_for_the_verdict_and_logs_the_hold():
    h = Harness({"voice.plan": [cover()], "voice.speak": ["Gridline Ventures led it [p:e1]."]})
    h.model.models["voice.plan"].delay_s = 0.01
    await h.start()
    await h.say("who led that round?")
    assert h.said() == ["Gridline Ventures led it."]
    assert h.turn()["timings"]["hold_ms"] > 0  # its first sentence was ready before the verdict


async def test_partly_answers_then_offers_the_search_and_yes_runs_it():
    search = FakeSearch()
    h = Harness(
        {
            "voice.plan": [cover(coverage="partly", search="Acme Voltaic price")],
            "voice.speak": [
                "Gridline led the $40M round [p:e1].",
                "Analysts call it cheap, Acme Daily says.",
            ],
        },
        tools={"search": search},
    )
    await h.start()
    await h.say("how much does the Acme battery cost, and who funded it?")
    assert h.said() == ["Gridline led the $40M round.", SEARCH_OFFER_ASK]
    offer = h.s.dialogue.open_offer
    assert (
        offer is not None and offer.action == "quick_search" and offer.args == {"query": "Acme Voltaic price"}
    )
    assert search.queries == [] and h.resumes() == []  # held on the offer
    h.out.clear()
    await h.say("Yes please.")
    assert search.queries == ["Acme Voltaic price"]
    assert h.said() == ["Let me check.", "Analysts call it cheap, Acme Daily says."]


async def test_no_with_corpus_items_retrieval_missed_answers_from_them_without_searching():
    search = FakeSearch()
    h = Harness(
        {
            "voice.plan": [cover(coverage="no", also=["f2"])],
            "voice.speak": ["Not said.", "Three labs agreed on it [p:e9]."],
        },
        tools={"search": search},
    )
    await h.start()
    await h.say("who is Gridline?")
    assert search.queries == []
    assert h.said() == ["Three labs agreed on it."] or h.said()[0].startswith("Three labs")
    assert "Three labs agreed on a shared eval standard." in h.reqs("voice.speak")[1].messages[-1].content
    assert h.turn()["timings"]["step"] == "expand"


async def test_asked_first_offer_answers_and_never_searches():
    search = FakeSearch()
    offer = {"action": "quick_search", "ask": "Want me to look that up?", "query": "Acme round reactions"}
    h = Harness(
        {"voice.plan": [cover(coverage="no", offer=offer)], "voice.speak": ["Gridline led it [p:e1]."]},
        tools={"search": search},
    )
    await h.start()
    await h.say("what are people saying about Acme's round? ask me before you search")
    assert search.queries == []
    assert h.said() == ["Gridline led it.", "Want me to look that up?"]
    assert h.s.dialogue.open_offer is not None and h.s.dialogue.open_offer.args == {
        "query": "Acme round reactions"
    }


async def test_action_only_turn_drops_the_speaker_and_confirms_from_the_result():
    interests = [interest("i1", "batteries", "other", 0.4)]
    upd = {"changes": [{"op": "more", "label": "batteries", "interest_id": "i1"}]}
    h = Harness(
        {
            "voice.plan": [
                cover(intent="action", answer=False, actions=[{"tool": "update_interests", "args": upd}])
            ],
            "voice.speak": ["Noted, batteries it is."],
        },
        interests=interests,
    )
    await h.start()
    await h.say("more on batteries please")
    assert h.said() == ["Done: you'll hear more about batteries."]


async def test_control_in_the_verdict_navigates_and_says_nothing():
    h = Harness(
        {
            "voice.plan": [cover(intent="control", answer=False, control={"action": "skip_story"})],
            "voice.speak": ["Acme shipped it [p:e1]."],
        }
    )
    await h.start()
    await h.say("oh that's enough of this one, let's move along to the next please")
    assert h.said() == []
    assert h.resumes() == ["s3"]


async def test_unreadable_verdict_lets_the_evidence_bound_answer_be_heard():
    h = Harness({"voice.plan": ["I think the answer is"], "voice.speak": ["Gridline led it [p:e1]."]})
    await h.start()
    await h.say("who led that round?")
    assert h.said() == ["Gridline led it."]


async def test_empty_search_opens_a_bookmark_offer():
    h = Harness(
        {
            "voice.plan": [cover(coverage="no", search="Acme Voltaic recall")],
            "voice.speak": ["Not said.", "Nothing turned up on a recall."],
        },
        tools={"search": FakeSearch(hits=0)},
    )
    await h.start()
    await h.say("was the Acme battery recalled?")
    assert h.said()[0] == "Let me check." and h.s.dialogue.open_offer is not None
    assert h.s.dialogue.open_offer.action == "bookmark_question"


def test_config_selects_where_the_evidence_comes_from(monkeypatch: pytest.MonkeyPatch):
    assert VoiceConfig.from_agent_config({}).planner_evidence == "retrieve"
    assert VoiceConfig.from_agent_config({"voice": {"planner_evidence": "plan"}}).planner_evidence == "plan"
    monkeypatch.setenv("VOICE_PLANNER_EVIDENCE", "plan")
    assert VoiceConfig.from_agent_config({}).planner_evidence == "plan"
    monkeypatch.setenv("VOICE_PLANNER_EVIDENCE", "nope")
    with pytest.raises(ValueError):
        VoiceConfig.from_agent_config({})


def test_coverage_head_is_known_before_the_query_and_actions_stream():
    full = cover(coverage="partly", search="Acme Voltaic price", actions=[{"tool": "save_for_later"}])
    cut = full[: full.index('"search"') + 9]
    h = coverage_head(cut)
    assert h is not None and h.coverage == "partly" and h.search is None and h.actions == []
    assert coverage_head(full[: full.index('"coverage"')]) is None


def test_speaker_form_says_talk_about_its_material_as_what_i_have():
    assert speaker_form("The evidence doesn't say who paid.") == "What I have doesn't say who paid."
    assert speaker_form("But the sources I have don't show it.") == "But what I have don't show it."
    assert speaker_form("Police found new evidence against him.") == "Police found new evidence against him."


async def test_the_answer_is_released_on_the_verdict_before_the_rest_of_the_plan_streams():
    # A long search query and actions after the verdict: the held answer is said once "coverage" is in;
    # the plan's action runs after it, and the search for the rest is offered.
    long_tail = cover(
        coverage="partly",
        search="Acme Voltaic battery price per kilowatt hour " * 6,
        actions=[{"tool": "save_for_later", "args": {"story_id": "st1"}}],
    )
    h = Harness({"voice.plan": [long_tail], "voice.speak": ["Gridline led the round [p:e1]."]})
    h.model.models["voice.plan"].delay_s = 0.005
    await h.start()
    await h.say("how much does the Acme battery cost and who funded it? save it too")
    said = h.said()
    assert said[0] == "Gridline led the round." and said[-1] == SEARCH_OFFER_ASK
    assert h.store.saved == ["st1"]
    t = h.turn()["timings"]
    assert t["step"] == "answer_offer" and t["first_sentence_ms"] < t["verdict_ms"] + 200
