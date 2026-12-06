import json

import pytest

from eval.analysis.importance_agreement import (
    kendall_tau_b,
    load_kate,
    report,
    spearman,
    top_n_pred,
)


def _items():
    out = {}
    spec = {
        "2026-11-24": [1, 1, 1, 2, 3, 6],
        "2026-11-25": [1, 1, 2, 2],
    }
    for day, ns in spec.items():
        for j, n in enumerate(ns):
            iid = f"rk:hs-{day[-2:]}{j}"
            out[iid] = {
                "item_id": iid,
                "date": day,
                "day_order": j + 1,
                "headline": f"h{day[-2:]}{j}",
                "_hidden": {
                    "n_domains": n,
                    "important_cov": n >= 2,
                    "weight": 10.0 if n == 1 else 1.0,
                    "urls": [f"https://x/{iid}"],
                },
            }
    return out


def _rows():
    # Nov 24 as stored in the db (wrapped), Nov 25 as in the download backup
    return [
        {
            "id": "2026-11-24",
            "data": {
                "kind": "importance_rank",
                "tiers": {
                    "rk:hs-240": "skip",
                    "rk:hs-241": "skip",
                    "rk:hs-242": "top",
                    "rk:hs-243": "worth",
                    "rk:hs-244": "top",
                    "rk:hs-245": "top",
                },
                "top_order": ["rk:hs-245", "rk:hs-244", "rk:hs-242"],
            },
        },
        {
            "exported_at": "x",
            "days": [
                {
                    "date": "2026-11-25",
                    "tiers": {
                        "rk:hs-250": "skip",
                        "rk:hs-251": "worth",
                        "rk:hs-252": "top",
                        "rk:hs-253": "skip",
                        "rk:hs-240": "top",
                        "rk:nope": "top",
                    },
                    "top_order": [],
                }
            ],
        },
    ]


def test_load_kate():
    items = _items()
    tiers, order, problems = load_kate(_rows(), items)
    assert len(tiers) == 10
    assert tiers["rk:hs-240"] == "skip"  # the stray copy in Nov 25's row is rejected
    assert len(problems) == 2
    assert order == {"2026-11-24": ["rk:hs-245", "rk:hs-244", "rk:hs-242"]}


def test_rank_correlations():
    assert spearman([1, 2, 3, 4], [1, 2, 3, 4]) == pytest.approx(1.0)
    assert spearman([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1.0)
    assert kendall_tau_b([1, 2, 3], [1, 3, 2]) == pytest.approx(1 / 3)
    assert spearman([1, 1, 1], [1, 2, 3]) is None


def test_top_n_ties_pro_rata():
    n = {"a": 5, "b": 2, "c": 2, "d": 1}
    p = top_n_pred(list(n), n, 2)
    assert p == {"a": 1.0, "b": 0.5, "c": 0.5, "d": 0.0}
    assert top_n_pred(list(n), n, 9) == {i: 1.0 for i in n}


def test_report(tmp_path):
    items = _items()
    tiers, order, _ = load_kate(_rows(), items)
    md, res = report(tiers, order, items, digests=tmp_path)
    k2 = res["pooled"]["k"][2]["top"]
    # Top: 242 (n=1), 244, 245, 252 -> coverage k=2 important: 243, 244, 245, 252, 253
    assert k2["tp"] == 3 and k2["fp"] == 2 and k2["fn"] == 1
    assert k2["precision"] == pytest.approx(0.6) and k2["recall"] == pytest.approx(0.75)
    # the n=1 Top story stands for 10 stories in the population
    assert k2["recall_pop"] == pytest.approx(3 / 13)
    assert res["pooled"]["spearman"] > 0
    assert "No newsroom digests found" in md
    assert "Recommendation" in md
    json.dumps(res, default=str)


def test_newsroom(tmp_path):
    items = _items()
    tiers, order, _ = load_kate(_rows(), items)
    (tmp_path / "2026-11-24_ai.json").write_text(
        json.dumps(
            {
                "entries": [
                    {"importance": 90, "urls": ["https://x/rk:hs-245"]},
                    {"importance": 40, "urls": ["https://x/rk:hs-241"]},
                ]
            }
        )
    )
    md, res = report(tiers, order, items, digests=tmp_path)
    s = res["newsroom"]["2026-11-24"]
    assert s["matched"] == 2
    assert s["in_digest_vs_top"]["precision"] == pytest.approx(0.5)
    assert "Newsroom editor vs Kate" in md
