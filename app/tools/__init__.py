"""Tool layer (TDD §5): `search`, `fetch`, `headline_source`, `hn_comments`, each with a live and a
replay backend selected by `ctx.mode`, plus the untrusted-content wrapper.

    tools = build_tools(settings, db=db)              # live + (if the archive exists) replay
    result = await tools["search"](ctx, query="...")  # ToolResult; result.as_untrusted_text() for the model
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx

from app.contracts.tools import Tool
from app.sources.google_news import GoogleNewsResolver, ResolutionCache, search_fn_from_provider
from app.tools.archive import ArchiveReader
from app.tools.fetch import (
    DbDocumentCache,
    DocumentCache,
    FetchTool,
    InMemoryDocumentCache,
    LiveFetch,
    ReplayFetch,
)
from app.tools.headlines import (
    HeadlineSourceTool,
    HnCommentsTool,
    LiveHeadlines,
    LiveHnComments,
    ReplayHeadlines,
    ReplayHnComments,
    register_source_adapter,
)
from app.tools.search import LiveSearch, ReplaySearch, SearchTool, StoredDocumentsSearch, build_provider
from app.tools.untrusted import render_for_model, sanitize_text, wrap_untrusted

__all__ = [
    "ArchiveReader",
    "build_tools",
    "register_source_adapter",
    "render_for_model",
    "sanitize_text",
    "wrap_untrusted",
]


def build_tools(
    settings: Any = None,
    *,
    db: Any = None,
    archive: ArchiveReader | str | Path | None = None,
    search_provider: str | None = None,
    search_api_key: str | None = None,
    http_client: httpx.AsyncClient | None = None,
    doc_cache: DocumentCache | None = None,
    check_urls: bool = True,
    ledger: Any = None,
) -> dict[str, Tool]:
    if settings is None:
        from app.config.settings import get_settings

        settings = get_settings()
    if archive is None and settings.archive_path and Path(settings.archive_path).exists():
        archive = settings.archive_path
    reader = ArchiveReader(archive) if isinstance(archive, str | Path) else archive
    provider_name = settings.search_provider if search_provider is None else search_provider
    if search_api_key is not None:
        key = search_api_key
    elif (provider_name or "").lower() == "anthropic":
        key = getattr(settings, "anthropic_api_key", "")
    else:
        key = settings.search_api_key
    options: dict[str, Any] = {}
    if (provider_name or "").lower() == "anthropic":
        options = {
            "model": getattr(settings, "anthropic_search_model", "claude-sonnet-5-5"),
            "max_uses": getattr(settings, "anthropic_search_max_uses", 3),
            "effort": getattr(settings, "anthropic_search_effort", "low"),
            "ledger": ledger,
        }
    provider = build_provider(provider_name, key, client=http_client, **options)
    if db is not None and getattr(settings, "demo_at", ""):
        # Demo day: search only the day's shipped articles, even with a search key (live search would
        # return news from after the demo day). No key needed.
        from app.common import clock

        provider = StoredDocumentsSearch(db, now=clock.now)
    cache = doc_cache or (DbDocumentCache(db) if db is not None else InMemoryDocumentCache())
    # Google News links: decoded / batchexecute; the search fallback uses the same provider (if any).
    # A caller-supplied http_client (tests) gets an in-memory resolution cache: no file writes.
    gn_cache_path = None if http_client is not None else getattr(settings, "google_news_cache_path", "")
    resolver = GoogleNewsResolver(
        http_client,
        search=search_fn_from_provider(provider),
        cache=ResolutionCache(gn_cache_path or None),
    )
    tools: list[Any] = [
        SearchTool(LiveSearch(provider), ReplaySearch(reader)),
        FetchTool(
            LiveFetch(cache, http_client, check_urls=check_urls, resolver=resolver), ReplayFetch(reader)
        ),
        HeadlineSourceTool(LiveHeadlines(), ReplayHeadlines(reader)),
        HnCommentsTool(LiveHnComments(http_client), ReplayHnComments(reader)),
    ]
    return {t.name: t for t in tools}
