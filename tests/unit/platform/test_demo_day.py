"""Demo day (scripts/demo_day.py, app/common/clock.py): the frozen-news quick start."""

from __future__ import annotations

import importlib.util
import json
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import psycopg
import pytest

from app.common import clock
from app.contracts.tools import SearchArgs
from app.db.pool import Database
from app.db.testing import TestDatabase, create_test_database
from app.jobs import scheduler
from app.jobs.queue import JobQueue
from app.tools.search import StoredDocumentsSearch
from app.tools.urls import url_hash
from tests.isolation.fixtures import make_user

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("demo_day", ROOT / "scripts" / "demo_day.py")
demo_day = importlib.util.module_from_spec(spec)
spec.loader.exec_module(demo_day)

DAY = date(2026, 12, 3)
AT = datetime(2026, 12, 3, 16, 0, tzinfo=UTC)


# ---- clock ------------------------------------------------------------------------------------------------


def test_demo_now_keeps_the_demo_date_and_never_goes_before_the_anchor():
    anchor = datetime(2026, 12, 3, 15, 20, tzinfo=UTC)
    # later in the (real) day: the real time of day, on the demo date
    assert clock.demo_now(anchor, datetime(2026, 12, 15, 18, 5, tzinfo=UTC)) == datetime(
        2026, 12, 3, 18, 5, tzinfo=UTC
    )
    # earlier in the day than the anchor: the anchor (everything shipped already exists)
    assert clock.demo_now(anchor, datetime(2027, 1, 2, 9, 0, tzinfo=UTC)) == anchor
    # Pacific evening (next UTC day) is still the demo date in Pacific time
    got = clock.demo_now(anchor, datetime(2026, 12, 16, 3, 0, tzinfo=UTC))
    assert got.date() == DAY and got >= anchor


def test_now_is_the_wall_clock_without_demo_at(monkeypatch):
    monkeypatch.setattr(clock, "demo_at", lambda: None)
    assert abs((clock.now() - datetime.now(UTC)).total_seconds()) < 5
    assert not clock.in_demo()
    monkeypatch.setattr(clock, "demo_at", lambda: datetime(2026, 12, 3, 15, tzinfo=UTC))
    assert clock.now().date() == DAY and clock.in_demo()


def test_parse_demo_at():
    assert clock.parse_demo_at("") is None
    assert clock.parse_demo_at("2026-12-03T15:20:00Z") == datetime(2026, 12, 3, 15, 20, tzinfo=UTC)
    assert clock.parse_demo_at("2026-12-03T15:20:00") == datetime(2026, 12, 3, 15, 20, tzinfo=UTC)


# ---- scheduler --------------------------------------------------------------------------------------------


async def test_tick_gathers_no_news_on_a_demo_day(db: Database, monkeypatch):
    async with db.system_scope() as s:
        await s.execute("delete from jobs")
    monkeypatch.setattr(clock, "demo_at", lambda: AT)
    uid = await make_user(db, timezone="America/Los_Angeles", brief_time=time(7))
    await scheduler.tick(db, JobQueue(db), datetime(2026, 12, 3, 14, 30, tzinfo=UTC))
    async with db.system_scope() as s:
        assert await s.jobs.count(type="newsroom_run") == 0  # no digests at all, still no bootstrap run
        assert uid in [j["user_id"] for j in await s.jobs.list(type="cos_daily")]  # briefs still run
        await s.execute("delete from jobs")


# ---- export / load ----------------------------------------------------------------------------------------


def _doc(url: str, fetched: datetime, title: str, text: str) -> dict:
    return {
        "url_hash": url_hash(url),
        "url": url,
        "title": title,
        "source": "example.com",
        "published_at": fetched,
        "available_at": fetched,
        "fetched_at": fetched,
        "text": text,
    }


