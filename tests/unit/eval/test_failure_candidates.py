from __future__ import annotations

from eval.analysis.failure_candidates import CAP, _sample


def test_sample_caps_and_stratifies_by_user() -> None:
    rows = [{"user": "a", "i": i} for i in range(50)] + [{"user": "b", "i": i} for i in range(5)]
    out = _sample(rows)
    assert len(out) == CAP
    assert sum(r["user"] == "b" for r in out) == 5  # the small user is not crowded out
    assert _sample(rows[:3]) == rows[:3]
