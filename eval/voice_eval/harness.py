"""Drive the app's `VoiceSession` in process for T3 and T4 (no Postgres, no WebSocket).

- `Context`: a fixed brief, its source packs, stored set, story notes and the listener's memory, as
  committed under `eval/voice_eval/data/contexts/<brief_id>/` (taken from Kate's session exports).
- `RecordingModel`: wraps the voice model; records every model round (tool calls asked for, tokens,
  cost) and can hide tools from the model (the T3 baseline hides `get_story`).
- `RecordingSession`: the real `VoiceSession`, also logging each tool it runs with its arguments and
  the text the model got back (quick_search results, get_story notes, bookmark/interest results).
- `CachedSearch`: the live search tool behind a per-question cache shared by both T3 arms, so they see
  the same results for the same query; a call the session times out still completes and is cached.
- `Recorder`: every server message, timestamped, plus markers for what the script did.

Adapted from `eval/runner/real.py` on `claude/determined-mendel-wh00ev` (transport, MemorySessionStore,
tool-logging subclass), without depending on that branch.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.agents.newsroom.note_store import InMemoryNoteStore
from app.agents.voice.session import VoiceConfig, VoiceSession
from app.agents.voice.store import MemorySessionStore
from app.config import loader
from app.contracts.brief import BriefScript, SourcePack
from app.contracts.common import TokenBudget, TraceCtx
from app.contracts.llm import ChatRequest, ChatResponse, ModelClient, StreamEvent
from app.contracts.memory import Interest
from app.contracts.notes import StoryNote, UserStorySet
from app.contracts.session import ClientHello, Control, Interrupt, Playback, Utterance
from app.contracts.tools import SearchResult, Tool, ToolContext, ToolResult
from app.tools.untrusted import CoreToolResult

DATA = Path(__file__).resolve().parent / "data"
CONTEXTS = DATA / "contexts"


# ---- fixed context ---------------------------------------------------------------------------------


@dataclass
class Context:
    brief_id: str
    brief: BriefScript
    packs: list[SourcePack]
    story_set: UserStorySet | None
    notes: list[StoryNote]
    interests: list[Interest]
    open_questions: str = ""

    @property
    def sids(self) -> list[str]:
        return [s.sid for s in self.brief.sentences]


def load_context(brief_id: str, memory_id: str, root: Path = CONTEXTS) -> Context:
    d = root / brief_id
    brief = BriefScript.model_validate(json.loads((d / "brief.json").read_text())["script"])
    packs = [SourcePack.model_validate(p) for p in json.loads((d / "source_packs.json").read_text())]
    raw_set = json.loads((d / "stored_set.json").read_text())
    notes_raw = json.loads((d / "story_notes.json").read_text())
    mem = json.loads((d / "memory" / f"{memory_id}.json").read_text())
    oq = [q["question"] for q in mem.get("open_questions", []) if q.get("status") in ("open", "researching")]
    return Context(
        brief_id=brief_id,
        brief=brief,
        packs=packs,
        story_set=UserStorySet.model_validate(raw_set) if raw_set else None,
        notes=[StoryNote.model_validate(v) for v in notes_raw.values()],
        interests=[Interest.model_validate(i) for i in mem.get("interests", [])],
        open_questions="; ".join(oq[:5]),
    )


# ---- model ----------------------------------------------------------------------------------------


class RecordingModel:
    """A `ModelClient` around the voice model that records each round and can hide tools."""

    def __init__(
        self, inner: ModelClient, *, hide_tools: Iterable[str] = (), recorder: Recorder | None = None
    ):
        self.inner = inner
        self.hide_tools = frozenset(hide_tools)
        self.rounds: list[dict[str, Any]] = []
        self.requests: list[ChatRequest] = []
        self.recorder = recorder  # T4: each request is also a marker in the event log

    def _filter(self, req: ChatRequest) -> ChatRequest:
        if self.hide_tools and req.tools:
            req = req.model_copy(update={"tools": [t for t in req.tools if t.name not in self.hide_tools]})
        if self.recorder is not None:
            last = req.messages[-1]
            self.recorder.mark(
                "model_request",
                last_role=last.role,
                last_content=last.content[-1500:],
                tools=[t.name for t in req.tools or []],
            )
        return req

    def _note(self, resp: ChatResponse | None, error: str | None = None) -> None:
        u = resp.usage if resp else None
        self.rounds.append(
            {
                "model": resp.model if resp else None,
                "tool_calls": [
                    {"name": c.name, "args": c.arguments} for c in (resp.tool_calls if resp else [])
                ],
                "tokens_in": u.tokens_in if u else 0,
                "tokens_out": u.tokens_out if u else 0,
                "tokens_cached": u.tokens_cached if u else 0,
                "cost_usd": (u.cost_usd or 0.0) if u else 0.0,
                "latency_ms": resp.latency_ms if resp else 0,
                "error": error,
            }
        )

    async def chat(self, req: ChatRequest) -> ChatResponse:
        req = self._filter(req)
        self.requests.append(req)
        resp = await self.inner.chat(req)
        self._note(resp)
        return resp

    async def stream(self, req: ChatRequest) -> AsyncIterator[StreamEvent]:
        req = self._filter(req)
        self.requests.append(req)
        done = False
        async for ev in self.inner.stream(req):
            if ev.type == "done":
                done = True
                self._note(ev.response)
            elif ev.type == "error":
                done = True
                self._note(None, ev.error)
            yield ev
        if not done:  # fakes may end a stream without a done event
            self._note(None)

    @property
    def cost_usd(self) -> float:
        return sum(r["cost_usd"] for r in self.rounds)


# ---- session ----------------------------------------------------------------------------------------


class RecordingSession(VoiceSession):
    """`VoiceSession` that logs every tool it runs (name, arguments, the text the model got back).
    `tool_log` is cleared by the caller per turn."""

    tool_log: list[dict[str, Any]]
    recorder: Recorder | None = None  # T4: each tool run is also a marker in the event log

    def _log_tool(self, entry: dict[str, Any]) -> None:
        self.tool_log.append(entry)
        if self.recorder is not None:
            self.recorder.mark("tool", name=entry["name"], args=entry["args"], result=entry["result"][:300])

    async def _quick_search(self, query: str, budget: TokenBudget) -> str:
        t0 = time.time()
        out = await super()._quick_search(query, budget)
        self._log_tool(
            {
                "name": "quick_search",
                "args": {"query": query},
                "result": out,
                "ms": int((time.time() - t0) * 1000),
            }
        )
        return out

    async def _run_voice_tool(self, call, turn_id, nav):  # noqa: ANN001, ANN202
        out = await super()._run_voice_tool(call, turn_id, nav)
        self._log_tool({"name": call.name, "args": call.arguments, "result": out})
        return out


class Recorder:
    """The session's `send`: every server message with its time; `mark()` notes client steps."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.t0 = time.time()

    async def send(self, msg: Any) -> None:
        self.events.append({"t": round(time.time() - self.t0, 3), "dir": "server", "msg": msg.model_dump()})

    def mark(self, step: str, **data: Any) -> int:
        self.events.append({"t": round(time.time() - self.t0, 3), "dir": "client", "step": step, **data})
        return len(self.events) - 1

    def server(self, since: int = 0, type_: str | None = None) -> list[dict[str, Any]]:
        out = [e["msg"] for e in self.events[since:] if e["dir"] == "server"]
        return [m for m in out if type_ is None or m.get("type") == type_]


