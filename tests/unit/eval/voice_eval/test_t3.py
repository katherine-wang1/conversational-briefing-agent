from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.agents.voice.fake_model import ScriptedModel, tool_call
from app.contracts.sources import SearchHit
from app.contracts.tools import SearchResult, ToolContext, ToolResult, ToolSpec
from app.tools.untrusted import CoreToolResult
from eval.runner.fakes import FakeModelClient
from eval.voice_eval import t3
from eval.voice_eval.harness import CachedSearch, SearchCache, load_context

COGNITION = "ai-3970de638ce6"


def _item(iid: str = "t3-030") -> dict[str, Any]:
    items = [json.loads(x) for x in t3.ITEMS.read_text().splitlines() if x.strip()]
    return next(i for i in items if i["id"] == iid)


class FakeSearch:
    name = "search"
    spec = ToolSpec(name="search", description="fake", parameters={"type": "object", "properties": {}})

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def __call__(self, ctx: ToolContext, **kw: Any) -> ToolResult:
        self.calls.append(kw["query"])
        hit = SearchHit(
            doc_id="d1",
            url="https://example.com/a",
            title="Cognition demo day",
            source="Example",
            snippet="Developers praised Devin's new agent command center.",
        )
        return CoreToolResult(tool="search", ok=True, data=SearchResult(hits=[hit]))


async def test_both_arms_on_the_same_fixed_context() -> None:
    item = _item()
    ctx = load_context(item["context_id"], item["memory_id"])
    cache = SearchCache()
    inner = FakeSearch()

    full_model = ScriptedModel(
        [
            tool_call("get_story", story_ref=COGNITION),
            "Bloomberg reports Cognition raised more than three billion dollars [p:note:ai-3970de638ce6:0].",
        ]
    )
    full = await t3.run_one(
        item,
        ctx,
        "voice_full",
        model=full_model,
        search=CachedSearch(inner, cache, item["id"]),
        cfg_overrides={},
    )
    base_model = ScriptedModel(
        [
            tool_call("quick_search", query="Cognition news"),
            "Developers praised its agent command center. I can search for more if you'd like.",
        ]
    )
    base = await t3.run_one(
        item,
        ctx,
        "voice_baseline",
        model=base_model,
        search=CachedSearch(inner, cache, item["id"]),
        cfg_overrides={},
    )

    # what each arm's model saw
    req_full, req_base = full_model.requests[0], base_model.requests[0]
    assert "CORPUS\n## story_id=" in req_full.messages[1].content
    assert "STORED STORIES" in req_full.messages[1].content
    assert "get_story" in [t.name for t in req_full.tools or []]
    assert "CORPUS: (empty)" in req_base.messages[1].content
    assert "STORED STORIES" not in req_base.messages[1].content
    assert "get_story" not in [t.name for t in req_base.tools or []]
    assert "quick_search" in [t.name for t in req_base.tools or []]
    # same brief, same history, same question, same position
    for req in (req_full, req_base):
        assert "BRIEF" in req.messages[1].content
        assert "Can you tell me more about the cognition story" in req.messages[-1].content
        assert "story_id=ai-3970de638ce6" in req.messages[-1].content  # POSITION: in the Cognition story
        assert any("Discovery Loop" in m.content for m in req.messages if m.role == "user")

    assert full["answer"].startswith("Bloomberg reports Cognition raised")
    assert [c["name"] for c in full["tool_calls"]] == ["get_story"]
    assert "fact:" in full["tool_calls"][0]["result"]  # the story note, from the committed notes
    assert full["sentences"][0]["citations"] == ["note:ai-3970de638ce6:0"]
    assert [c["name"] for c in base["tool_calls"]] == ["quick_search"]
    assert "Let me check." in base["answer"]  # the session's own filler before a search
    assert inner.calls == ["Cognition news"]
    # architecture and time to the first spoken sentence, per answer (A vs B tables)
    for row in (full, base):
        assert row["architecture"] == "single"
        assert isinstance(row["first_sentence_ms"], int) and row["first_sentence_ms"] >= 0


