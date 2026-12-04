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
