"""Tools for replaying a past day with live backends (EP-3, docs/eval-plan.md).

Rebuilt evaluation days use the live search and fetch backends, which see today's web. To limit
hindsight leakage:

- `search`: `until` is capped at the simulated time (`ctx.now`); hits published after it, or with no
  date, are dropped. Tavily honours `end_date` at day granularity, so the filter here is the exact cut.
- `fetch`: a page can't be fetched as it was on a past day. Every fetch is recorded with the page's
  `published_at` relative to the simulated time, so the report can say how often a fetched page is
  newer than the day being replayed.

`ReplayLog` keeps counts per tool and the fetch records; the runner writes it with the run.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.contracts.sources import SearchHit
from app.contracts.tools import SearchResult, ToolContext, ToolResult


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=UTC)


@dataclass
class ReplayLog:
    searches: int = 0
    cache_hits: int = 0
    hits_kept: int = 0
    hits_dropped_later: int = 0
    hits_dropped_undated: int = 0
    fetches: list[dict[str, Any]] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)  # tool names in call order (per-turn attribution)

    def summary(self) -> dict[str, Any]:
        newer = sum(1 for f in self.fetches if f.get("newer_than_sim"))
        dated = sum(1 for f in self.fetches if f.get("published_at"))
        return {
            "searches": self.searches,
            "search_cache_hits": self.cache_hits,
            "hits_kept": self.hits_kept,
            "hits_dropped_later": self.hits_dropped_later,
            "hits_dropped_undated": self.hits_dropped_undated,
            "fetches": len(self.fetches),
            "fetches_dated": dated,
            "fetches_newer_than_sim": newer,
        }


class _Wrapped:
    def __init__(self, inner: Any, log: ReplayLog):
        self.inner = inner
        self.log = log
        self.name = inner.name
        self.spec = inner.spec

    def __getattr__(self, item: str) -> Any:
        return getattr(self.inner, item)


class SearchCache:
    """Search results shared across arms and re-runs (PR-11): the same query on the same simulated day
    returns the same hits, so differences between arms aren't search noise. Append-only JSONL."""

    def __init__(self, path: Path):
        self.path = path
        self.mem: dict[str, list[dict]] = {}
        if path.exists():
            for line in path.read_text().splitlines():
                try:
                    r = json.loads(line) if line else None
                except json.JSONDecodeError:  # a line torn by a concurrent writer: skip it
                    continue
                if r:
                    self.mem[r["key"]] = r["hits"]

    @staticmethod
    def key(kwargs: dict[str, Any], now: datetime) -> str:
        since = kwargs.get("since")
        since = since.isoformat()[:13] if isinstance(since, datetime) else str(since or "")[:13]
        q = " ".join(str(kwargs.get("query", "")).lower().split())
        return f"{now.date().isoformat()}|{q}|{since}|{kwargs.get('max_results', 8)}"

    def get(self, key: str) -> list[SearchHit] | None:
        hits = self.mem.get(key)
        return None if hits is None else [SearchHit.model_validate(h) for h in hits]

    def put(self, key: str, hits: list[SearchHit]) -> None:
        rows = [h.model_dump(mode="json") for h in hits]
        self.mem[key] = rows
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # One write() on an O_APPEND descriptor, so arms running in parallel processes don't interleave.
        data = (json.dumps({"key": key, "hits": rows}) + "\n").encode()
        fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)


class DateCappedSearch(_Wrapped):
    cache: SearchCache | None = None

    async def __call__(self, ctx: ToolContext, **kwargs: Any) -> ToolResult:
        if self.cache is not None:
            key = SearchCache.key(kwargs, _aware(ctx.now))
            hits = self.cache.get(key)
            if hits is not None:
                self.log.searches += 1
                self.log.cache_hits += 1
                self.log.calls.append(self.name)
                return ToolResult(tool=self.name, ok=True, data=SearchResult(hits=hits))
            res = await self._live(ctx, **kwargs)
            if res.ok and isinstance(res.data, SearchResult):
                self.cache.put(key, res.data.hits)
            return res
        return await self._live(ctx, **kwargs)

    async def _live(self, ctx: ToolContext, **kwargs: Any) -> ToolResult:
        now = _aware(ctx.now)
        until = kwargs.get("until")
        if (
            until is None
            or _aware(until if isinstance(until, datetime) else datetime.fromisoformat(until)) > now
        ):
            kwargs["until"] = now
        self.log.searches += 1
        self.log.calls.append(self.name)
        res = await self.inner(ctx, **kwargs)
        if not res.ok or not isinstance(res.data, SearchResult):
            return res
        kept = []
        for h in res.data.hits:
            if h.published_at is None:
                self.log.hits_dropped_undated += 1
            elif _aware(h.published_at) > now:
                self.log.hits_dropped_later += 1
            else:
                kept.append(h)
        self.log.hits_kept += len(kept)
        return res.model_copy(update={"data": SearchResult(hits=kept)})


class RecordedFetch(_Wrapped):
    async def __call__(self, ctx: ToolContext, **kwargs: Any) -> ToolResult:
        self.log.calls.append(self.name)
        res = await self.inner(ctx, **kwargs)
        doc = getattr(res.data, "document", None) if res.ok else None
        pub = doc.published_at if doc else None
        self.log.fetches.append(
            {
                "url": kwargs.get("url") or kwargs.get("doc_id"),
                "ok": res.ok,
                "sim_now": _aware(ctx.now).isoformat(),
                "published_at": _aware(pub).isoformat() if pub else None,
                "newer_than_sim": bool(pub and _aware(pub) > _aware(ctx.now)),
            }
        )
        return res


class Counted(_Wrapped):
    async def __call__(self, ctx: ToolContext, **kwargs: Any) -> ToolResult:
        self.log.calls.append(self.name)
        return await self.inner(ctx, **kwargs)


def replay_tools(tools: dict[str, Any], log: ReplayLog, search_cache: Path | None = None) -> dict[str, Any]:
    """Wrap a tool dict (from `app.tools.build_tools`) for replaying past days with live backends."""
    out: dict[str, Any] = {}
    for name, t in tools.items():
        if name == "search":
            out[name] = DateCappedSearch(t, log)
            if search_cache is not None:
                out[name].cache = SearchCache(search_cache)
        elif name == "fetch":
            out[name] = RecordedFetch(t, log)
        else:
            out[name] = Counted(t, log)
    return out
