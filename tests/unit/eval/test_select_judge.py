"""Judge selection (eval/analysis/select_judge.py) and the T2 grounding units, with fake judges."""

from __future__ import annotations

from eval.analysis import select_judge as sj
from eval.runner.fakes import FakeModelClient

STORY_ITEMS = [
    {
        "item_id": "story:r1:ai-1",
        "display_order": 1,
        "sentences": [
            {"sid": "s001", "text": "Acme raised $40M."},
            {"sid": "s002", "text": "It plans a chip."},
            {"sid": "s003", "text": "Here is why that matters."},
        ],
        "passages": [
            {"passage_id": "p1", "source": "acme.com", "kind": "", "text": "Acme raised $40 million."}
        ],
    },
    {
        "item_id": "story:r1:ai-2",
        "display_order": 2,
        "sentences": [{"sid": "s010", "text": "Foo shipped a model."}],
        "passages": [
            {"passage_id": "p9", "source": "foo.ai", "kind": "note_fact", "text": "Foo shipped a model."}
        ],
    },
    {  # not labelled by Kate: skipped
        "item_id": "story:r1:ai-3",
        "display_order": 3,
        "sentences": [{"sid": "s020", "text": "Bar."}],
        "passages": [],
    },
]
ANSWER_ITEMS = [
    {
        "item_id": "answer:r1:t02",
        "display_order": 1,
        "context": [
            {"role": "user", "text": "Tell me about Acme"},
            {"role": "agent", "text": "Acme raised."},
        ],
        "question": "Who led?",
        "answer": "Foo Capital.",
        "passages": [{"passage_id": "p1", "source": "x", "kind": "", "text": "Foo led.", "cited": True}],
    },
    {
        "item_id": "answer:r1:t05",
        "display_order": 2,
        "context": [],
        "question": "When?",
        "answer": "I can look that up.",
        "passages": [],
    },
]
# As the labelling page stores them (db collection `labels`); the second row has no item_id (key only).
LABELS = [
    {
        "item_id": "story:r1:ai-1",
        "kind": "story",
        "sentences": {"s001": "supported", "s002": "unsupported", "s003": "no_claim"},
        "note": "",
        "updated_at": "2026-12-05T10:00:00Z",
    },
    {"key": "s02", "kind": "story", "sentences": {"s010": "supported"}, "note": ""},
    {
        "item_id": "answer:r1:t02",
        "kind": "answer",
        "label": "correct_supported",
        "answered": "answered",
        "sources_answer": "yes",
    },
    {
        "item_id": "answer:r1:t05",
        "kind": "answer",
        "label": "abstained",
        "answered": "deflected",
        "sources_answer": "no",
    },
]


def _judge(story_flag_s2: bool) -> FakeModelClient:
    def story(req):  # noqa: ANN001, ANN202
        text = req.messages[-1].content
        claims = [
            {"claim": "raised", "sids": ["s001"], "label": "supported"},
            {"claim": "shipped", "sids": ["s010"], "label": "supported"},
            {"claim": "floating", "sids": [], "label": "supported"},
        ]
        claims.append(
            {"claim": "chip", "sids": ["s002"], "label": "unsupported" if story_flag_s2 else "supported"}
        )
        return {"claims": [c for c in claims if not c["sids"] or f"[{c['sids'][0]}]" in text]}

    def qa(req):  # noqa: ANN001, ANN202
        return {"label": "abstained" if "look that up" in req.messages[-1].content else "correct_supported"}

    return FakeModelClient({"judge.faithfulness_story": story, "judge.qa": qa})


def _load():
    stories, answers = sj.story_items(STORY_ITEMS), sj.answer_items(ANSWER_ITEMS)
    return stories, answers, sj.load_labels(LABELS, stories, answers)


def test_load_labels_page_shape():
    stories, answers, labels = _load()
    assert set(labels.sentences) == {"story:r1:ai-1", "story:r1:ai-2"}  # s02 mapped via display_order
    assert labels.answer == {"answer:r1:t02": "correct_supported", "answer:r1:t05": "abstained"}
    assert labels.sources_answer["answer:r1:t05"] == "no"
    # answerability follows Kate's sources_answer
    assert (
        answers["answer:r1:t05"].qa_input(labels.sources_answer["answer:r1:t05"]).answerability
        == "unanswerable"
    )
    assert answers["answer:r1:t02"].qa_input("yes").answerability == "answerable"
    assert answers["answer:r1:t02"].qa_input(None).answerability == "answerable"
    # the question carries the exchange before it, as in T3
    assert "Listener: Tell me about Acme" in answers["answer:r1:t02"].question
    # wrapped and backup-download rows unwrap the same way
    wrapped = sj.load_labels(
        [{"key": "labels/a02", "value": {"kind": "answer", "label": "incorrect"}}], stories, answers
    )
    assert wrapped.answer == {"answer:r1:t05": "incorrect"}
    backup = sj.load_labels([{"exported_at": "x", "labels": LABELS}], stories, answers)
    assert backup.sentences == labels.sentences


