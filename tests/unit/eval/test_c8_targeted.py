from __future__ import annotations

from eval.analysis.c8_targeted import effects


def _v(any_u: float, u: float | None = None) -> dict[str, float]:
    u = any_u if u is None else u
    return {"unsupported": u, "any_unsupported": any_u, "any_not_supported": any_u}


def test_population_effect_dilutes_the_conditional_one_by_unchanged_slots() -> None:
    rows = [{"pre": _v(1), "final": _v(0)}, {"pre": _v(0), "final": _v(0)}]
    e = effects(rows, n_unchanged=8)
    assert e["any_unsupported"]["conditional"]["mean"] == -0.5
    assert e["any_unsupported"]["population"]["mean"] == -0.1  # -1 over 10 slots
    assert e["any_unsupported"]["population"]["n"] == 10
    assert e["changed_pre_any_unsupported"] == 0.5 and e["changed_final_any_unsupported"] == 0.0


def test_rows_without_a_final_story_are_left_out_of_differences() -> None:
    e = effects([{"pre": _v(1), "final": None}], n_unchanged=3)
    assert e["unsupported"]["conditional"]["n"] == 0
    assert e["unsupported"]["population"]["mean"] == 0.0
