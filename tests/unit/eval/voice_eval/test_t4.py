from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from app.agents.voice.context import is_resume_command
from app.agents.voice.fake_model import ScriptedModel, tool_call
from eval.voice_eval import harness, t4
from eval.voice_eval.harness import agent_features, load_context
from tests.unit.eval.voice_eval.test_t3 import FakeSearch

OFFER = "I don't have reactions to Cognition in my sources. Want me to search for recent coverage?"
CLOSED = "No, driverless rides cost the same as a regular ride [p:x]."

# The agent under test: main's (offers by wording, every utterance to the model) or Option A's (an `offer`
# tool; yes / no and control commands resolved in code). The suite grades both; a few fakes differ.
OPTION_A = agent_features()["offer_tool"]
option_a_only = pytest.mark.skipif(not OPTION_A, reason="Option A agent (offer tool) only")
main_only = pytest.mark.skipif(OPTION_A, reason="main's agent (no offer tool) only")


@pytest.fixture(autouse=True)
def fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(t4, "QUIET_S", 0.3)


def _sc(sid: str) -> t4.Scenario:
    sc = next(s for s in t4.scenarios() if s.id == sid)
    sc.resume_delay_s = 0.05 if sc.resume_delay_s <= t4.RESUME_DELAY_S else 5.0
    return sc


