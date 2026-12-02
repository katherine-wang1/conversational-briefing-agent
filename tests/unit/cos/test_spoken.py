"""Spoken brief: rundown teasers, whole-story claim check (ARCH-1), near-duplicate report, payload."""

from app.agents.cos.prompts import load_prompt
from app.agents.cos.spoken import finish_script, near_duplicates, rundown_sentence
from app.agents.cos.write import (
    BriefDraft,
    DraftSentence,
    DraftTeaser,
    Teaser,
    _payload,
    assemble,
    listener_interests,
    teasers,
)
from app.contracts.agent_io import OpenQuestion
from app.contracts.brief import BriefSentence, BriefStory, CandidateScores, Passage, SelectedStory, SourcePack
from tests.unit.cos.fakes import (
    FakeModelClient,
    claim_handler,
    claim_text_handler,
    story_handler,
    write_handler,
)
from tests.unit.cos.fixtures import NOW, memory
from tests.unit.cos.test_pipeline import check_grounded, handlers, run


def P(pid: str, text: str = "Acme released X-1.") -> Passage:
    return Passage(passage_id=pid, doc_id="d", url="u", text=text, char_start=0, char_end=len(text))


def story(ref: str) -> BriefStory:
    return BriefStory(story_ref=ref, slot="for_you", headline=ref, why_tag="for you")


def S(sid: str, text: str, kind: str = "story", ref: str | None = "a", cites=None) -> BriefSentence:
    if kind == "story" and cites is None:
        cites = ["p1"]
    return BriefSentence(sid=sid, text=text, kind=kind, story_ref=ref, cites=cites or [])  # type: ignore[arg-type]


# ---- prompts and payload ------------------------------------------------------------------------


def test_write_prompt_v4_is_a_podcast():
    pr = load_prompt("cos.write_brief")
    assert pr.version == "4"
    body = pr.body
    for must in ("rundown", "bridge", "word budget", "one paragraph", "[p:PASSAGE_ID]", "no screen"):
        assert must in body, must
    assert "Never invent a link" in body and "Never name a system category" in body
    assert load_prompt("cos.claim_check").version == "3"  # follow-up research still checks per sentence
    assert load_prompt("cos.check_story").role == "cos.claim_check"
    assert "rewrite" not in load_prompt("cos.check_story").body.split("Don't rewrite")[0].lower()
    assert "whole" in load_prompt("cos.write_story").body


def test_payload_hides_slots_and_unasked_followups_and_gives_interests():
    sel = [SelectedStory(story_ref="a", slot="for_you", rank=1, why_tag="for you", mmr_score=0.5)]
    packs = {"a": SourcePack(story_ref="a", headline="A", facts=[], passages=[P("p1")], depth="light")}
    text = _payload(sel, {"a": "Acme X-1"}, packs, [], [], 180, {"a": ["agent memory"]})
    assert "slot=" not in text and "for_you" not in text
    assert "do not mention follow-ups" in text
    assert "listener interests it matches: agent memory" in text
    q = OpenQuestion(id="q", question="When?", created_at=NOW, status="answered")
    assert "When?" in _payload(sel, {}, packs, [], [q], None)


def test_listener_interests_maps_because_to_labels():
    sc = CandidateScores(
        story_ref="a",
        relevance=0.8,
        because=["i-agents", "bogus"],
        adjacency="core",
        novelty=0.5,
        importance=50,
        dive_likelihood=0.5,
    )
    assert listener_interests({"a": sc}, memory().interests) == {"a": ["agent memory"]}


# ---- C7 assembly additions ----------------------------------------------------------------------


def _sel_packs():
    sel = [
        SelectedStory(story_ref="a", slot="big_news", rank=1, why_tag="big news", mmr_score=0.5),
        SelectedStory(story_ref="b", slot="for_you", rank=2, why_tag="for you", mmr_score=0.4),
    ]
    packs = {
        "a": SourcePack(story_ref="a", headline="A", facts=[], passages=[P("p1")], depth="light"),
        "b": SourcePack(story_ref="b", headline="B", facts=[], passages=[P("p2")], depth="light"),
    }
    return sel, packs


def test_teasers_must_cite_their_own_story():
    sel, packs = _sel_packs()
    draft = BriefDraft(
        sentences=[],
        rundown=[
            DraftTeaser(story_ref="a", text="Acme shipping X-1.", cites=["p1"]),
            DraftTeaser(story_ref="b", text="something", cites=["p1"]),  # other story's passage
            DraftTeaser(story_ref="zzz", text="unknown", cites=["p1"]),
        ],
    )
    out = teasers(draft, sel, packs)
    assert list(out) == ["a"] and out["a"].text == "Acme shipping X-1"