def make_session(
    ctx: Context,
    *,
    model: ModelClient,
    tools: dict[str, Tool],
    recorder: Recorder,
    with_sources: bool = True,
    config: VoiceConfig | None = None,
    session_id: str = "eval-session",
    run_id: str = "voice-eval",
) -> tuple[RecordingSession, MemorySessionStore]:
    """A text-mode session over `ctx`. `with_sources=False` (T3 baseline): no source packs, no stored
    set and no story notes; the brief, memory and open questions are the same."""
    store = MemorySessionStore(session_id)
    store.interests = list(ctx.interests)

    def tool_ctx(budget: TokenBudget) -> ToolContext:
        return ToolContext(
            mode="live", now=datetime.now(UTC), run_id=run_id, budget=budget, trace=TraceCtx(run_id=run_id)
        )

    cfg = config or VoiceConfig.from_agent_config(loader.agent(), idle_end_s=0)
    session = RecordingSession(
        session_id=session_id,
        user_id=None,
        brief=ctx.brief,
        packs=ctx.packs if with_sources else [],
        model=model,
        tools=tools,
        store=store,
        send=recorder.send,
        tool_ctx=tool_ctx,
        config=cfg,
        run_id=run_id,
        open_questions=ctx.open_questions,
        story_set=ctx.story_set if with_sources else None,
        note_store=InMemoryNoteStore(ctx.notes) if with_sources else None,
        interests=list(ctx.interests),
    )
    session.tool_log = []
    return session, store