async def test_search_cache_is_shared_and_survives_a_timeout(tmp_path: Path) -> None:
    import asyncio

    cache = SearchCache(tmp_path / "c.jsonl")
    slow = FakeSearch()

    async def slow_call(ctx: ToolContext, **kw: Any) -> ToolResult:
        await asyncio.sleep(0.05)
        return await FakeSearch.__call__(slow, ctx, **kw)

    class Slow(FakeSearch):
        async def __call__(self, ctx: ToolContext, **kw: Any) -> ToolResult:
            return await slow_call(ctx, **kw)

    s1 = CachedSearch(Slow(), cache, "q1")
    try:
        await asyncio.wait_for(s1(None, query="Cognition  news"), 0.01)  # type: ignore[arg-type]
    except TimeoutError:
        pass
    await asyncio.sleep(0.1)  # the shielded search finished and was cached
    s2 = CachedSearch(FakeSearch(), cache, "q1")
    r = await s2(None, query="cognition news")  # type: ignore[arg-type]
    assert r.ok and s2.hits == 1 and s2.inner.calls == []  # type: ignore[attr-defined]
    assert "Devin" in r.as_untrusted_text()
    # persisted, and scoped per question
    again = SearchCache(tmp_path / "c.jsonl")
    assert again.get(SearchCache.key("q1", "COGNITION NEWS")) is not None
    assert again.get(SearchCache.key("q2", "cognition news")) is None


def test_evidence_per_arm() -> None:
    item = _item()
    ctx = load_context(item["context_id"], item["memory_id"])
    pid = ctx.packs[0].passages[0].passage_id
    row = {
        "arm": "voice_full",
        "sentences": [{"text": "x", "citations": [pid]}],
        "tool_calls": [
            {"name": "get_story", "result": "NOTE"},
            {"name": "bookmark_question", "result": "ok"},
        ],
    }
    ids = [i for i, _ in t3.evidence(row, ctx)]
    assert ids[0] == "brief" and pid in ids and "stored_stories" in ids
    assert (
        any(i.startswith("pack:") for i in ids) and "get_story:1" in ids and "bookmark_question:2" not in ids
    )
    assert "corpus" in [i for i, _ in t3.evidence(row, ctx, "full")]
    # the passages of the story the answer is about come in even when it cites nothing
    cog = next(p for p in ctx.packs if p.story_ref == COGNITION)
    about = {**row, "sentences": [], "answer": "Cognition raised money from Avenir and Founders Fund."}
    got = [i for i, _ in t3.evidence(about, ctx)]
    assert all(ps.passage_id in got for ps in cog.passages)
    assert t3.relevant_stories(ctx, "", "s027") == {COGNITION}
    base = {**row, "arm": "voice_baseline", "tool_calls": [{"name": "quick_search", "result": "HITS"}]}
    assert t3.evidence(base, ctx) == [("brief", t3.brief_text(ctx)), ("quick_search:1", "HITS")]
    with_hist = t3.evidence(base, ctx, history=[["user", "q"], ["agent", "Earlier answer."]])
    assert ("said_earlier_in_conversation", "Earlier answer.") in with_hist


def test_judge_question_carries_the_last_exchange() -> None:
    item = _item()
    q = t3.judge_question(item)
    assert q.endswith(item["question"]) and "Listener:" in q and "Assistant:" in q