def test_uncited_sentences_with_numbers_are_dropped():
    sel, packs = _sel_packs()
    draft = BriefDraft(
        sentences=[
            DraftSentence(text="Good morning.", kind="intro"),
            DraftSentence(text="Here are 2 stories.", kind="intro"),
            DraftSentence(text="Acme released X-1.", story_ref="a", cites=["p1"]),
            DraftSentence(text="Ask me about the 3 versions.", story_ref="a", kind="transition"),
        ]
    )
    sents, _, notes = assemble(draft, sel, {}, packs, [], {})
    assert [s.text for s in sents] == ["Good morning.", "Acme released X-1.", sents[-1].text]
    assert sum("with a number" in n for n in notes) == 2


def test_unattributed_transitions_go_with_their_story():
    sel, packs = _sel_packs()
    draft = BriefDraft(
        sentences=[
            DraftSentence(text="Good morning.", kind="intro"),
            DraftSentence(text="First, the biggest story.", kind="transition"),  # signpost for a
            DraftSentence(text="Acme released X-1.", story_ref="a", cites=["p1"]),
            DraftSentence(text="Ask me about it.", kind="transition"),  # hook for a
            DraftSentence(text="Next, energy.", kind="transition"),  # signpost for b
            DraftSentence(text="Bolt opened a plant.", story_ref="b", cites=["zzz"]),  # uncited: dropped
            DraftSentence(text="Ask me more.", kind="transition"),  # hook for b
            DraftSentence(text="Which one?", kind="outro"),
        ]
    )
    sents, stories, _ = assemble(draft, sel, {}, packs, [], {})
    refs = {s.text: s.story_ref for s in sents}
    assert refs["First, the biggest story."] == "a"
    assert refs["Ask me about it."] == "a"
    assert refs["Next, energy."] == "b" and refs["Ask me more."] == "b"
    assert [st.story_ref for st in stories] == ["a"]
    fin = finish_script(sents, stories, {})
    texts = [s.text for s in fin.sentences]
    assert "Ask me about it." in texts
    assert "Next, energy." not in texts and "Ask me more." not in texts  # b's orphans are removed


# ---- near-duplicates are reported, never removed (ARCH-1) -----------------------------------------

LOOPHOLE = (
    "Chinese companies have been tapping Nvidia chips remotely from data centers in these countries, "
    "a loophole the U.S. Commerce Department closed earlier this month."
)


def test_near_duplicates_are_reported_and_kept():
    sents = [
        S("s003", "Nvidia is checking whether partners meet U.S. export requirements."),
        S("s004", LOOPHOLE),
        S("s005", "The U.S. Commerce Department closed that loophole earlier this month."),
        S("s006", "It is new.", ref="b"),
        S("s007", "It is new, really.", ref="b"),
    ]
    notes = near_duplicates(sents)
    assert notes == ["near-duplicate (96) kept: s004 and s005"]
    fin = finish_script(sents, [story("a"), story("b")], {})
    assert [s.sid for s in fin.sentences if s.kind == "story"] == ["s003", "s004", "s005", "s006", "s007"]
    assert fin.notes == notes


# ---- rundown ------------------------------------------------------------------------------------


def test_rundown_counts_and_lists_surviving_stories():
    t = {"a": Teaser("a", "Acme shipping X-1", ["p1"]), "b": Teaser("b", "Bolt's new plant", ["p2"])}
    r = rundown_sentence([story("a"), story("b")], t)
    assert r.text == "Two stories this morning: Acme shipping X-1 and Bolt's new plant."
    assert r.kind == "intro" and r.cites == ["p1", "p2"]
    three = rundown_sentence([story("a"), story("b"), story("c")], t)
    assert three.text == "Three stories this morning, starting with Acme shipping X-1, then Bolt's new plant."
    assert rundown_sentence([story("c")], t).text == "One story this morning."
    assert rundown_sentence([], t) is None


def test_finish_inserts_rundown_after_greeting_and_ends_with_outro():
    sents = [S("s000", "Good morning.", "intro", None), S("s001", "Acme released X-1.")]
    fin = finish_script(sents, [story("a")], {"a": Teaser("a", "Acme shipping X-1", ["p1"])})
    assert [s.kind for s in fin.sentences] == ["intro", "intro", "story", "outro"]
    assert fin.sentences[1].text == "One story this morning: Acme shipping X-1."


# ---- end to end through run_cos_daily -------------------------------------------------------------


async def _first_story_ref():
    script, *_ = await run(
        client=FakeModelClient(handlers(**{"cos.write_brief": write_handler(spoken=True)}))
    )
    return script


async def test_spoken_run_has_rundown_signposts_and_hooks():
    script = await _first_story_ref()
    n = len(script.stories)
    assert script.sentences[1].text.startswith("Six stories this morning, starting with")
    assert n == 6
    first = script.stories[0].story_ref
    kinds = [s.kind for s in script.sentences if s.story_ref == first]
    assert kinds == ["transition", "story", "story", "transition"]


def _client(**over):
    return FakeModelClient(
        handlers(
            **{"cos.write_brief": write_handler(spoken=True), "cos.write_story": story_handler(), **over}
        )
    )