def test_sentence_labels_worst_and_no_claim():
    stories, _, _ = _load()
    x = stories["story:r1:ai-1"].input
    out = sj.jspecs.StoryFaithfulnessOutput(
        claims=[
            {"claim": "a", "sids": ["s001"], "label": "supported"},
            {"claim": "b", "sids": ["s001", "s002"], "label": "partial"},
            {"claim": "c", "sids": ["s002"], "label": "supported"},
            {"claim": "d", "sids": [], "label": "unsupported"},
        ]
    )
    lab, dropped = sj.sentence_labels(x, out)
    assert lab == {"s001": "partial", "s002": "partial", "s003": "no_claim"} and dropped == 1


async def test_select_judge_agreement_and_recommendation():
    stories, answers, labels = _load()
    good = await sj.evaluate(_judge(True), "good", stories, answers, labels)
    lax = await sj.evaluate(_judge(False), "lax", stories, answers, labels)
    assert good.story_items == 2 and good.story4["n"] == 4  # ai-3 unlabelled: skipped
    assert good.story4["accuracy"] == 1.0 and good.story4["kappa"] == 1.0
    assert good.story2["accuracy"] == 1.0 and good.unattributed_claims == 2
    assert lax.story4["accuracy"] == 0.75 and lax.story2["accuracy"] == 0.75
    assert good.answer4["n"] == 2 and good.answer4["accuracy"] == 1.0
    good.cost_usd, lax.cost_usd = 0.02, 0.01
    assert sj.recommend([good, lax], lambda r: r.story4.get("kappa"), 0.05) == "good"
    assert sj.recommend([good, lax], lambda r: r.story4.get("kappa"), 2.0) == "lax"  # cheaper, within margin
    md = sj.report([good, lax], 0.05)
    assert "T2 story judge" in md and "`good`" in md and "unsupported -> supported" in md


async def test_subset_and_judge_errors():
    stories, answers, _ = _load()
    labels = sj.load_labels(LABELS[2:3], stories, answers)  # one answer only
    r = await sj.evaluate(_judge(True), "m", stories, answers, labels)
    assert r.story_items == 0 and r.answer4["n"] == 1 and not r.story4

    def boom(req):  # noqa: ANN001, ANN202
        raise RuntimeError("down")

    r = await sj.evaluate(FakeModelClient({"judge.qa": boom}), "m", stories, answers, labels)
    assert r.answer_items == 0 and r.errors


