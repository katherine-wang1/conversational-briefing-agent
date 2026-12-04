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
