"""Judge selection (eval/analysis/select_judge.py) and the T2 grounding units, with fake judges."""

from __future__ import annotations

import json

from eval.analysis import select_judge as sj
from eval.runner.fakes import FakeModelClient

STORY_ITEMS = [
    {
        "item_id": "st1",
        "sentences": [["s1", "Acme raised $40M."], ["s2", "It plans a chip."]],
        "passages": [{"passage_id": "p1", "text": "Acme raised $40 million."}],
    },
    {
        "item_id": "st2",
        "sentences": [{"sid": "s1", "text": "Foo shipped a model."}],
        "passages": [["p1", "Foo shipped a model on Monday."]],
    },
]
ANSWER_ITEMS = [
    {"item_id": "a1", "question": "Who led?", "answer": "Foo Capital.", "passages": [["p1", "Foo led."]]},
    {"item_id": "a2", "question": "When?", "answer": "I can look that up.", "passages": []},
]
LABELS = [
    {"item_id": "st1", "sentences": {"s1": "supported", "s2": "unsupported"}},
    {"item_id": "st2", "batch": "story", "sentences": {"s1": "supported"}},
    {"item_id": "a1", "grounded": "grounded", "answered": "answered"},
    {"item_id": "a2", "label": "not", "answered": "deflected"},
]


def _judge(story_flag_s2: bool) -> FakeModelClient:
    def story(req):  # noqa: ANN001, ANN202
        text = req.messages[-1].content
        claims = [{"claim": "raised", "sids": ["s1"], "label": "supported"}]
        if story_flag_s2 and "[s2]" in text:
            claims.append({"claim": "chip", "sids": ["s2"], "label": "unsupported"})
        return {"claims": claims}

    def qa(req):  # noqa: ANN001, ANN202
        return {"label": "abstained" if "look that up" in req.messages[-1].content else "correct_supported"}

    return FakeModelClient({"judge.faithfulness_story": story, "judge.qa": qa})


async def test_select_judge_agreement_and_recommendation():
    labels = sj.load_labels(LABELS)
    stories, answers = sj.story_items(STORY_ITEMS), sj.answer_items(ANSWER_ITEMS)
    good = await sj.evaluate(_judge(True), "good", stories, answers, labels)
    lax = await sj.evaluate(_judge(False), "lax", stories, answers, labels)
    assert good.story3["n"] == 3 and good.story3["accuracy"] == 1.0 and good.story3["kappa"] == 1.0
    assert lax.story3["accuracy"] < 1.0
    assert good.answered["accuracy"] == 1.0 and good.grounded["n"] == 1
    good.cost_usd, lax.cost_usd = 0.02, 0.01
    assert sj.recommend([good, lax], lambda r: r.story3.get("kappa"), 0.05) == "good"
    assert sj.recommend([good, lax], lambda r: r.story3.get("kappa"), 2.0) == "lax"  # cheaper, within margin
    md = sj.report([good, lax], 0.05)
    assert "T2 story judge" in md and "`good`" in md


def test_grounding_units_from_judged_run(tmp_path):
    import asyncio

    from eval.analysis.compare_arms import GROUPS, compare, run_units
    from eval.analysis.judge_runs import judge_run
    from eval.runner.fakes import FakeAgent, scripted_sim_client
    from eval.runner.manifest import RunManifest
    from eval.runner.runner import run_manifest
    from eval.sim.profile import load_panel

    m = RunManifest(
        run_id="g-full",
        experiment="full",
        seed=1,
        window={"start": "2026-11-24", "days": 2, "slice": "test"},
        users=["sim_t01"],
        panel_split="all",
        concurrency=1,
        brief_time_utc="15:00",
    )
    asyncio.run(run_manifest(m, FakeAgent(), scripted_sim_client(), tmp_path))
    out = asyncio.run(judge_run(_judge(True), "g-full", runs_dir=tmp_path, model="fake"))
    assert out["owners"] and json.loads((tmp_path / "g-full" / "judged" / "faithfulness_story.json").read_text())
    profiles = {p.id: p for p in load_panel()}
    units = {"g-full": run_units("g-full", profiles, runs_dir=tmp_path)}
    assert units["g-full"]["story_unsupported"]  # keyed per (user, day)
    assert all(len(k) == 2 for k in units["g-full"]["story_unsupported"])
    md = compare(["g-full"], "g-full", units, n_resamples=50, metrics=GROUPS["t2"])
    assert "Unsupported claims per story" in md and "Relevance" not in md