async def test_unsupported_sentence_is_repaired_with_its_story_whole():
    # s001 = first story's signpost, s002 its headline sentence, s003 its detail.
    base = await _first_story_ref()
    ref = base.stories[0].story_ref
    client = _client(**{"cos.claim_check": claim_text_handler(("The detail behind " + ref,))})
    script, packs, trace, *_ = await run(client=client)
    in_story = [s for s in script.sentences if s.story_ref == ref]
    # the handoff and hook stay, the paragraph is the repaired one; nothing dangles
    assert [s.kind for s in in_story] == ["transition", "story", "transition"]
    assert in_story[1].text == f"{ref} was fixed from its passages."
    assert len(script.stories) == 6
    check_grounded(script, packs)
    rec = next(e.detail for e in trace.of("C8", "code") if "stories" in e.detail)
    assert rec["repaired"] == [ref] and rec["stories"][ref]["flagged"][0]["reason"] == "made up"
    assert "cos.write_story" in client.roles()


async def test_story_failing_its_repair_is_dropped_whole_and_a_reserve_takes_its_place():
    base = await _first_story_ref()
    ref = base.stories[0].story_ref
    client = _client(
        **{
            "cos.claim_check": claim_text_handler((f"Story {ref} happened", f"{ref} was fixed")),
        }
    )
    script, packs, trace, *_ = await run(client=client)
    refs = [s.story_ref for s in script.stories]
    assert ref not in refs and len(refs) == 6  # the story count holds
    rec = next(e.detail for e in trace.of("C8", "code") if "stories" in e.detail)
    new = rec["replaced"][ref]
    assert refs[0] == new  # in the dropped story's place
    assert ref in rec["dropped_stories"] and ref in rec["dropped_text"]
    assert all(s.story_ref != ref for s in script.sentences)  # its handoff and hook go too
    check_grounded(script, packs)


async def test_failed_teaser_only_leaves_the_rundown():
    base = await _first_story_ref()
    ref = base.stories[0].story_ref
    client = _client(**{"cos.claim_check": claim_handler(unsupported={f"r:{ref}"})})
    script, packs, *_ = await run(client=client)
    assert ref in [s.story_ref for s in script.stories]
    assert f"the {ref} story" not in script.sentences[1].text
    assert script.sentences[1].text.startswith("Six stories this morning")
    assert "cos.write_story" not in client.roles()


async def test_no_single_sentence_is_ever_dropped():
    base = await _first_story_ref()
    client = _client(**{"cos.claim_check": claim_handler()})
    script, *_ = await run(client=client)
    story_sents = [s for s in script.sentences if s.kind == "story"]
    base_sents = [s for s in base.sentences if s.kind == "story"]
    assert [s.text for s in story_sents] == [s.text for s in base_sents]


async def test_a_second_repair_can_save_the_story():
    base = await _first_story_ref()
    ref = base.stories[0].story_ref
    client = _client(
        **{
            "cos.claim_check": claim_text_handler(("The detail behind " + ref, "loosely")),
            "cos.write_story": [story_handler("{ref} was loosely fixed."), story_handler()],
        }
    )
    script, packs, trace, *_ = await run(client=client)
    in_story = [s for s in script.sentences if s.story_ref == ref and s.kind == "story"]
    assert [s.text for s in in_story] == [f"{ref} was fixed from its passages."]
    rec = next(e.detail for e in trace.of("C8", "code") if "stories" in e.detail)
    assert rec["repaired"] == [ref] and rec["stories"][ref]["flagged"][-1]["after_repair"] == 1
    check_grounded(script, packs)


def _with_line(line: str):
    base = write_handler(spoken=True)

    def h(req):  # noqa: ANN001,ANN202
        return {**base(req), "rundown_line": line}

    return h


async def test_writer_rundown_line_is_used_when_every_story_survives():
    line = "Six stories this morning, starting with the first one."
    client = _client(**{"cos.write_brief": _with_line(line), "cos.claim_check": claim_handler()})
    script, *_ = await run(client=client)
    assert script.sentences[1].text == line


async def test_writer_rundown_line_is_dropped_when_a_story_changes():
    base = await _first_story_ref()
    ref = base.stories[0].story_ref
    line = "Six stories this morning, starting with the first one."
    client = _client(
        **{
            "cos.write_brief": _with_line(line),
            "cos.claim_check": claim_text_handler((f"Story {ref} happened", f"{ref} was fixed")),
        }
    )
    script, *_ = await run(client=client)
    opening = script.sentences[1].text
    assert opening != line and opening.startswith("Six stories this morning")



async def test_a_writer_reply_without_stories_is_asked_again():
    real = write_handler(spoken=True)
    empty = {"intro": "Good morning.", "rundown_line": "Six stories."}
    client = _client(**{"cos.write_brief": [empty, real]})
    script, _, trace, *_ = await run(client=client)
    assert len(script.stories) == 6
    assert any("no stories" in e.detail.get("reason", "") for e in trace.degradations)
