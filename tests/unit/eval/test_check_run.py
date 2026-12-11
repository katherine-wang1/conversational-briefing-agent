from __future__ import annotations

import json
from pathlib import Path

from eval.analysis.check_run import check


def _run(tmp: Path, replay: dict) -> list[str]:
    d = tmp / "r"
    d.mkdir()
    (d / "summary.json").write_text(json.dumps({"days_ok": 1, "days_failed": 0, "replay": replay}))
    (d / "manifest.json").write_text(json.dumps({"experiment_cfg": {}, "users": [], "window": {"days": 1}}))
    problems, _ = check(tmp, "r")
    return [p for p in problems if "search" in p]


def test_all_live_searches_empty_is_a_problem(tmp_path: Path) -> None:
    # 2026-12-08: the Tavily key was over its plan limit; every search errored and days still counted ok.
    assert _run(tmp_path, {"searches": 10, "search_cache_hits": 0, "hits_kept": 0})


def test_searches_with_hits_or_only_cache_hits_are_fine(tmp_path: Path) -> None:
    assert not _run(tmp_path, {"searches": 10, "hits_kept": 0, "hits_dropped_later": 3})
    (tmp_path / "x").mkdir()
    assert not _run(tmp_path / "x", {"searches": 4, "search_cache_hits": 4, "hits_kept": 0})
    (tmp_path / "y").mkdir()
    assert not _run(tmp_path / "y", {"searches": 0})


def _session(**kw: object) -> object:
    from types import SimpleNamespace

    base = {"turns": [], "brief_completed": False, "end_reason": "natural", "stories": [], "held_by_agent_question": 0}
    base.update(kw)
    return SimpleNamespace(**base)


def _st(heard: str) -> object:
    from types import SimpleNamespace

    return SimpleNamespace(heard=heard)


def test_session_cut_short_by_the_listener_after_hearing_a_story_is_ok() -> None:
    from eval.analysis.check_run import session_ok

    assert session_ok(_session(end_reason="cut_short", stories=[_st("full"), _st("none")]))
    assert not session_ok(_session(end_reason="cut_short", stories=[_st("none")]))
    assert not session_ok(_session(end_reason="natural", stories=[_st("full")]))
    assert session_ok(_session(brief_completed=True))
    assert session_ok(_session(turns=[1]))


def test_naive_arm_short_briefs_are_notes_not_problems(monkeypatch, tmp_path: Path) -> None:  # noqa: ANN001
    from types import SimpleNamespace

    import eval.analysis.check_run as cr

    def rec(n: int) -> object:
        return SimpleNamespace(
            brief=SimpleNamespace(stories=[], sentences=[]) if n == 0 else SimpleNamespace(
                stories=[SimpleNamespace(story_ref=f"x{i}") for i in range(n)],
                sentences=[SimpleNamespace(kind="story", story_ref=f"x{i}") for i in range(n)],
            ),
            packs=[] if n == 0 else [SimpleNamespace(passages=[1])],
            cos={},
            session=_session(brief_completed=True),
            snapshot={},
        )

    monkeypatch.setattr(cr, "load_day_records", lambda d, r: {("p", "d0"): rec(0), ("p", "d1"): rec(2)})
    for naive in (True, False):
        d = tmp_path / str(naive)
        (d / "r").mkdir(parents=True)
        (d / "r" / "summary.json").write_text(json.dumps({"days_failed": 0}))
        flags = {"pipeline": "naive", "claim_check": False} if naive else {"claim_check": False}
        (d / "r" / "manifest.json").write_text(
            json.dumps({"experiment_cfg": {"flags": flags}, "users": ["p"], "window": {"days": 2}})
        )
        problems, info = cr.check(d, "r")
        notes = [i for i in info if i.startswith("NOTE:")]
        if naive:
            assert not problems and len(notes) == 3  # two short briefs, one with no packs
        else:
            assert len(problems) == 3 and not notes


def test_compare_shows_excluded_metrics_as_not_measurable() -> None:
    from eval.analysis.compare_arms import compare

    units = {
        "a": {"relevance": {("u1", 0): 0.5, ("u2", 0): 0.4}},
        "b": {"relevance": {("u1", 0): 0.1, ("u2", 0): 0.2}},
    }
    md = compare(["a", "b"], "a", units, n_resamples=50, metrics=["relevance"],
                 exclude={"b": {"relevance"}}, exclude_note="why")
    assert "| `b` | not measurable |" in md and "`b`: relevance. why" in md
    assert "| `a` | 0.450" in md