def test_dry_run_on_real_items(tmp_path, capsys):
    import json

    items = [json.loads(x) for x in open(sj.FINAL / "items_story.jsonl")]
    ans = [json.loads(x) for x in open(sj.FINAL / "items_answer.jsonl")]
    rows = [
        {
            "item_id": items[0]["item_id"],
            "kind": "story",
            "sentences": {items[0]["sentences"][0]["sid"]: "partial"},
        },
        {
            "key": "a01",
            "kind": "answer",
            "label": "unsupported",
            "answered": "answered",
            "sources_answer": "yes",
        },
    ]
    p = tmp_path / "labels.jsonl"
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert sj.main(["--labels", str(p), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "n: 30 stories" in out and "15 answers" in out  # the calibration judges every item
    assert "labels: 1 stories (1 sentences), 1 answers labelled" in out
    est = sj.estimate(
        sj.story_items(items),
        sj.answer_items(ans),
        sj.load_labels(rows, sj.story_items(items), sj.answer_items(ans)),
        ["openai/gpt-6.2-sol", "openai/gpt-6.1-terra", "google/gemini-4-hydrogen"],
    )
    c = est["cost_usd"]
    assert 0 < c["openai/gpt-6.1-terra"] < c["openai/gpt-6.2-sol"] < 0.1
    # measured: gemini reasons at length, so it costs more per story than sol despite its list price
    assert c["openai/gpt-6.2-sol"] < c["google/gemini-4-hydrogen"] and not est["unpriced"]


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
    out = asyncio.run(judge_run(_judge(True), "g-full", runs_dir=tmp_path, model="fake"))["final"]
    assert (
        out["owners"]
        and out["sample"]["n"] == out["sample"]["pool"]
        and (tmp_path / "g-full" / "judged" / "faithfulness_story.json").exists()
    )
    profiles = {p.id: p for p in load_panel()}
    units = {"g-full": run_units("g-full", profiles, runs_dir=tmp_path)}
    assert units["g-full"]["story_unsupported"]  # keyed per (user, day)
    assert all(len(k) == 2 for k in units["g-full"]["story_unsupported"])
    md = compare(["g-full"], "g-full", units, n_resamples=50, metrics=GROUPS["t2"])
    assert "Unsupported claims per story" in md and "Relevance" not in md


# ---- two-judge calibration ------------------------------------------------------------------------


async def test_two_judge_calibration_and_disagreements():
    stories, answers, _ = _load()
    a = await sj.run_judge_model(_judge(True), "openai/a", stories, answers)
    b = await sj.run_judge_model(_judge(False), "google/b", stories, answers)
    assert set(a.sentences) == set(stories) and set(a.answers) == set(answers)
    assert a.sentences["story:r1:ai-1"]["s002"][0] == "unsupported"
    assert a.sentences["story:r1:ai-1"]["s003"] == ("no_claim", "")
    cal = sj.inter_judge(a, b)
    # 5 sentences (ai-3's single sentence has no claim from either judge); they differ only on s002
    assert cal["story4"]["n"] == 5 and cal["story4"]["accuracy"] == 0.8
    assert cal["story2"]["accuracy"] == 0.8
    assert cal["answer4"]["accuracy"] == 1.0
    a.cost_usd, b.cost_usd = 0.02, 0.01
    rec = sj.recommend_calibration(cal, [a, b])
    assert rec["answer"]["ok"] and rec["answer"]["use"] == ["google/b"]  # cheaper
    assert not rec["story"]["ok"] and rec["story"]["use"] == ["openai/a", "google/b"]
    rows = {r["item_id"]: r for r in STORY_ITEMS}
    md = sj.disagreements_md(a, b, rows, {r["item_id"]: r for r in ANSWER_ITEMS})
    assert "It plans a chip." in md and "**A: unsupported**" in md and "**B: supported**" in md
    assert "Answers (0)" in md
    rep = sj.report_calibration([a, b], cal, rec)
    assert "Inter-judge agreement" in rep and "κ below threshold" in rep
    # the human path still works off the same verdicts
    _, _, labels = _load()
    h = sj.compare_with_labels(a, labels)
    assert h.story4["accuracy"] == 1.0 and h.answer4["n"] == 2


def test_refuses_agent_family_and_tinker_judges():
    import pytest

    from eval.analysis.judge_runs import assert_not_agent_family

    for m in ("anthropic/claude-haiku-5.5", "tinker:inkling-small"):
        with pytest.raises(SystemExit):
            assert_not_agent_family(m)
    assert_not_agent_family("google/gemini-4-hydrogen")


async def test_reuse_saved_verdicts_and_story_only_report(tmp_path):
    """--reuse: a judge's verdicts reload from an earlier .jsonl (+ _claims.jsonl, prorated cost)."""
    import json

    stories, answers, _ = _load()
    a = await sj.run_judge_model(_judge(True), "openai/a", stories, answers)
    assert set(a.claims) == set(stories)
    path = tmp_path / "cal.jsonl"
    rows = [
        {"model": a.model, "item_id": i, "sid": sid, "label": v[0], "rationale": v[1]}
        for i, s in a.sentences.items()
        for sid, v in s.items()
    ] + [{"model": a.model, "item_id": i, "label": v[0], "rationale": v[1]} for i, v in a.answers.items()]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    (tmp_path / "cal_claims.jsonl").write_text(
        "".join(json.dumps({"model": a.model, "item_id": i, "claims": c}) + "\n" for i, c in a.claims.items())
    )
    n = len(a.sentences) + len(a.answers)
    meta = {"rates": {a.model: {"stories": len(a.sentences), "answers": len(a.answers)}}}
    (tmp_path / "cal.json").write_text(json.dumps({**meta, "cost_usd": {a.model: 0.1 * n}}))
    rows_s = {r["item_id"]: r for r in STORY_ITEMS}
    back = sj.load_run(path, a.model, rows_s, {})
    assert back.sentences == a.sentences and back.answers == {} and set(back.claims) == set(a.sentences)
    assert abs(back.cost_usd - 0.1 * len(a.sentences)) < 1e-9
    b = await sj.run_judge_model(_judge(False), "google/b", stories, {})
    cal = sj.inter_judge(back, b)
    rep = sj.report_calibration([back, b], cal, sj.recommend_calibration(cal, [back, b]), "x.md")
    assert "T3 answer judge (`judge.qa`): not judged in this run" in rep and "`x.md`" in rep