def seed_day(dsn: str) -> None:
    """Two beats' digests (+ a later one that must not ship), notes, stories and articles."""
    with psycopg.connect(dsn, autocommit=True) as c:
        for t in ("passages", "documents", "story_notes", "digest_entries", "digests", "stories"):
            c.execute(f"delete from {t}")
        rows = [
            ("dg-ai-1", "ai", AT - timedelta(hours=4), "v"),
            ("dg-ai-0", "ai", AT - timedelta(days=1, hours=2), "v"),  # older: superseded
            ("dg-ai-2", "ai", AT + timedelta(hours=2), "v"),  # after the freeze time
            ("dg-en-1", "energy", AT - timedelta(hours=8), "v"),
            ("dg-en-s", "energy", AT - timedelta(hours=1), "stub"),  # placeholder: never shipped
        ]
        for id_, beat, at, ver in rows:
            c.execute(
                "insert into digests (id, beat, at, version) values (%s, %s, %s, %s)", [id_, beat, at, ver]
            )
        old = "https://example.com/old-but-linked"
        for dg, sid, url in (("dg-ai-1", "st-ai", "https://example.com/a"), ("dg-en-1", "st-en", old)):
            c.execute(
                "insert into digest_entries (digest_id, story_id, headline, importance, urls)"
                " values (%s, %s, %s, 3, %s)",
                [dg, sid, f"headline {sid}", json.dumps([url])],
            )
            c.execute(
                "insert into stories (id, first_seen, beat, title, embedding) values (%s, %s, 'ai', %s, %s)",
                [sid, AT - timedelta(days=1), sid, b"\x00\x01\xff"],
            )
            c.execute(
                "insert into story_notes (story_id, digest_id, beat, note_json, created_at)"
                " values (%s, %s, 'ai', %s, %s)",
                [sid, dg, json.dumps({"facts": [{"url": url, "text": "x"}]}), AT - timedelta(hours=3)],
            )
        docs = [
            _doc("https://example.com/a", AT - timedelta(hours=5), "Battery storage", "grid batteries"),
            _doc(old, AT - timedelta(days=20), "Old linked", "an older article still linked"),
            _doc("https://example.com/unlinked", AT - timedelta(days=20), "Old", "not shipped"),
            _doc("https://example.com/late", AT + timedelta(hours=1), "Late", "after the freeze"),
        ]
        for d in docs:
            c.execute(
                "insert into documents (url_hash, url, title, source, published_at, available_at, fetched_at,"
                " text) values (%(url_hash)s, %(url)s, %(title)s, %(source)s, %(published_at)s,"
                " %(available_at)s, %(fetched_at)s, %(text)s)",
                d,
            )
        c.execute(
            "insert into passages (id, url_hash, text, char_start, char_end) values ('p1', %s, 'grid', 0, 4)",
            [url_hash("https://example.com/a")],
        )


@pytest.fixture
def target_db(pgdb: TestDatabase):
    tdb = create_test_database(pgdb.server_dsn)
    try:
        yield tdb
    finally:
        tdb.drop()


def test_export_then_load_round_trip(pgdb: TestDatabase, target_db: TestDatabase, tmp_path, monkeypatch):
    seed_day(pgdb.owner_dsn)
    monkeypatch.setattr(demo_day, "DEMO_DIR", tmp_path)
    monkeypatch.setattr(demo_day, "ROOT", tmp_path)
    out = demo_day.export(DAY, AT, pgdb.owner_dsn, doc_days=2, reference_user=None)
    m = json.loads((out / "manifest.json").read_text())
    assert m["date"] == "2026-12-03"
    assert {b: v["digest_id"] for b, v in m["beats"].items()} == {"ai": "dg-ai-1", "energy": "dg-en-1"}
    assert m["counts"]["articles"] == 2  # today's + the old one a digest links to
    # DEMO_AT: the latest thing read that day (the notes, 3 h before the freeze time)
    assert m["demo_at"] == "2026-12-03T13:00:00Z"

    m2 = demo_day.load(out, target_db.owner_dsn, fetch=False)
    demo_day.load(out, target_db.owner_dsn, fetch=False)  # idempotent
    assert m2 == m
    with psycopg.connect(target_db.owner_dsn) as c:
        counts = {t: c.execute(f"select count(*) from {t}").fetchone()[0] for t in demo_day.TABLES}
        emb = c.execute("select embedding from stories where id = 'st-ai'").fetchone()[0]
        docs = c.execute("select count(*) from documents").fetchone()[0]
    assert counts == {"stories": 2, "digests": 2, "digest_entries": 2, "story_notes": 2}
    assert bytes(emb) == b"\x00\x01\xff"
    assert docs == 0  # no article text ships; articles are fetched on load


ARTICLE_HTML = (
    "<html><head><title>Battery storage</title></head><body><article><h1>Battery storage</h1>"
    + "<p>Grid batteries are being installed at record pace across the country this year. " * 6
    + "</p></article></body></html>"
)


