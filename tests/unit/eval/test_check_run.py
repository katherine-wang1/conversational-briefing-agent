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
