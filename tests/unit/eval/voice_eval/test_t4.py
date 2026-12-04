from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.agents.voice.context import is_resume_command
from app.agents.voice.fake_model import ScriptedModel, tool_call
from eval.voice_eval import t4
from eval.voice_eval.harness import load_context
from tests.unit.eval.voice_eval.test_t3 import FakeSearch

OFFER = "I don't have reactions to Cognition in my sources. Want me to search for recent coverage?"
CLOSED = "No, driverless rides cost the same as a regular ride [p:x]."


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


async def test_no_thanks_that_asks_again_does_not_resume() -> None:
    _, g = await _run("T4-05", [OFFER, "Okay. Anything else you want to know about Cognition?"])
    assert g["status"] == "fail"
    assert "the brief resumed after the no" in _failed(g)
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
    _, g = await _run("T4-15", [tool_call("navigate", action="skip_story")])
    assert g["status"] == "pass", _failed(g)
    _, g2 = await _run("T4-16", [])
    assert g2["status"] == "pass", _failed(g2)
    _, g3 = await _run("T4-17", [tool_call("navigate", action="repeat")])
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
    assert "| 2 | 1 | 0 | 1 | 0 | 1.00 |" in md


def test_seventeen_scenarios_cover_the_plan() -> None:
    ids = [s.id for s in t4.scenarios()]
    assert len(ids) == len(set(ids)) == 17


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
    assert "| 3 | 3 | 5 / 7 | 0.71 | 2 |" in md
