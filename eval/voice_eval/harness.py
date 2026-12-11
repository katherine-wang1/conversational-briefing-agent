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
- Agent feature detection (`agent_features`): the harness runs against main's voice agent and against
  Option A's (explicit dialogue state: an `offer` tool, yes/no resolved in code); `select_architecture`
  sets `voice.architecture` for a run (Option B's planner/speaker split) where the agent has it.
- `first_spoken_ms`: time from the listener's utterance to the first sentence spoken back (text mode);
  `spoken_latency` also gives the time to the first non-filler sentence (`is_filler`).
- `blocked_tools` (T3 baseline): tools the session refuses to run, whichever architecture asked for them
  (the agent has no session-level tool switch; Option B's planner has no tool list to hide them from).
- `offer_state`: the session's structured open offer (Option A/B `dialogue.open_offer`) after a turn.

Adapted from `eval/runner/real.py` on `claude/determined-mendel-wh00ev` (transport, MemorySessionStore,
tool-logging subclass), without depending on that branch.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import re
import statistics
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

    def _note(self, resp: ChatResponse | None, error: str | None = None, role: str | None = None) -> None:
        u = resp.usage if resp else None
        self.rounds.append(
            {
                "role": role,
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
        self._note(resp, role=req.role)
        return resp

    async def stream(self, req: ChatRequest) -> AsyncIterator[StreamEvent]:
        req = self._filter(req)
        self.requests.append(req)
        done = False
        async for ev in self.inner.stream(req):
            if ev.type == "done":
                done = True
                self._note(ev.response, role=req.role)
            elif ev.type == "error":
                done = True
                self._note(None, ev.error, role=req.role)
            yield ev
        if not done:  # fakes may end a stream without a done event (or the stream was cancelled)
            self._note(None, role=req.role)

    @property
    def cost_usd(self) -> float:
        return sum(r["cost_usd"] for r in self.rounds)

    def models_by_role(self) -> dict[str, str]:
        """The model each role's requests were actually served by (voice.turn; voice.plan, voice.speak)."""
        out: dict[str, str] = {}
        for r in self.rounds:
            if r.get("model") and r.get("role"):
                out.setdefault(str(r["role"]), str(r["model"]))
        return out


# ---- session ----------------------------------------------------------------------------------------


class RecordingSession(VoiceSession):
    """`VoiceSession` that logs every tool it runs (name, arguments, the text the model got back).
    `tool_log` is cleared by the caller per turn."""

    tool_log: list[dict[str, Any]]
    recorder: Recorder | None = None  # T4: each tool run is also a marker in the event log
    # T3 baseline: tools this session refuses (a tool error back to the model / planner), on either
    # architecture; each refused call is in `refused_calls`, not in `tool_log` (it ran nothing)
    blocked_tools: frozenset[str] = frozenset()
    refused_calls: list[dict[str, Any]]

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
        if call.name in self.blocked_tools:
            out = f"<tool_error>{call.name} is not available in this session</tool_error>"
            self.refused_calls.append({"name": call.name, "args": call.arguments, "result": out})
            if self.recorder is not None:
                self.recorder.mark("tool_refused", name=call.name, args=call.arguments)
            return out
        out = await super()._run_voice_tool(call, turn_id, nav)
        self._log_tool({"name": call.name, "args": call.arguments, "result": out})
        return out

    async def debug_event(self, kind: str, text: str, **data: Any) -> None:
        # Option A runs `offer` inside the turn (not through _run_voice_tool) and resolves a bare yes / no
        # to an open offer in code; both are seen here, through the session's own live-log events. On
        # main's agent neither event exists and nothing is logged.
        dialogue = getattr(self, "dialogue", None)
        if dialogue is not None and kind == "info":
            if "reply" in data:  # '"yes" = accept to quick_search(...)': before the offer is cleared
                self._log_offer_event(
                    {
                        "name": "offer_reply",
                        "args": {
                            "reply": data["reply"],
                            "offer": _offer_dict(dialogue.open_offer),
                            "question": getattr(dialogue, "open_question", None),
                        },
                        "result": text,
                    }
                )
            elif "offer" in data and getattr(dialogue, "open_offer", None) is not None:  # offer open
                self._log_offer_event(
                    {"name": "offer", "args": _offer_dict(dialogue.open_offer), "result": "offer open"}
                )
        await super().debug_event(kind, text, **data)

    def _log_offer_event(self, entry: dict[str, Any]) -> None:
        """Offers and resolved replies go in the turn's tool log; in the T4 event log they are their
        own markers (`offer`, `offer_reply`), so assertions on the tools a turn ran are unchanged."""
        self.tool_log.append(entry)
        if self.recorder is not None:
            self.recorder.mark(entry["name"], args=entry["args"])


def _offer_dict(offer: Any) -> dict[str, Any] | None:
    if offer is None:
        return None
    return {"action": offer.action, "ask": offer.ask, **dict(offer.args or {})}


def offer_state(session: Any) -> dict[str, Any]:
    """The session's structured offer state after a turn: `available` (the agent has `dialogue`, Option
    A / B), `open_offer` ({action, ask, args} or None) and the open fallback question. Main's agent has
    no such state: `available` is False and offer checks fall back to the answer's words."""
    d = getattr(session, "dialogue", None)
    if d is None or not hasattr(d, "open_offer"):
        return {"available": False, "open_offer": None, "open_question": None}
    o = d.open_offer
    return {
        "available": True,
        "open_offer": None
        if o is None
        else {"action": o.action, "ask": o.ask, "args": dict(getattr(o, "args", None) or {})},
        "open_question": getattr(d, "open_question", None),
    }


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


# Filler: a sentence that only acknowledges or stalls. Rule: at most FILLER_MAX_WORDS words, and every
# comma/dash-separated part is one of FILLER_PHRASES (case and punctuation ignored), or the sentence is the
# session's configured filler (VoiceConfig.filler, "Let me check."). "Sure, let me check." is filler;
# "Sure, Anthropic raised $5 billion." is not (a part is not a filler phrase).
FILLER_MAX_WORDS = 6
FILLER_PHRASES = frozenset(
    {
        "sure", "okay", "ok", "alright", "all right", "right", "yes", "yeah", "yep", "of course",
        "certainly", "absolutely", "got it", "good question", "great question", "hmm", "um", "so", "well",
        "let me check", "let me see", "let me look", "let me look that up", "let me look it up",
        "let me look into that", "let me look into it", "let me find out", "let me find that",
        "let me check that", "let me check on that", "let me search", "let me search for that",
        "one moment", "one sec", "one second", "just a moment", "just a sec", "just a second",
        "give me a moment", "give me a sec", "give me a second", "checking", "looking that up",
        "looking into it", "looking into that", "on it", "bear with me", "hang on", "hold on",
        "i'll check", "i'll look", "i'll look that up", "i'll check that", "let's see",
    }
)  # fmt: skip


def is_filler(sentence: str, configured: str | None = None) -> bool:
    """True for a short acknowledgement or stall ("Sure.", "Let me check.", "Okay, one moment.")."""
    norm = " ".join(re.sub(r"[^\w'\s,;:\u2014-]", " ", sentence.lower()).split())
    if configured and norm == " ".join(re.sub(r"[^\w'\s]", " ", configured.lower()).split()):
        return True
    if not norm or len(re.findall(r"[\w']+", norm)) > FILLER_MAX_WORDS:
        return False
    parts = [p.strip() for p in re.split(r"[,;:\u2014]|\s-\s", norm) if p.strip()]
    return bool(parts) and all(p in FILLER_PHRASES for p in parts)


def spoken_latency(
    recorder: Recorder,
    since: int,
    brief_sids: Iterable[str],
    until: int | None = None,
    filler: str | None = None,
) -> dict[str, int | None]:
    """Milliseconds from the client marker at `since` (the listener's utterance) to the first agent
    sentence that is not a brief sentence (`first_sentence_ms`: filler included, it is the first thing
    heard) and to the first such sentence that is not filler (`first_content_ms`, `is_filler`). None when
    nothing (no non-filler sentence) was said before `until`."""
    sids = set(brief_sids)
    t0 = recorder.events[since]["t"]
    first = content = None
    for e in recorder.events[since + 1 : until]:
        m = e.get("msg") if e["dir"] == "server" else None
        if m and m.get("type") == "transcript" and m.get("role") == "agent" and m.get("turn_id") not in sids:
            ms = int(round((e["t"] - t0) * 1000))
            if first is None:
                first = ms
            if not is_filler(str(m.get("text") or ""), filler):
                content = ms
                break
    return {"first_sentence_ms": first, "first_content_ms": content}


def first_spoken_ms(
    recorder: Recorder, since: int, brief_sids: Iterable[str], until: int | None = None
) -> int | None:
    """Milliseconds to the first spoken sentence, filler included (see `spoken_latency`)."""
    return spoken_latency(recorder, since, brief_sids, until)["first_sentence_ms"]


def pct(xs: Iterable[Any], q: float) -> int | None:
    """The q-quantile (nearest rank) of the non-None values; q=0.5 is the median."""
    vals = sorted(x for x in xs if x is not None)
    if not vals:
        return None
    if q == 0.5:
        return int(statistics.median(vals))
    return int(vals[min(len(vals) - 1, int(q * len(vals)))])


# ---- agent features and architecture ------------------------------------------------------------------

ARCHITECTURES = ("single", "planner_speaker")
ARCHITECTURE_ENV = "VOICE_EVAL_ARCHITECTURE"
AGENT_ARCHITECTURE_ENV = "VOICE_ARCHITECTURE"  # the agent's own override (VoiceConfig.from_agent_config)
VOICE_ROLES = ("voice.turn", "voice.plan", "voice.speak")


def agent_features() -> dict[str, bool]:
    """What the voice agent under test has (main vs Option A vs Option B), detected from its code."""
    from app.agents.voice.tools import VOICE_TOOLS

    names = {t.name for t in VOICE_TOOLS}
    return {
        "offer_tool": "offer" in names,  # Option A: offers are state, yes/no resolved in code
        "update_interests": "update_interests" in names,
        "architecture_setting": supports_architecture(),
    }


def _config_fields(cls: Any) -> set[str]:
    if dataclasses.is_dataclass(cls):
        return {f.name for f in dataclasses.fields(cls)}
    return set(getattr(cls, "model_fields", {}) or {})


def supports_architecture() -> bool:
    """The agent has a `voice.architecture` setting (config/agent.yaml or a VoiceConfig field)."""
    return "architecture" in (loader.agent().get("voice") or {}) or "architecture" in _config_fields(
        VoiceConfig
    )


def select_architecture(requested: str | None = None) -> str:
    """Set the voice architecture for this run and return it. Order: `--voice-architecture`, else
    $VOICE_EVAL_ARCHITECTURE, else the agent's own $VOICE_ARCHITECTURE, else config/agent.yaml. The choice
    is written where the agent reads it: $VOICE_ARCHITECTURE (which the agent's VoiceConfig prefers) and
    the cached `voice.architecture` config value. An agent without the setting only runs `single`:
    asking it for another is an error, not a silent fallback."""
    req = requested or os.environ.get(ARCHITECTURE_ENV) or os.environ.get(AGENT_ARCHITECTURE_ENV) or None
    if req is not None and req not in ARCHITECTURES:
        raise SystemExit(f"voice architecture must be one of {ARCHITECTURES}, got {req!r}")
    if not supports_architecture():
        if req in (None, "single"):
            return "single"
        raise SystemExit(
            f"voice architecture {req!r} requested, but this agent has no voice.architecture setting"
            " (config/agent.yaml voice.architecture / VoiceConfig.architecture): it only runs 'single'."
            " Run on a branch that has the planner/speaker split."
        )
    voice = loader.agent().setdefault("voice", {})  # the cached config dict: the app reads the same one
    arch = str(req or voice.get("architecture") or "single")
    voice["architecture"] = arch
    os.environ[AGENT_ARCHITECTURE_ENV] = arch
    return arch


def role_models() -> dict[str, str]:
    """The configured model of each voice role the agent has (config/models.yaml; TBD -> dev_default)."""
    m = loader.models()
    return {r: m.for_role(r).model for r in VOICE_ROLES if r in (getattr(m, "roles", None) or {})}


def voice_config(**overrides: Any) -> VoiceConfig:
    """The app's VoiceConfig from config/agent.yaml (with the selected architecture) plus overrides."""
    cfg = VoiceConfig.from_agent_config(loader.agent(), **overrides)
    want = (
        os.environ.get(AGENT_ARCHITECTURE_ENV) or (loader.agent().get("voice") or {}).get("architecture")
        if supports_architecture()
        else None
    )
    if want and hasattr(cfg, "architecture") and cfg.architecture != want:
        cfg = (
            dataclasses.replace(cfg, architecture=want)
            if dataclasses.is_dataclass(cfg)
            else cfg.model_copy(update={"architecture": want})
        )
    return cfg


def config_architecture(cfg: Any) -> str:
    """The architecture a session with this config runs."""
    return str(
        getattr(cfg, "architecture", None)
        or (loader.agent().get("voice") or {}).get("architecture")
        or "single"
    )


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
    blocked_tools: Iterable[str] = (),
) -> tuple[RecordingSession, MemorySessionStore]:
    """A text-mode session over `ctx`. `with_sources=False` (T3 baseline): no source packs, no stored
    set and no story notes; the brief, memory and open questions are the same. `blocked_tools`: tools
    the session refuses to run (a tool error), whichever model or planner asked for them."""
    store = MemorySessionStore(session_id)
    store.interests = list(ctx.interests)

    def tool_ctx(budget: TokenBudget) -> ToolContext:
        return ToolContext(
            mode="live", now=datetime.now(UTC), run_id=run_id, budget=budget, trace=TraceCtx(run_id=run_id)
        )

    cfg = config or voice_config(idle_end_s=0)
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
    session.refused_calls = []
    session.blocked_tools = frozenset(blocked_tools)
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
