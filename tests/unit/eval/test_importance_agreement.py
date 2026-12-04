import json

from eval.analysis.importance_agreement import agreement, load_kate, report


def _items():
    out = {}
    for i, n in enumerate([0, 1, 1, 2, 3, 5]):
        iid = f"imp:hs-{i}"
        s = "4+" if n >= 4 else str(n)
        out[iid] = {
            "item_id": iid,
            "display_order": i + 1,
            "date": "2026-11-24",
            "headline": f"h{i}",
            "_hidden": {"n_domains": n, "important_cov": n >= 2, "stratum": s},
        }
    return out


def test_agreement_by_k():
    items = _items()
    rows = [
        {"id": "i01", "data": {"label": "no"}},
        {"key": "labels/i02", "label": "no"},
        {"item_id": "imp:hs-2", "label": "yes"},
        {"item_id": "imp:hs-3", "label": "yes"},
        {"item_id": "imp:hs-4", "label": "unsure"},
        {"item_id": "imp:hs-5", "label": "yes"},
    ]
    kate, problems = load_kate(rows, items)
    assert not problems and len(kate) == 6
    pop = {"0": 10, "1": 100, "2": 5, "3": 2, "4+": 1}
    r2 = agreement(kate, items, 2, pop)
    assert r2["n"] == 5
    assert r2["confusion"] == {
        "kate_yes_cov_yes": 2,
        "kate_yes_cov_no": 1,
        "kate_no_cov_yes": 0,
        "kate_no_cov_no": 2,
    }
    assert abs(r2["accuracy"] - 0.8) < 1e-9
    r1 = agreement(kate, items, 1, pop)
    assert r1["confusion"]["kate_no_cov_yes"] == 1
    md, res = report(kate, items, pop)
    assert "| 2 | 5 |" in md and len(res) == 4
    json.dumps(res)
