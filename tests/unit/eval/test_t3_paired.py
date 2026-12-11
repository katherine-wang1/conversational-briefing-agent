from __future__ import annotations

from eval.analysis.t3_paired import paired


def _r(i: str, arm: str, lab: str | None) -> dict:
    return {"id": i, "arm": arm, "judge": {"label": lab} if lab else {}}


def test_pairs_by_question_and_counts_discordant() -> None:
    rows = [
        _r("q1", "voice_baseline", "unsupported"), _r("q1", "voice_full", "correct_supported"),
        _r("q2", "voice_baseline", "correct_supported"), _r("q2", "voice_full", "correct_supported"),
        _r("q3", "voice_baseline", "correct_supported"), _r("q3", "voice_full", None),  # unjudged: left out
    ]
    res = paired(rows)
    assert res["n"] == 2
    t = res["tests"]["correct_supported"]
    assert (t["both"], t["baseline_only"], t["full_only"]) == (1, 0, 1)
    assert res["crosstab"]["unsupported"]["correct_supported"] == 1