async def test_grade_with_a_fake_judge(tmp_path: Path) -> None:
    item = _item()
    rows = [
        {
            "id": item["id"],
            "arm": "voice_full",
            "question": item["question"],
            "kind": "question",
            "answer": "Bloomberg reports Cognition raised more than three billion dollars.",
            "sentences": [],
            "tool_calls": [],
            "cost_usd": 0.01,
            "wall_ms": 1000,
        },
        {
            "id": item["id"],
            "arm": "voice_baseline",
            "question": item["question"],
            "kind": "question",
            "answer": "I don't have that. I can search for it if you'd like.",
            "sentences": [],
            "tool_calls": [],
            "cost_usd": 0.002,
            "wall_ms": 800,
        },
        {"id": "t3-031", "arm": "voice_full", "question": "q", "failed": "boom"},
    ]
    (tmp_path / "answers.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))

    def judge(req: Any) -> dict[str, str]:
        user = req.messages[-1].content
        assert "SUPPORTING PASSAGE(S)" in user and "[brief]" in user
        label = "abstained" if "I don't have that" in user else "correct_supported"
        return {"label": label, "rationale": "fake"}

    fake = FakeModelClient(default=judge)
    ok = [r for r in rows if "failed" not in r]
    for r in ok:
        r["checks"] = t3.check_answer(r["answer"], r["tool_calls"])
    await t3.judge_rows(ok, {item["id"]: item}, fake)
    assert [r["judge"]["label"] for r in ok] == ["correct_supported", "abstained"]
    s = t3.summarize(rows)
    assert s["voice_full"]["judge_correct_supported"] == 1 and s["voice_full"]["failed_runs"] == 1
    assert s["voice_baseline"]["deflected"] == 1 and s["voice_baseline"]["deflected_with_offer"] == 1
    assert s["voice_full"]["grounded_rate_of_answers"] == 1.0
    table = t3.summary_table(s)
    assert table.startswith("| metric | voice_baseline | voice_full |")
    assert "| architecture | single | single |" in table
    assert "| median_first_sentence_ms | None | None |" in table

    # the CLI without a judge: checks, CSV and summary only
    t3.main(["grade", "--run", str(tmp_path), "--no-judge"])
    assert (tmp_path / "results.csv").read_text().count("\n") == 3
    summ = json.loads((tmp_path / "summary.json").read_text())
    assert summ["arms"]["voice_baseline"]["offered_search_without_call"] == 1


def test_judge_must_not_be_anthropic(tmp_path: Path) -> None:
    import pytest

    with pytest.raises(SystemExit):
        t3.judge_client("anthropic/claude-sonnet-5.5", tmp_path / "l.jsonl")


async def test_baseline_refuses_get_story_at_the_session() -> None:
    # Option B's planner has no tool list to hide get_story from: the session itself refuses it
    item = _item()
    ctx = load_context(item["context_id"], item["memory_id"])
    model = ScriptedModel(
        [tool_call("get_story", story_ref=COGNITION), "Cognition showed an agent command center."]
    )
    row = await t3.run_one(
        item,
        ctx,
        "voice_baseline",
        model=model,
        search=CachedSearch(FakeSearch(), SearchCache(), item["id"]),
        cfg_overrides={},
    )
    assert [c["name"] for c in row["refused_calls"]] == ["get_story"]
    assert "not available" in row["refused_calls"][0]["result"]
    assert "get_story" not in [c["name"] for c in row["tool_calls"]]
    assert row["offer_state"]["available"] in (True, False)
    assert set(row) >= {"first_sentence_ms", "first_content_ms", "models_by_role"}


def test_mcnemar_exact() -> None:
    assert t3.mcnemar_exact(0, 0) == 1.0
    assert t3.mcnemar_exact(3, 3) == 1.0
    assert abs(t3.mcnemar_exact(0, 6) - 2 / 64) < 1e-12
    assert abs(t3.mcnemar_exact(1, 5) - 2 * 7 / 64) < 1e-12


def test_compare_two_graded_runs(tmp_path: Path) -> None:
    def row(iid: str, label: str, ms: int, arch: str) -> dict[str, Any]:
        return {
            "id": iid,
            "arm": "voice_full",
            "question": "q",
            "answer": "a",
            "tool_calls": [{"name": "quick_search"}],
            "refused_calls": [],
            "architecture": arch,
            "models_by_role": {"voice.turn": "m"}
            if arch == "single"
            else {"voice.plan": "p", "voice.speak": "s"},
            "first_sentence_ms": ms,
            "first_content_ms": ms + 100,
            "cost_usd": 0.01,
            "checks": t3.check_answer("Sure. It raised money.", []),
            "judge": {"label": label},
        }

    labels_a = ["correct_supported"] * 5 + ["unsupported"]
    labels_b = ["correct_supported"] * 2 + ["unsupported"] * 4
    for name, labels, arch in (("A", labels_a, "single"), ("B", labels_b, "planner_speaker")):
        d = tmp_path / name
        d.mkdir()
        rows = [row(f"t3-{i:03d}", lab, 1000 + i, arch) for i, lab in enumerate(labels)]
        (d / "graded.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        (d / "run_meta.json").write_text(json.dumps({"search_cache": str(tmp_path / "cache.jsonl")}))
        (d / "summary.json").write_text(json.dumps({"judge_model": "j"}))
    md, data = t3.compare_runs(tmp_path / "A", tmp_path / "B")
    assert data["paired"] == 6 and data["same_search_cache"]
    assert data["correct_supported"] == {"both": 2, "a_only": 3, "b_only": 0, "neither": 1}
    assert abs(data["mcnemar_exact_p"] - 0.25) < 1e-12
    assert "| correct_supported | 5 | 2 |" in md
    assert "| architecture | single | planner_speaker |" in md
    assert "| first non-filler ms, median / p90 |" in md
    t3.main(
        ["compare", "--a", str(tmp_path / "A"), "--b", str(tmp_path / "B"), "--out", str(tmp_path / "c.md")]
    )
    assert json.loads((tmp_path / "c.json").read_text())["paired"] == 6


def _plan(**kw: Any) -> str:
    d = {"intent": "question", "control": None, "actions": [], "offer": None, "answer": None, **kw}
    return json.dumps(d)


async def test_planner_speaker_baseline_refusal_and_offer_state(monkeypatch: Any) -> None:
    """Option B: the planner plans get_story (it has no tool list to hide it from): the baseline session
    refuses it; the open offer is read from the session's state; role models are recorded."""
    import pytest

    from app.agents.voice import fake_model
    from eval.voice_eval import harness

    if not harness.supports_architecture() or not hasattr(fake_model, "RoleScriptedModel"):
        pytest.skip("agent without the planner_speaker architecture")
    monkeypatch.setenv(harness.AGENT_ARCHITECTURE_ENV, "planner_speaker")
    item = _item()
    ctx = load_context(item["context_id"], item["memory_id"])
    offer = {
        "action": "quick_search",
        "ask": "Want me to look up the reactions?",
        "query": "Cognition reactions",
    }
    answer = {"story_id": COGNITION, "say": "what was shown", "cite": [], "length": "short"}
    model = fake_model.RoleScriptedModel(
        {
            "voice.plan": [
                _plan(
                    actions=[{"tool": "get_story", "args": {"story_ref": COGNITION}}],
                    offer=offer,
                    answer=answer,
                )
            ],
            "voice.speak": [
                "Cognition showed an agent command center.",
                "Cognition showed an agent command center.",
            ],
        }
    )
    search = CachedSearch(FakeSearch(), SearchCache(), item["id"])
    row = await t3.run_one(item, ctx, "voice_baseline", model=model, search=search, cfg_overrides={})
    assert row["architecture"] == "planner_speaker"
    assert [c["name"] for c in row["refused_calls"]] == ["get_story"]
    assert "get_story" not in [c["name"] for c in row["tool_calls"]]
    assert row["offer_state"]["available"]
    assert row["offer_state"]["open_offer"]["action"] == "quick_search"
    c = t3.check_answer(row["answer"], row["tool_calls"], row["offer_state"])
    assert c["offer_check"] == "state" and c["offered_via_state"] and not c["offered_search_without_call"]
    assert "voice.plan" in row["models_by_role"]
    full = await t3.run_one(
        item,
        ctx,
        "voice_full",
        model=fake_model.RoleScriptedModel(
            {
                "voice.plan": [
                    _plan(actions=[{"tool": "get_story", "args": {"story_ref": COGNITION}}], answer=answer)
                ],
                "voice.speak": ["x", "Bloomberg reports Cognition raised money."],
            }
        ),
        search=search,
        cfg_overrides={},
    )
    assert [c["name"] for c in full["tool_calls"]] == ["get_story"] and not full["refused_calls"]