async def _run(sid: str, script: list[Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    sc = _sc(sid)
    ctx = load_context(*t4.FIXTURE)
    rec = await t4.run_scenario(sc, ctx, ScriptedModel(script), FakeSearch())
    return rec, t4.grade_record(sc, rec)


def _failed(g: dict[str, Any]) -> list[str]:
    return [a["name"] for a in g["assertions"] if not a["ok"]]


async def test_closed_answer_resumes_at_the_interrupted_sentence() -> None:
    rec, g = await _run("T4-01", [CLOSED])
    assert g["status"] == "pass", _failed(g)
    v = t4.View(rec)
    assert v.resumes(v.after_say(t4.Q_CLOSED_VEGAS)) == ["s014"]


async def test_answer_that_asks_holds_the_brief() -> None:
    rec, g = await _run("T4-03", [OFFER])
    assert g["status"] == "pass", _failed(g)


async def test_precondition_not_met_when_the_answer_does_not_ask() -> None:
    _, g = await _run("T4-03", [CLOSED])
    assert g["status"] == "precondition_not_met"
    _, g2 = await _run("T4-01", [OFFER])
    assert g2["status"] == "precondition_not_met"


async def test_bare_sure_acts_on_the_offer() -> None:
    rec, g = await _run(
        "T4-04",
        [OFFER, tool_call("quick_search", query="Cognition reactions"), "Developers praised it [p:d1]."],
    )
    assert g["status"] == "pass", _failed(g)


async def test_sure_without_acting_fails() -> None:
    _, g = await _run("T4-04", [OFFER, "Okay."])
    assert g["status"] == "fail"
    assert _failed(g) == ["acted on the offer: ran quick_search"]


@main_only
async def test_no_thanks_that_asks_again_does_not_resume() -> None:
    _, g = await _run("T4-05", [OFFER, "Okay. Anything else you want to know about Cognition?"])
    assert g["status"] == "fail"
    assert "the brief resumed after the no" in _failed(g)
    _, g2 = await _run("T4-05", [OFFER, "No problem."])
    assert g2["status"] == "pass", _failed(g2)


@option_a_only
async def test_no_thanks_resolves_the_offer_and_resumes() -> None:
    # Option A: a decline of an open question is resolved in code ("No problem."), so a model that would
    # have asked again is never called; the scenario passes either way it is produced.
    _, g = await _run("T4-05", [OFFER, "Okay. Anything else you want to know about Cognition?"])
    assert g["status"] == "pass", _failed(g)
    _, g2 = await _run("T4-05", [OFFER, "No problem."])
    assert g2["status"] == "pass", _failed(g2)


async def test_go_on_resumes_without_a_model_call() -> None:
    _, g = await _run("T4-06", [OFFER])
    assert g["status"] == "pass", _failed(g)


async def test_longer_remark_resume_via_navigate() -> None:
    _, g = await _run("T4-08", [OFFER, tool_call("navigate", action="resume_brief")])
    assert g["status"] == "pass", _failed(g)
    _, g2 = await _run(
        "T4-08", [OFFER, ["Sure, back to Cognition.", tool_call("navigate", action="resume_brief")]]
    )
    if is_resume_command(t4.LONG_RESUME):
        # Kate's Dec 3 change: a remark ending in "continue with the brief" resumes without a model call
        assert g2["status"] == "pass", _failed(g2)
    else:
        assert _failed(g2) == ["said nothing before resuming (no retelling)"]


async def test_keep_going_before_the_auto_resume() -> None:
    _, g = await _run("T4-10", ["The seed round was one point two billion dollars [p:x]."])
    assert g["status"] == "pass", _failed(g)


async def test_interest_drop_changes_memory() -> None:
    label = "Nvidia governance and congressional testimony"
    _, g = await _run(
        "T4-12",
        [[tool_call("update_interests", changes=[{"op": "remove", "label": label}])], "Done, dropped it."],
    )
    assert g["status"] == "pass", _failed(g)
    _, g2 = await _run("T4-12", ["Done, I've dropped it."])  # claims it, changes nothing
    assert g2["status"] == "fail"


async def test_navigation() -> None:
    # Option A routes "Skip this one." and "start this story again from the top" in code (no model call);
    # main's agent asks the model, which calls navigate
    skip = [] if OPTION_A else [tool_call("navigate", action="skip_story")]
    again = [] if OPTION_A else [tool_call("navigate", action="repeat")]
    _, g = await _run("T4-15", skip)
    assert g["status"] == "pass", _failed(g)
    _, g2 = await _run("T4-16", [])
    assert g2["status"] == "pass", _failed(g2)
    _, g3 = await _run("T4-17", again)
    assert g3["status"] == "pass", _failed(g3)
    _, g4 = await _run("T4-14", [])
    assert g4["status"] == "pass", _failed(g4)


async def test_records_regrade_and_table(tmp_path: Path) -> None:
    rec, g = await _run("T4-01", [CLOSED])
    rec2, _ = await _run("T4-03", [CLOSED])
    (tmp_path / "records.jsonl").write_text("".join(json.dumps(r, default=str) + "\n" for r in (rec, rec2)))
    t4.main(["grade", "--run", str(tmp_path)])
    res = json.loads((tmp_path / "results.json").read_text())["scenarios"]
    assert [r["status"] for r in res] == ["pass", "precondition_not_met"]
    assert res[0]["script"][0] == "hello" and any(x.startswith("say ") for x in res[0]["script"])
    assert any("resume_brief s014" in x for x in res[0]["transcript"])
    md = (tmp_path / "results.md").read_text()
    assert "| single | 2 | 1 | 0 | 1 | 0 | 1.00 |" in md
    assert "Voice architecture: single" in md
    assert res[0]["architecture"] == "single"
    # time from the question to the first sentence spoken back, per listener utterance
    assert [x["say"] for x in rec["latency"]] == [t4.Q_CLOSED_VEGAS]
    assert isinstance(rec["latency"][0]["first_sentence_ms"], int)
    assert res[0]["first_sentence_ms"] == [rec["latency"][0]["first_sentence_ms"]]


def test_scenarios_cover_the_plan() -> None:
    ids = [s.id for s in t4.scenarios()]
    assert len(ids) == len(set(ids)) == 28  # 17 from the plan + 11 Option A state scenarios



def test_eval_check_takes_the_scenario_count_from_t4() -> None:
    # The quick check once hardcoded 17 and failed a clean 28-scenario run.
    script = (Path(__file__).resolve().parents[4] / "scripts" / "eval_check.sh").read_text()
    assert "len(scenarios())" in script and "len(sc) == 17" not in script

def test_t4_25_is_an_interest_change_not_a_request_for_more_now() -> None:
    sc = next(s for s in t4.scenarios() if s.id == "T4-25")
    text = t4.INT_MORE_PHRASINGS[0]
    assert "interests" in text and "future briefs" in text and "Give me more about" not in text
    assert "phrasing 1" in sc.behaviour


def test_architecture_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import loader

    monkeypatch.setitem(loader.agent(), "voice", dict(loader.agent().get("voice") or {}))
    monkeypatch.delenv(harness.ARCHITECTURE_ENV, raising=False)
    monkeypatch.setenv(harness.AGENT_ARCHITECTURE_ENV, "x")  # restored after the test
    monkeypatch.delenv(harness.AGENT_ARCHITECTURE_ENV)
    with pytest.raises(SystemExit, match="must be one of"):
        harness.select_architecture("two_models")
    if not harness.supports_architecture():
        assert harness.select_architecture(None) == "single"
        assert harness.select_architecture("single") == "single"
        with pytest.raises(SystemExit, match="no voice.architecture setting"):
            harness.select_architecture("planner_speaker")
        monkeypatch.setenv(harness.ARCHITECTURE_ENV, "planner_speaker")
        with pytest.raises(SystemExit, match="no voice.architecture setting"):
            harness.select_architecture(None)
    # an agent with the setting (Option B): the flag sets it for the run, and the session config follows
    loader.agent()["voice"]["architecture"] = "single"
    monkeypatch.delenv(harness.ARCHITECTURE_ENV, raising=False)
    assert harness.supports_architecture()
    assert harness.select_architecture("planner_speaker") == "planner_speaker"
    assert loader.agent()["voice"]["architecture"] == "planner_speaker"
    assert os.environ[harness.AGENT_ARCHITECTURE_ENV] == "planner_speaker"  # what the agent's config reads
    assert harness.config_architecture(harness.voice_config(idle_end_s=0)) == "planner_speaker"
    monkeypatch.setenv(harness.ARCHITECTURE_ENV, "single")
    assert harness.select_architecture(None) == "single"
    assert os.environ[harness.AGENT_ARCHITECTURE_ENV] == "single"
    # the agent's own variable is honoured when the eval's is unset
    monkeypatch.delenv(harness.ARCHITECTURE_ENV)
    monkeypatch.setenv(harness.AGENT_ARCHITECTURE_ENV, "planner_speaker")
    assert harness.select_architecture(None) == "planner_speaker"
    assert set(harness.role_models()) >= {"voice.turn"}


@pytest.mark.parametrize(
    ("text", "filler"),
    [
        ("Sure.", True),
        ("Let me check.", True),
        ("Okay, one moment.", True),
        ("Right — let me look that up.", True),
        ("Good question.", True),
        ("Sure, Anthropic raised five billion dollars.", False),
        ("Yes, that is right.", False),
        ("No.", False),
        ("Let me check what the sources say about the fares and the cities.", False),
    ],
)
def test_is_filler(text: str, filler: bool) -> None:
    assert harness.is_filler(text) is filler


def test_spoken_latency_skips_filler() -> None:
    rec = harness.Recorder()
    rec.events = [
        {"t": 0.0, "dir": "client", "step": "say", "text": "q"},
        {
            "t": 0.2,
            "dir": "server",
            "msg": {"type": "transcript", "role": "agent", "turn_id": "s001", "text": "Brief."},
        },
        {
            "t": 0.5,
            "dir": "server",
            "msg": {"type": "transcript", "role": "agent", "turn_id": "t1", "text": "Sure."},
        },
        {
            "t": 1.25,
            "dir": "server",
            "msg": {"type": "transcript", "role": "agent", "turn_id": "t1", "text": "It rose."},
        },
    ]
    lat = harness.spoken_latency(rec, 0, ["s001"])
    assert lat == {"first_sentence_ms": 500, "first_content_ms": 1250}
    assert harness.spoken_latency(rec, 0, ["s001"], until=3) == {
        "first_sentence_ms": 500,
        "first_content_ms": None,
    }
    assert harness.pct([300, None, 100, 200], 0.5) == 200 and harness.pct([], 0.9) is None


def test_summarize_pass_rate_across_runs(tmp_path: Path) -> None:
    def run(d: str, statuses: dict[str, str]) -> Path:
        p = tmp_path / d
        p.mkdir()
        sc = [{"id": k, "behaviour": f"b {k}", "status": v} for k, v in statuses.items()]
        (p / "results.json").write_text(json.dumps({"meta": {}, "scenarios": sc}))
        return p

    r1 = run("r1", {"T4-01": "pass", "T4-02": "fail", "T4-03": "pass"})
    r2 = run("r2", {"T4-01": "pass", "T4-02": "pass", "T4-03": "precondition_not_met"})
    r3 = run("r3", {"T4-01": "pass", "T4-02": "fail", "T4-03": "error"})
    out = tmp_path / "t4_control.md"
    t4.main(["summarize", "--runs", str(r1), str(r2), str(r3), "--out", str(out)])
    md = out.read_text()
    assert "| T4-01 | b T4-01 | pass | pass | pass | 3 | 3 | 1.00 |" in md
    assert "| T4-02 | b T4-02 | fail | pass | fail | 1 | 3 | 0.33 |" in md
    assert "| T4-03 | b T4-03 | pass | precondition not met | error | 1 | 1 | 1.00 |" in md
    assert "| single | 3 | 3 | 5 / 7 | 0.71 | 2 | - |" in md
    assert "run 1 (single)" in md


# ---- Option A scenarios, graded against the fake model -------------------------------------------------

STATEMENT_OFFER = [
    "I don't have reactions to Cognition's round in my sources [p:x].",
    tool_call(
        "offer", action="quick_search", ask="I could look that up if you like.", query="Cognition reactions"
    ),
]


@option_a_only
async def test_statement_offer_holds() -> None:
    _, g = await _run("T4-18", [STATEMENT_OFFER])
    assert g["status"] == "pass", _failed(g)


@option_a_only
async def test_statement_offer_without_the_tool_fails() -> None:
    # Offered in words only: no state, no "?" to fall back on, so the brief runs over the offer.
    _, g = await _run("T4-18", ["I could look that up if you like."])
    assert g["status"] == "fail"
    assert "an offer was opened as state (offer tool)" in _failed(g)


@option_a_only
async def test_yes_runs_the_offered_query_in_code() -> None:
    offer = tool_call("offer", action="quick_search", ask="Want me to search?", query="Cognition reactions")
    _, g = await _run("T4-20", [["Not in my sources.", offer], "Developers praised it [p:d1]."])
    assert g["status"] == "pass", _failed(g)


@option_a_only
async def test_yes_to_a_bookmark_runs_in_code() -> None:
    offer = tool_call(
        "offer",
        action="bookmark_question",
        ask="Shall I bookmark that?",
        query="What is Cognition's revenue?",
    )
    _, g = await _run("T4-28", [[offer]])
    assert g["status"] == "pass", _failed(g)


@option_a_only
async def test_rhetorical_question_inside_a_closed_answer_resumes() -> None:
    _, g = await _run("T4-21", ["Why does it matter? It funds the lab for years [p:x]."])
    assert g["status"] == "pass", _failed(g)


@option_a_only
async def test_say_that_again_and_from_the_top_are_routed() -> None:
    for sid in ("T4-23", "T4-24"):
        _, g = await _run(sid, [])
        assert g["status"] == "pass", (sid, _failed(g))


async def test_one_interests_tool_for_more() -> None:
    label = "agent memory research"
    for sid in ("T4-25", "T4-26", "T4-27"):
        _, g = await _run(
            sid, [[tool_call("update_interests", changes=[{"op": "more", "label": label}])], "Will do."]
        )
        assert g["status"] == "pass", (sid, _failed(g))


@option_a_only
async def test_offers_and_resolved_replies_are_logged() -> None:
    offer = tool_call("offer", action="quick_search", ask="Want me to search?", query="Cognition reactions")
    rec, g = await _run("T4-20", [["Not in my sources.", offer], "Developers praised it [p:d1]."])
    assert g["status"] == "pass", _failed(g)
    v = t4.View(rec)
    offers = [e for e in v.ev if e["dir"] == "client" and e["step"] == "offer"]
    replies = [e for e in v.ev if e["dir"] == "client" and e["step"] == "offer_reply"]
    want = {"action": "quick_search", "ask": "Want me to search?", "query": "Cognition reactions"}
    assert offers[0]["args"] == want
    assert replies[0]["args"]["reply"] == "accept"
    assert replies[0]["args"]["offer"]["query"] == "Cognition reactions"
    # offers are not tool runs: the tools the "yes" turn ran are only the offered search
    assert [t["name"] for t in v.tools(v.after_say("Yes please."))] == ["quick_search"]
    assert any(" offer " in line for line in t4.transcript_lines(rec["events"]))