async def settle(session: VoiceSession, *, include_resume: bool = False, timeout_s: float = 120.0) -> None:
    """Wait for the running turn (and, optionally, a pending auto-resume) to finish."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        tasks = [session._turn_task] + ([session._resume_task] if include_resume else [])
        live = [t for t in tasks if t and not t.done()]
        if not live:
            return
        await asyncio.wait(live, timeout=1)
    raise TimeoutError("voice turn did not finish")


async def open_text_session(session: VoiceSession, recorder: Recorder) -> None:
    recorder.mark("hello")
    await session.handle(ClientHello(session_id=session.session_id, client={"mode": "text"}))


async def play(session: VoiceSession, recorder: Recorder) -> None:
    recorder.mark("play")
    await session.handle(Control(action="play"))


async def interrupt(session: VoiceSession, recorder: Recorder, sid: str, offset_ms: int = 800) -> None:
    recorder.mark("interrupt", segment_id=sid, offset_ms=offset_ms)
    await session.handle(Interrupt(segment_id=sid, offset_ms=offset_ms))


async def finish_brief(session: VoiceSession, recorder: Recorder) -> None:
    sid = session._sids[-1]
    recorder.mark("brief_completed", segment_id=sid)
    await session.handle(Playback(segment_id=sid, offset_ms=0, completed=True))


async def say(session: VoiceSession, recorder: Recorder, text: str) -> int:
    """Send an utterance and wait for its turn; returns the event index before it."""
    i = recorder.mark("say", text=text)
    await session.handle(Utterance(text=text, stt="sim", end_of_speech_ts=time.time()))
    await settle(session)
    return i


def answer_lines(recorder: Recorder, since: int, brief_sids: Iterable[str]) -> list[dict[str, Any]]:
    """Agent transcript lines after `since` that are answer sentences (not brief sentences)."""
    sids = set(brief_sids)
    return [
        m for m in recorder.server(since, "transcript") if m["role"] == "agent" and m["turn_id"] not in sids
    ]


# ---- search with a shared cache ---------------------------------------------------------------------


def _norm_query(q: str) -> str:
    return " ".join(q.lower().split())


class SearchCache:
    """(question id, normalised query) -> the search tool's result, kept in a JSONL file."""

    def __init__(self, path: Path | None = None):
        self.path = path
        self.entries: dict[str, dict[str, Any]] = {}
        self.inflight: dict[str, asyncio.Task[ToolResult]] = {}
        self.live_calls = 0
        if path and path.exists():
            for line in path.read_text().splitlines():
                if line.strip():
                    e = json.loads(line)
                    self.entries[e["key"]] = e

    @staticmethod
    def key(scope: str, query: str) -> str:
        return f"{scope}\x1f{_norm_query(query)}"

    def get(self, key: str) -> ToolResult | None:
        e = self.entries.get(key)
        if e is None:
            return None
        r = e["result"]
        data = SearchResult.model_validate(r["data"]) if r.get("data") is not None else None
        return CoreToolResult(tool=r["tool"], ok=r["ok"], error=r.get("error"), data=data)

    def put(self, key: str, scope: str, query: str, result: ToolResult) -> None:
        e = {
            "key": key,
            "scope": scope,
            "query": query,
            "at": datetime.now(UTC).isoformat(),
            "result": result.model_dump(mode="json"),
        }
        self.entries[key] = e
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a") as f:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")


class CachedSearch:
    """The `search` tool for one question: cache first, else the live tool (result cached if ok)."""

    name = "search"

    def __init__(self, inner: Tool, cache: SearchCache, scope: str):
        self.inner = inner
        self.spec = inner.spec
        self.cache = cache
        self.scope = scope
        self.hits = 0

    async def __call__(self, ctx: ToolContext, **kwargs: Any) -> ToolResult:
        query = str(kwargs.get("query", ""))
        key = SearchCache.key(self.scope, query)
        cached = self.cache.get(key)
        if cached is not None:
            self.hits += 1
            return cached
        task = self.cache.inflight.get(key)
        if task is None:
            task = asyncio.create_task(self._live(ctx, key, query, kwargs))
            self.cache.inflight[key] = task
        # shield: when the session's own timeout cancels this call, the search still finishes and is
        # cached, so the other arm sees the same results for the same query
        return await asyncio.shield(task)

    async def _live(self, ctx: ToolContext, key: str, query: str, kwargs: dict[str, Any]) -> ToolResult:
        try:
            self.cache.live_calls += 1
            r = await self.inner(ctx, **kwargs)
            if r.ok:
                self.cache.put(key, self.scope, query, r)
            return r
        finally:
            self.cache.inflight.pop(key, None)


def live_client(ledger_path: Path) -> Any:
    """The production model router (OpenRouter), with its JSONL ledger at `ledger_path`."""
    from app.llm.factory import get_client

    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    c = get_client(ledger_path=str(ledger_path))
    if c is None:
        raise SystemExit("OPENROUTER_API_KEY not set")
    return c


def live_search() -> Tool:
    from app.tools import build_tools

    return build_tools()["search"]


@dataclass
class Spend:
    """Running spend for a run, with a hard stop."""

    cap_usd: float
    spent: float = 0.0
    parts: dict[str, float] = field(default_factory=dict)

    def add(self, part: str, usd: float) -> None:
        self.spent += usd
        self.parts[part] = self.parts.get(part, 0.0) + usd

    def check(self) -> None:
        if self.spent >= self.cap_usd:
            raise SpendCapReached(f"spend ${self.spent:.3f} reached the cap ${self.cap_usd:.2f}")


class SpendCapReached(RuntimeError):
    pass
