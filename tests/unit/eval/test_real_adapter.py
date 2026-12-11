"""The real-agent adapter's plumbing (eval/runner/real.py, replay_tools.py) with fake models; no network."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.agents.voice.fake_model import ScriptedModel
from app.config import loader
from app.contracts.common import TokenBudget, TraceCtx
from app.contracts.memory import Interest, MemorySnapshot
from app.contracts.sources import SearchHit
from app.contracts.tools import SearchResult, ToolContext, ToolResult, ToolSpec
from eval.runner.fakes import scripted_sim_client
from eval.runner.interfaces import DailyBrief, RunContext, SimClock
from eval.runner.real import RealAgent, UserState
from eval.runner.replay_tools import ReplayLog, replay_tools
from eval.sim.profile import load_profile
from eval.sim.simulator import Simulator
from tests.unit.platform.voice_fixtures import BRIEF, PACKS

NOW = datetime(2026, 11, 20, 14, tzinfo=UTC)


class FakeSearch:
    name = "search"
    spec = ToolSpec(name="search", description="", parameters={})

    def __init__(self) -> None:
        self.kwargs: list[dict] = []

    async def __call__(self, ctx: ToolContext, **kwargs) -> ToolResult:  # noqa: ANN003
        self.kwargs.append(kwargs)
        hits = [
            SearchHit(
                doc_id="a", url="https://a.example/1", title="before", published_at=NOW - timedelta(hours=3)
            ),
            SearchHit(
                doc_id="b", url="https://b.example/1", title="after", published_at=NOW + timedelta(days=2)
            ),
            SearchHit(doc_id="c", url="https://c.example/1", title="undated"),
        ]
        return ToolResult(tool="search", ok=True, data=SearchResult(hits=hits))


def _ctx(now: datetime = NOW) -> ToolContext:
    return ToolContext(mode="live", now=now, budget=TokenBudget(input_tokens=0, searches=5), trace=TraceCtx())


async def test_search_capped_at_simulated_time():
    log = ReplayLog()
    inner = FakeSearch()
    tools = replay_tools({"search": inner}, log)
    res = await tools["search"](_ctx(), query="x", until=NOW + timedelta(days=5))
    assert inner.kwargs[0]["until"] == NOW
    assert [h.title for h in res.data.hits] == ["before"]
    assert log.summary()["hits_dropped_later"] == 1
    assert log.summary()["hits_dropped_undated"] == 1
    assert log.calls == ["search"]


async def test_search_keeps_an_earlier_until():
    inner = FakeSearch()
    tools = replay_tools({"search": inner}, ReplayLog())
    early = NOW - timedelta(days=1)
    await tools["search"](_ctx(), query="x", until=early)
    assert inner.kwargs[0]["until"] == early


def _run_ctx(experiment: str) -> RunContext:
    return RunContext(
        run_id="t-real",
        experiment=loader.experiment(experiment),
        seed=1,
        clock=SimClock(NOW),
        cache_namespace="t-real",
        digests_run_id="t-digests",
    )


async def test_session_and_memory_update_in_process(tmp_path):
    model = ScriptedModel(["Acme raised forty million dollars [p:p2]."] * 6)
    agent = RealAgent(model, tools={}, runs_dir=tmp_path, notes=False)
    ctx = _run_ctx("b2_static")  # static memory: memory_update makes no model call
    user_id = "t-real:sim_t01"
    interest = Interest(
        id="i1", label="batteries", subtopic="other", weight=0.5, confidence=0.5, source="onboarding"
    )
    agent.users[user_id] = UserState(
        user_id=user_id,
        profile_id="sim_t01",
        memory=MemorySnapshot(user_id=user_id, as_of=NOW.date(), interests=[interest], delivery=[]),
    )
    daily = DailyBrief(brief=BRIEF, packs=PACKS)
    session_id, transport = await agent.open_session(user_id, daily, ctx)

    profile = load_profile(Path("eval/sim/profiles/panel_v1/sim_t01.yaml"))
    sim = Simulator(profile, scripted_sim_client(seed=0), day=0, seed=1, run_id="t-real", cache_namespace="t")
    log = await sim.run_session(BRIEF, transport, session_id)
    assert log.end_reason in ("natural", "cut_short")

    turns = await agent.session_turns(session_id, ctx)
    n_user = sum(1 for t in log.turns if t.actor == "user")
    assert len(turns) == n_user
    for t in turns:
        assert set(t) >= {"turn_id", "tools", "ttft_ms", "citations"}

    snap = await agent.memory_update(user_id, session_id, ctx)
    assert snap.user_id == user_id
    assert [s.story_ref for s in agent.users[user_id].history] == [s.story_ref for s in BRIEF.stories]


def test_compare_arms_on_fake_runs(tmp_path):
    import asyncio as _a

    from eval.analysis.compare_arms import compare, run_units
    from eval.runner.fakes import FakeAgent
    from eval.runner.manifest import RunManifest
    from eval.runner.runner import run_manifest
    from eval.sim.profile import load_panel

    for arm in ("full", "b1_importance_only"):
        m = RunManifest(
            run_id=f"f-{arm}",
            experiment=arm,
            seed=1,
            window={"start": "2026-11-21", "days": 2, "slice": "test"},
            users=["sim_t01", "sim_kate"],
            panel_split="all",
            concurrency=1,
            brief_time_utc="15:00",
        )
        asyncio_run = _a.run
        asyncio_run(run_manifest(m, FakeAgent(), scripted_sim_client(), tmp_path))
    profiles = {p.id: p for p in load_panel()}
    units = {r: run_units(r, profiles, runs_dir=tmp_path) for r in ("f-full", "f-b1_importance_only")}
    md = compare(["f-full", "f-b1_importance_only"], "f-full", units, n_resamples=200)
    assert "Relevance to hidden interests" in md and "`f-b1_importance_only`" in md

    # human check: Kate's tiers matched to brief stories (here by headline; one Top, one Skip)
    from datetime import date

    from eval.graders.selection import TierItem
    from eval.runner.traces import load_day_records

    recs = load_day_records(tmp_path, "f-full")
    first = next(r for (pid, _), r in sorted(recs.items()) if pid == "sim_kate" and r.brief.stories)
    st = first.brief.stories[0]
    kate = [
        TierItem(item_id="a", day=first.day, headline=st.headline, urls=[], tier="top"),
        TierItem(
            item_id="b", day=date(2026, 11, 22), headline="Nothing like it at all", urls=[], tier="worth"
        ),
        TierItem(item_id="c", day=first.day, headline=st.headline, urls=[], tier="skip"),
    ]
    u = run_units("f-full", profiles, runs_dir=tmp_path, kate_items=kate)
    assert u["kate_top_recall"][("sim_kate", "all")] == 1.0
    assert u["kate_top_worth_recall"][("sim_kate", "all")] == 0.5
    md = compare(["f-full"], "f-full", {"f-full": u}, n_resamples=50)
    assert "Human check: recall of Kate's Top stories" in md


async def test_search_cache_shared_across_agents(tmp_path):
    path = tmp_path / "search_cache.jsonl"
    inner = FakeSearch()
    a = replay_tools({"search": inner}, ReplayLog(), search_cache=path)
    await a["search"](_ctx(), query="Acme  battery", since=NOW - timedelta(days=1))
    log_b = ReplayLog()
    b = replay_tools({"search": inner}, log_b, search_cache=path)  # a second arm, new process
    res = await b["search"](_ctx(), query="acme battery", since=NOW - timedelta(days=1))
    assert len(inner.kwargs) == 1 and log_b.cache_hits == 1
    assert [h.title for h in res.data.hits] == ["before"]  # cached after the date cap


def _hold_sim_client(followup: str):  # noqa: ANN202
    """sim.user: interrupt the first story once with a question; when the agent's answer holds the
    brief (`reply` allowed), do `followup` ("let_play" or "reply"); otherwise let the brief play."""
    import re

    from eval.runner.fakes import FakeModelClient

    state = {"asked": False}

    def user(req):  # noqa: ANN001, ANN202
        prompt = req.messages[-1].content
        allowed = [a.strip() for a in re.search(r"Allowed actions now: (.*)", prompt).group(1).split(",")]
        if "reply" in allowed:
            return {"action": followup, "text": "Yes, please." if followup == "reply" else ""}
        if "interrupt" in allowed and not state["asked"]:
            state["asked"] = True
            return {"action": "interrupt", "text": "Who led the round?"}
        return {"action": "let_play" if "let_play" in allowed else "end", "text": ""}

    def rate(req):  # noqa: ANN001, ANN202
        return {"ratings": []}

    return FakeModelClient({"sim.user": user, "sim.rate": rate})


async def _held_session(tmp_path, followup: str, answers: list[str]):  # noqa: ANN001, ANN202
    from eval.sim.profile import TimeBudget

    model = ScriptedModel(answers)
    agent = RealAgent(model, tools={}, runs_dir=tmp_path, notes=False)
    ctx = _run_ctx("b2_static")
    user_id = "t-real:sim_t01"
    agent.users[user_id] = UserState(
        user_id=user_id,
        profile_id="sim_t01",
        memory=MemorySnapshot(user_id=user_id, as_of=NOW.date(), interests=[], delivery=[]),
    )
    session_id, transport = await agent.open_session(user_id, DailyBrief(brief=BRIEF, packs=PACKS), ctx)
    profile = load_profile(Path("eval/sim/profiles/panel_v1/sim_t01.yaml"))
    behavior = profile.behavior.model_copy(
        update={"time_budget_s": TimeBudget(dist="fixed", fixed_s=900), "followup_rate": 1.0, "noise": 0.0}
    )
    profile = profile.model_copy(update={"behavior": behavior})
    sim = Simulator(profile, _hold_sim_client(followup), day=0, seed=1, run_id="t-real", cache_namespace="t")
    log = await sim.run_session(BRIEF, transport, session_id)
    return agent, ctx, session_id, log


async def test_held_brief_resumed_by_go_on(tmp_path):
    """The agent's answer ends with a question: the session holds the brief (VO-11); the simulator
    says "Go on." (no model call, no agent turn) and the brief carries on to the end."""
    agent, ctx, session_id, log = await _held_session(
        tmp_path, "let_play", ["Acme's round was led by Foo Capital [p:p2]. Want me to look for more?"]
    )
    assert log.held_by_agent_question == 1 and log.voice_resumes == 1
    assert log.brief_completed
    turns = await agent.session_turns(session_id, ctx)
    assert len(turns) == sum(1 for t in log.turns if t.actor == "user") == 1


async def test_held_brief_answered_with_reply(tmp_path):
    agent, ctx, session_id, log = await _held_session(
        tmp_path,
        "reply",
        [
            "Acme's round was led by Foo Capital [p:p2]. Want me to look for more?",
            "Nothing more on that today.",
        ],
    )
    actions = [t.action for t in log.turns if t.actor == "user"]
    assert actions[:2] == ["interrupt", "reply"]
    assert log.held_by_agent_question == 1 and log.voice_resumes == 0
    assert len(log.questions) == 1  # a reply is not a question of the listener's own
    turns = await agent.session_turns(session_id, ctx)
    assert len(turns) == len(actions)
