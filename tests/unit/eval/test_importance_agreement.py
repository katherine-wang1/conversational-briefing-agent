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


def test_recount_from_coverage_file_and_before_after(tmp_path):
    from eval.analysis.importance_agreement import main, recount, stories_per_day

    items = _items()
    for iid, it in items.items():
        it["url"] = f"https://x/{iid}"
        it["_hidden"]["story_ids"] = [iid[3:]]
    # hand-merged row: two old stories, the second one's URL carries the count
    items["rk:hs-245"]["_hidden"]["story_ids"] = ["hs-245", "hs-other"]
    items["rk:hs-245"]["_hidden"]["urls"] = ["https://x/rk:hs-245", "https://x/other"]

    def row(sid, day, n, urls):
        return {"story_id": sid, "first_seen": f"{day}T08:00:00Z", "n_domains_14d": n, "urls": urls}

    rows = [
        row("v-244", "2026-11-24", 1, ["https://x/rk:hs-244"]),  # was 3: syndicated copies collapsed
        row("v-245a", "2026-11-24", 2, ["https://x/rk:hs-245"]),
        row("v-245b", "2026-11-24", 4, ["https://x/other"]),
        row("v-252", "2026-11-25", 2, ["https://x/rk:hs-252"]),
        row("v-x", "2026-11-25", 3, ["https://elsewhere"]),
    ]
    new = recount(items, rows)
    assert new["rk:hs-244"]["_hidden"]["n_domains"] == 1 and not new["rk:hs-244"]["_hidden"]["important_cov"]
    assert new["rk:hs-244"]["_hidden"]["n_domains_before"] == 3
    assert new["rk:hs-245"]["_hidden"]["n_domains"] == 4  # max over the merged row's stories
    assert new["rk:hs-240"]["_hidden"]["n_domains"] == 0  # URL in no label story
    assert stories_per_day(rows, ks=(2, 3)) == {
        2: {"2026-11-24": 2, "2026-11-25": 2},
        3: {"2026-11-24": 1, "2026-11-25": 1},
    }

    paths = {}
    for name, data in (("items", list(items.values())), ("cov", rows)):
        paths[name] = tmp_path / f"{name}.jsonl"
        paths[name].write_text("".join(json.dumps(x) + "\n" for x in data))
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps(_rows()))
    out = tmp_path / "agree.md"
    # the live day's rows are recounted from the v1 file for the "before" (v1) view: same counts here
    v1 = tmp_path / "v1.jsonl"
    v1.write_text(
        "".join(
            json.dumps(row(f"o-{i[3:]}", it["date"], it["_hidden"]["n_domains"], [it["url"]])) + "\n"
            for i, it in items.items()
            if it["date"] == "2026-11-25"
        )
    )
    argv = ["--labels", str(labels), "--items", str(paths["items"]), "--coverage", str(paths["cov"])]
    argv += ["--v1-coverage", str(v1)]
    assert main([*argv, "--digests", str(tmp_path), "--out", str(out), "--live-days", "2026-11-25"]) == 0
    md = out.read_text()
    assert "## Before / after" in md and "| 2 | Top+Worth |" in md and "live 11-25" in md
    res = json.loads(out.with_suffix(".json").read_text())
    assert res["before"]["k"]["2"]["top"]["tp"] == 3
    # in-sample (Nov 24) / out-of-sample (Nov 25) / pooled, for v1 and the recount
    assert "## In-sample vs out-of-sample" in md and "2026-11-25 (out-of-sample)" in md
    sp = res["splits"]
    assert set(sp) == {"v1 (before)", "after (`cov.jsonl`)"}
    assert sp["v1 (before)"]["in_sample"]["days"] == ["2026-11-24"]
    assert sp["v1 (before)"]["out_of_sample"]["days"] == ["2026-11-25"]
    assert sp["v1 (before)"]["all"]["n"] == sp["v1 (before)"]["in_sample"]["n"] + 4
    # Nov 25: Top is 252 (n = 2 under v1 and after)
    assert sp["after (`cov.jsonl`)"]["out_of_sample"]["k"]["2"]["top"]["tp"] == 1


def test_live_day_not_ranked_yet(tmp_path):
    from eval.analysis.importance_agreement import main

    items = _items()
    paths = tmp_path / "items.jsonl"
    paths.write_text("".join(json.dumps(x) + "\n" for x in items.values()))
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps(_rows()[:1]))  # only Nov 24 ranked
    out = tmp_path / "a.md"
    argv = ["--labels", str(labels), "--items", str(paths), "--live-days", "2026-11-25", "--out", str(out)]
    assert main([*argv, "--v1-coverage", str(tmp_path / "missing.jsonl"), "--digests", str(tmp_path)]) == 0
    assert "| v1 | 2026-11-25 (out-of-sample) | 0 | not ranked yet |" in out.read_text()