def test_ships_no_article_text_and_fetches_articles_on_load(
    pgdb: TestDatabase, target_db: TestDatabase, tmp_path, monkeypatch
):
    import httpx

    seed_day(pgdb.owner_dsn)
    monkeypatch.setattr(demo_day, "DEMO_DIR", tmp_path)
    monkeypatch.setattr(demo_day, "ROOT", tmp_path)
    out = demo_day.export(DAY, AT, pgdb.owner_dsn, doc_days=2, reference_user=None)
    m = json.loads((out / "manifest.json").read_text())
    assert m["counts"]["articles"] == 2
    assert not (out / "tables" / "documents.jsonl.gz").exists()
    assert not (out / "tables" / "passages.jsonl.gz").exists()
    articles = demo_day.read_articles(out)
    assert {a["url"] for a in articles} == {"https://example.com/a", "https://example.com/old-but-linked"}
    assert all("text" not in a and a["text_len"] > 0 and a["text_sha"] for a in articles)

    seen = []

    def serve(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        if req.url.path == "/a":
            return httpx.Response(200, html=ARTICLE_HTML)
        return httpx.Response(404)  # the old article has gone away

    client = httpx.AsyncClient(transport=httpx.MockTransport(serve), follow_redirects=True)
    demo_day.load(out, target_db.owner_dsn, http_client=client)
    report = json.loads((tmp_path / "var" / "demo-fetch-2026-12-03.json").read_text())
    assert list(report["failed"]) == ["https://example.com/old-but-linked"]  # a 404 is reported, not fatal
    assert report["same"] + report["changed"] == ["https://example.com/a"]
    with psycopg.connect(target_db.owner_dsn) as c:
        row = c.execute("select text, available_at, fetched_at from documents").fetchall()
    assert len(row) == 1 and "Grid batteries" in row[0][0]
    assert row[0][1] == AT - timedelta(hours=5)  # available as it was that day: the demo search finds it
    assert row[0][2] > AT  # fetched now (the real time stays real)

    # a rerun fetches only what is still missing
    seen.clear()
    demo_day.load(out, target_db.owner_dsn, http_client=client)
    assert seen == ["https://example.com/old-but-linked"]
    # --no-fetch loads the tables only
    seen.clear()
    demo_day.load(out, target_db.owner_dsn, fetch=False, http_client=client)
    assert seen == []


def test_strip_passage_text():
    packs = [
        {"story_id": "s", "pack": {"passages": [{"id": "p1", "text": "verbatim", "url": "u"}], "facts": []}}
    ]
    assert demo_day.strip_passage_text(packs)[0]["pack"]["passages"] == [{"id": "p1", "url": "u"}]
    assert packs[0]["pack"]["passages"][0]["text"] == "verbatim"  # the input is left alone


def test_export_refuses_a_freeze_time_on_another_day(tmp_path):
    with pytest.raises(SystemExit):
        demo_day.export(DAY, AT + timedelta(days=1), "postgresql://unused", 2, None)


# ---- search over the shipped articles -----------------------------------------------------------------


async def test_stored_documents_search_ranks_and_respects_now(pgdb: TestDatabase, db: Database):
    seed_day(pgdb.owner_dsn)
    search = StoredDocumentsSearch(db, now=lambda: AT)
    hits = await search.search(SearchArgs(query="grid battery storage news"))
    assert [h.url for h in hits] == ["https://example.com/a"]
    assert hits[0].title == "Battery storage" and hits[0].published_at is not None
    # a document fetched after `now` is never returned
    assert await search.search(SearchArgs(query="freeze")) == []
    late = StoredDocumentsSearch(db, now=lambda: AT + timedelta(hours=2))
    assert [h.url for h in await late.search(SearchArgs(query="freeze"))] == ["https://example.com/late"]
    assert await search.search(SearchArgs(query="!!")) == []


async def test_demo_day_search_ignores_a_live_search_key(db: Database):
    """Live search on a frozen day would return later news: the demo day always searches its articles."""
    from app.config.settings import Settings
    from app.tools import build_tools

    live = build_tools(Settings(search_provider="tavily", search_api_key="k"), db=db)
    assert live["search"].live.provider.name == "tavily"
    demo = build_tools(
        Settings(search_provider="tavily", search_api_key="k", demo_at="2026-12-03T13:00:00Z"), db=db
    )
    assert isinstance(demo["search"].live.provider, StoredDocumentsSearch)
    no_db = build_tools(Settings(search_provider="", demo_at="2026-12-03T13:00:00Z"))
    assert no_db["search"].live.provider is None  # no database: nothing to search


def test_article_row_keeps_a_fingerprint_not_the_text_and_the_publisher_url():
    gn = "https://news.google.com/rss/articles/CBMiabc"
    row = demo_day.article_row(
        {"url_hash": "h", "url": gn, "canonical_url": "https://pub.example/story", "text": "body text"}
    )
    assert "text" not in row and row["text_len"] == 9 and row["text_sha"] == demo_day._sha("body text")
    assert row["fetch_url"] == "https://pub.example/story"  # fetched directly on load, not via Google News
    plain = demo_day.article_row({"url_hash": "h", "url": "https://pub.example/a", "text": ""})
    assert "fetch_url" not in plain and plain["text_sha"] is None


def test_strip_note_source_text():
    notes = [
        {
            "story_id": "s",
            "note_json": {"facts": [{"text": "ours"}], "sources": [{"url": "u", "text": "snip"}]},
        }
    ]
    out = demo_day.strip_note_source_text(notes)
    assert out[0]["note_json"]["sources"] == [{"url": "u", "text": None}]
    assert out[0]["note_json"]["facts"] == [{"text": "ours"}]
    assert notes[0]["note_json"]["sources"][0]["text"] == "snip"  # the input is left alone


async def test_stored_documents_search_returns_each_article_once(pgdb: TestDatabase, db: Database):
    seed_day(pgdb.owner_dsn)
    gn = "https://news.google.com/rss/articles/CBMiabc"
    with psycopg.connect(pgdb.owner_dsn, autocommit=True) as c:  # the same text under its Google News link
        c.execute(
            "insert into documents (url_hash, url, title, source, available_at, fetched_at, text)"
            " select %s, %s, title, source, available_at, fetched_at, text from documents where url = %s",
            [url_hash(gn), gn, "https://example.com/a"],
        )
    hits = await StoredDocumentsSearch(db, now=lambda: AT).search(SearchArgs(query="grid batteries"))
    assert [h.url for h in hits] == ["https://example.com/a"]  # the publisher URL, once
