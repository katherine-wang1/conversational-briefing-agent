"""T2 volume cuts: the harness-level pre-C8 capture (eval/runner/real.py) and the stratified story sample
judged pre- and post-C8 (eval/analysis/judge_runs.py)."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from datetime import date

from app.contracts.brief import BriefSentence, SourcePack
from eval.analysis import judge_runs as jr
from eval.runner.fakes import FakeModelClient


@dataclass
class _Unit:
    body: list[BriefSentence]


@dataclass
class _Ctx:
    packs: dict = field(default_factory=dict)
    check: bool = True


def _pack(ref: str) -> SourcePack:
    return SourcePack.model_validate(
        {
            "story_ref": ref,
            "headline": "h",
            "facts": [],
            "passages": [
                {
                    "passage_id": "p1",
                    "doc_id": "d",
                    "url": "https://x",
                    "text": "t",
                    "char_start": 0,
                    "char_end": 1,
                }
            ],
            "depth": "standard",
        }
    )


def test_c8_capture_records_and_passes_through(monkeypatch):
    from app.agents.cos import pipeline
    from eval.runner import real

    seen = {}

    async def fake_settle(cc, order, units, reserves, ctx, **kw):  # noqa: ANN001, ANN202
        seen["args"] = (cc, order, reserves, kw)
        return "settled"

    monkeypatch.setattr(pipeline, "settle_stories", fake_settle)
    real.install_c8_capture()
    real.install_c8_capture()  # idempotent
    assert pipeline.settle_stories.__wrapped__ is fake_settle
    units = {
        "a": _Unit([BriefSentence(sid="s1", text="One.", story_ref="a", kind="story")]),
        "b": _Unit([BriefSentence(sid="s2", text="Two.", story_ref="b", kind="story")]),
    }
    ctx = _Ctx(packs={"a": _pack("a")})

    async def go():  # noqa: ANN202
        sink: list = []
        tok = real._C8_SINK.set(sink)
        try:
            out = await pipeline.settle_stories("cc", ["a", "b", "zz"], units, ["r"], ctx, concurrency=2)
        finally:
            real._C8_SINK.reset(tok)
        return out, sink

    out, sink = asyncio.run(go())
    assert out == "settled" and seen["args"] == ("cc", ["a", "b", "zz"], ["r"], {"concurrency": 2})
    rec = sink[0]
    assert rec["order"] == ["a", "b"] and rec["check"] is True
    assert rec["stories"]["a"]["sentences"] == [{"sid": "s1", "text": "One."}]
    assert rec["stories"]["a"]["pack"]["story_ref"] == "a" and rec["stories"]["b"]["pack"] is None
    # outside a cos_daily context the wrapper only passes through
    assert asyncio.run(pipeline.settle_stories("cc", ["a"], units, [], ctx)) == "settled"


def _slots(n_users: int, n_days: int, per: int) -> list[jr.Slot]:
    return [
        jr.Slot(f"u{u}", date(2026, 11, 24 + d), f"r{k}", f"b{u}{d}", f"r{k}")
        for u in range(n_users)
        for d in range(n_days)
        for k in range(per)
    ]


def test_sample_is_stratified_and_fixed():
    pool = _slots(5, 6, 6)  # 180 stories in 30 cells
    s = jr.sample_slots(pool, 60, seed=7)
    assert len(s) == 60 and len({x.key for x in s}) == 60
    per_cell = {}
    for x in s:
        per_cell[(x.profile, x.day)] = per_cell.get((x.profile, x.day), 0) + 1
    assert len(per_cell) == 30 and set(per_cell.values()) == {2}
    assert [x.key for x in s] == [x.key for x in jr.sample_slots(pool, 60, seed=7)]
    assert [x.key for x in s] != [x.key for x in jr.sample_slots(pool, 60, seed=8)]
    assert len(jr.sample_slots(pool, 500)) == 180  # capped at the pool
    s45 = jr.sample_slots(pool, 45, seed=1)
    counts = {}
    for x in s45:
        counts[(x.profile, x.day)] = counts.get((x.profile, x.day), 0) + 1
    assert set(counts.values()) == {1, 2}


def _judge() -> FakeModelClient:
    def story(req):  # noqa: ANN001, ANN202
        text = req.messages[-1].content
        sids = [t.split("]")[0][1:] for t in text.split("\n") if t.startswith("[s")]
        bad = "DRAFT" in text  # pre-C8 drafts carry an unsupported claim; finals don't
        return {"claims": [{"claim": "c", "sids": sids[:1], "label": "unsupported" if bad else "supported"}]}

    return FakeModelClient({"judge.faithfulness_story": story})


def test_judge_run_pre_and_post_c8(tmp_path):
    from eval.analysis.compare_arms import GROUPS, compare, run_units
    from eval.runner.fakes import FakeAgent, scripted_sim_client
    from eval.runner.manifest import RunManifest
    from eval.runner.runner import run_manifest
    from eval.sim.profile import load_panel

    m = RunManifest(
        run_id="p-full",
        experiment="full",
        seed=1,
        window={"start": "2026-11-24", "days": 2, "slice": "test"},
        users=["sim_t01"],
        panel_split="all",
        concurrency=1,
        brief_time_utc="15:00",
    )
    asyncio.run(run_manifest(m, FakeAgent(), scripted_sim_client(), tmp_path))
    # add what the real harness records: pre-C8 drafts, and a C8 record with one story dropped
    # without replacement (it stays out of the final brief)
    tp = next((tmp_path / "p-full" / "traces").glob("sim_t01.jsonl"))
    rows = [json.loads(x) for x in tp.read_text().splitlines()]
    for r in rows:
        refs = []
        for s in r["brief"]["sentences"]:
            if s["kind"] == "story" and s["story_ref"] and s["story_ref"] not in refs:
                refs.append(s["story_ref"])
        packs = {p["story_ref"]: p for p in r["packs"]}
        stories = {
            ref: {
                "sentences": [{"sid": "s900", "text": f"DRAFT claim about {ref}."}],
                "pack": packs.get(ref),
            }
            for ref in [*refs, "gone"]
        }
        r["cos"] = {
            "c8_pre": {"check": True, "order": [*refs, "gone"], "stories": stories},
            "c8": {"stories": {**{x: {"status": "repaired"} for x in refs}, "gone": {"status": "dropped"}}},
        }
    tp.write_text("".join(json.dumps(r) + "\n" for r in rows))

    res = asyncio.run(jr.judge_run(_judge(), "p-full", runs_dir=tmp_path, model="fake", per_arm=60))
    fin, pre, eff = res["final"], res["pre_c8"], res["c8_effect"]
    assert pre["sample"]["unit"] == "story slot entering C8"
    assert pre["sample"]["n"] == pre["sample"]["pool"]  # small run: everything
    assert fin["rates"]["any_unsupported"]["mean"] == 0.0
    assert pre["rates"]["any_unsupported"]["mean"] == 1.0
    assert eff["dropped_without_replacement"] == 2  # one "gone" slot a day
    assert eff["final_minus_pre"]["any_unsupported"]["mean"] == -1.0
    assert eff["by_status"]["dropped"]["final_any_unsupported"] is None
    for f in (jr.JUDGED, jr.JUDGED_PRE, jr.C8_EFFECT):
        assert (tmp_path / "p-full" / f).exists()

    profiles = {p.id: p for p in load_panel()}
    units = {r: run_units(r, profiles, runs_dir=tmp_path) for r in ("p-full", "p-full:pre_c8")}
    assert units["p-full:pre_c8"]["story_any_unsupported"] and "relevance" not in units["p-full:pre_c8"]
    assert "c8_repaired" not in units["p-full:pre_c8"]
    md = compare(["p-full", "p-full:pre_c8"], "p-full", units, n_resamples=50, metrics=GROUPS["t2"])
    assert "`p-full:pre_c8`" in md

    # a small per-arm sample is stratified by day
    res2 = asyncio.run(
        jr.judge_run(_judge(), "p-full", runs_dir=tmp_path, model="fake", per_arm=2, suffix=".x")
    )
    assert res2["pre_c8"]["sample"]["n"] == 2 and res2["pre_c8"]["sample"]["cells"] == 2
    assert (tmp_path / "p-full" / "judged" / "faithfulness_story.x.json").exists()


def test_smaller_sample_is_subset_of_larger():
    """A pilot (--per-arm 10) judges a subset of the full sample, so the full run reuses its calls."""
    pool = _slots(5, 6, 6)
    for small, big in ((10, 40), (10, 60), (40, 60)):
        a = {x.key for x in jr.sample_slots(pool, small, seed=jr.SEED)}
        b = {x.key for x in jr.sample_slots(pool, big, seed=jr.SEED)}
        assert len(a) == small and a <= b


def test_unchanged_story_reuses_final_grade(tmp_path):
    from eval.runner.fakes import FakeAgent, scripted_sim_client
    from eval.runner.manifest import RunManifest
    from eval.runner.runner import run_manifest

    m = RunManifest(
        run_id="p-kept",
        experiment="full",
        seed=1,
        window={"start": "2026-11-24", "days": 1, "slice": "test"},
        users=["sim_t01"],
        panel_split="all",
        concurrency=1,
        brief_time_utc="15:00",
    )
    asyncio.run(run_manifest(m, FakeAgent(), scripted_sim_client(), tmp_path))
    tp = next((tmp_path / "p-kept" / "traces").glob("sim_t01.jsonl"))
    rows = [json.loads(x) for x in tp.read_text().splitlines()]
    for r in rows:
        by: dict[str, list] = {}
        for s in r["brief"]["sentences"]:
            if s["kind"] == "story" and s["story_ref"]:
                by.setdefault(s["story_ref"], []).append(s)
        refs = list(by)
        assert len(refs) >= 2
        packs = {p["story_ref"]: p for p in r["packs"]}
        # first story changed by C8 (a draft); the rest identical text under other sentence ids
        stories = {
            ref: {
                "sentences": (
                    [{"sid": "s900", "text": f"DRAFT claim about {ref}."}]
                    if i == 0
                    else [{"sid": f"p{j}", "text": s["text"]} for j, s in enumerate(by[ref])]
                ),
                "pack": packs.get(ref),
            }
            for i, ref in enumerate(refs)
        }
        r["cos"] = {
            "c8_pre": {"check": True, "order": refs, "stories": stories},
            "c8": {"stories": {x: {"status": "repaired" if i == 0 else "kept"} for i, x in enumerate(refs)}},
        }
    tp.write_text("".join(json.dumps(r) + "\n" for r in rows))
    n_stories = len(refs)

    calls = {"n": 0}

    def story(req):  # noqa: ANN001, ANN202
        calls["n"] += 1
        text = req.messages[-1].content
        sids = [t.split("]")[0][1:] for t in text.split("\n") if t.startswith("[") and "]" in t]
        bad = "DRAFT" in text
        return {"claims": [{"claim": "c", "sids": sids[:1], "label": "unsupported" if bad else "supported"}]}

    res = asyncio.run(
        jr.judge_run(
            FakeModelClient({"judge.faithfulness_story": story}),
            "p-kept",
            runs_dir=tmp_path,
            model="fake",
            per_arm=60,
        )
    )
    pre = res["pre_c8"]
    assert pre["sample"]["reused_from_final"] == n_stories - 1 and pre["sample"]["judged"] == 1
    assert calls["n"] == n_stories + 1  # finals, plus only the changed draft
    assert len(pre["per_story"]) == n_stories
    # reused results carry the pre-C8 sentence ids
    reused_sids = {x for r in pre["results"] for c in r["output"]["claims"] for x in c["sids"]}
    assert any(x.startswith("p") for x in reused_sids)
    eff = res["c8_effect"]
    assert (
        eff["by_status"]["kept"]["pre_any_unsupported"]
        == eff["by_status"]["kept"]["final_any_unsupported"]
        == 0.0
    )
    assert eff["by_status"]["repaired"]["pre_any_unsupported"] == 1.0


def test_projection_from_ledger(tmp_path):
    p = tmp_path / "judge_ledger.jsonl"
    p.write_text('{"model": "old", "cost_usd": 5}\n')
    off = p.stat().st_size
    with p.open("a") as f:
        f.write('{"model": "a/x", "cost_usd": 0.2, "kind": "call"}\n')
        f.write('{"model": "a/x", "cost_usd": 0, "kind": "cache_hit"}\n')
        f.write('{"model": "b/y", "cost_usd": 0.3, "kind": "call"}\n')
    sp = jr.ledger_spend(p, off)
    assert sp == {"a/x": {"usd": 0.2, "calls": 1.0}, "b/y": {"usd": 0.3, "calls": 1.0}}
    out = jr.projection(sp, 10, [60])
    assert "measured $0.50" in out and "--per-arm 60: $3.00" in out


def test_main_builds_a_client_per_run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # Each run is its own asyncio.run; a client reused across loops crashed with "Event loop is closed".
    made: list[object] = []
    seen: list[object] = []
    monkeypatch.setattr(jr, "judge_client", lambda *a, **k: made.append(object()) or made[-1])
    monkeypatch.setattr(jr, "assert_not_agent_family", lambda m: None)

    async def fake_run(client, r, **kw):  # noqa: ANN001, ANN003
        seen.append(client)
        return {}

    monkeypatch.setattr(jr, "judge_run", fake_run)
    monkeypatch.setenv("EVAL_LEDGER_DIR", str(tmp_path))
    assert jr.main(["--runs", "a", "b", "--models", "x/y", "--runs-dir", str(tmp_path)]) == 0
    assert len(made) == 2 and seen == made
