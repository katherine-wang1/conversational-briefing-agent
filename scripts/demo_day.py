"""Ship one day of news with the repo, and load it back: the "demo day" quick start (README).

A demo day is the shared, user-independent news the agent had on one day: each beat's digest, the
shared story notes, the stories, and the list of articles it read. Loaded into an empty local database
and run with `DEMO_AT` set (app/common/clock.py), the app lives on that day: no news is gathered (no
newsroom runs), briefs are built from the shipped digests, and questions search that day's articles. A
reader then needs only an OpenRouter key, and gets the news the paper describes, whenever they run it.

Article text: by default (`--text links`) a demo day ships **links, not article text** (copyright: the
repository is public). `load` then fetches each article with the agent's own fetch tool (`FetchTool`,
the same code a live run uses) and reports how many still match what the agent read that day. With
`--text full` the article text itself ships (documents + passages): only for a private repository.

    # On a machine that ran the agent that day (writes demo/<date>/):
    .venv/bin/python scripts/demo_day.py export --date 2026-12-03 [--at 2026-12-03T16:00:00Z]
        [--reference-user <uuid>]      # also save that user's brief for the day, for comparison
        [--text links|full]
    # Load it and fetch its articles (./scripts/dev.sh --demo does this for you):
    .venv/bin/python scripts/demo_day.py load demo/2026-12-03 [--dsn postgresql://...] [--no-fetch]
    .venv/bin/python scripts/demo_day.py info demo/2026-12-03   # prints DEMO_AT and what's inside

Files: demo/<date>/manifest.json (date, demo_at, text mode, counts, beats),
demo/<date>/tables/<table>.jsonl.gz (one row per line, as `to_jsonb(row)`) and, in links mode,
demo/<date>/articles.jsonl.gz (url, title, dates, and the length and hash of the text read that day).
Loading is idempotent. No user data is exported, except the optional reference brief (reference/),
which is the exporting user's own brief: export it only for a test or demo account.
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import hashlib
import json
import sys
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.tools.urls import url_hash  # noqa: E402

DEMO_DIR = ROOT / "demo"
FORMAT = 1

# Load order matters (passages reference documents). Identity columns are left to the database.
TABLES = ["stories", "digests", "digest_entries", "story_notes", "documents", "passages"]
TEXT_TABLES = {"documents", "passages"}  # article text: shipped only with --text full
SKIP_COLUMNS = {"story_notes": {"id"}}
ARTICLE_FIELDS = ("url_hash", "url", "canonical_url", "title", "source", "published_at", "available_at")
FETCH_CONCURRENCY = 8
CHANGED_RATIO = 0.25  # text length differs from the day's by more than this: report the article as changed


def _connect(dsn: str):  # noqa: ANN202
    import psycopg
    from psycopg.rows import dict_row

    return psycopg.connect(dsn, autocommit=True, row_factory=dict_row)


def _default_dsn() -> str:
    from app.config.env_file import load_env_file
    from app.config.settings import Settings

    load_env_file()
    s = Settings()
    return s.database_admin_url or s.database_url


def _iso(d: datetime) -> str:
    return d.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _rows(conn: Any, table: str, where: str, params: list[Any]) -> list[dict[str, Any]]:
    cur = conn.execute(f"select to_jsonb(t) as r from {table} t where {where}", params)
    return [row["r"] for row in cur.fetchall()]


def _write_table(out: Path, table: str, rows: list[dict[str, Any]]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    with gzip.open(out / f"{table}.jsonl.gz", "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")


def _read_table(src: Path, table: str) -> list[dict[str, Any]]:
    p = src / "tables" / f"{table}.jsonl.gz"
    if not p.exists():
        return []
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return [json.loads(ln) for ln in f if ln.strip()]


def _urls(v: Any) -> set[str]:
    """Every http(s) URL anywhere in a JSON value."""
    if isinstance(v, str):
        return {v} if v.startswith(("http://", "https://")) else set()
    if isinstance(v, dict):
        return set().union(*(_urls(x) for x in v.values())) if v else set()
    if isinstance(v, list):
        return set().union(*(_urls(x) for x in v)) if v else set()
    return set()


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def article_row(doc: dict[str, Any]) -> dict[str, Any]:
    """What a links-only demo day keeps of a fetched article: where it is, when, and a fingerprint."""
    from app.sources.google_news import is_google_news_url

    text = doc.get("text") or ""
    row = {
        **{k: doc.get(k) for k in ARTICLE_FIELDS},
        "text_len": len(text),
        "text_sha": _sha(text) if text else None,
    }
    # A Google News redirect link was resolved that day: fetch the publisher's page directly on load.
    canon = doc.get("canonical_url")
    if is_google_news_url(doc.get("url")) and canon and not is_google_news_url(canon):
        row["fetch_url"] = canon
    return row


def strip_passage_text(packs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Reference source packs without the verbatim article passages (links mode)."""
    out = []
    for row in packs:
        pack = dict(row.get("pack") or {})
        pack["passages"] = [{k: v for k, v in p.items() if k != "text"} for p in pack.get("passages") or []]
        out.append({**row, "pack": pack})
    return out


def _ts(v: Any) -> datetime | None:
    if not v:
        return None
    d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=UTC)


# ---- export ----------------------------------------------------------------------------------------------


def export(
    day: date,
    at: datetime | None,
    dsn: str,
    doc_days: int,
    reference_user: str | None,
    out_dir: Path | None = None,
    text: str = "links",
) -> Path:
    if text not in ("links", "full"):
        raise SystemExit(f"--text {text}: expected links or full")
    at = at or min(datetime.combine(day, time(23, 59, 59), UTC), datetime.now(UTC))
    if at.astimezone(UTC).date() != day:
        raise SystemExit(f"--at {_iso(at)} is not on {day} (UTC)")
    out = (out_dir or DEMO_DIR) / day.isoformat()
    tables: dict[str, list[dict[str, Any]]] = {}
    with _connect(dsn) as conn:
        digests = _rows(
            conn,
            "digests",
            "id in (select distinct on (beat) id from digests where run_id = 'live' and version <> 'stub'"
            " and at <= %s and at >= %s order by beat, at desc)",
            [at, at - timedelta(days=1)],
        )
        if not digests:
            raise SystemExit(f"no digests between {_iso(at - timedelta(days=1))} and {_iso(at)}")
        ids = [d["id"] for d in digests]
        tables["digests"] = digests
        tables["digest_entries"] = _rows(conn, "digest_entries", "digest_id = any(%s)", [ids])
        story_ids = sorted({e["story_id"] for e in tables["digest_entries"]})
        tables["stories"] = _rows(conn, "stories", "id = any(%s)", [story_ids])
        # Every note for these stories written by `at` (the latest one per story is the current note).
        tables["story_notes"] = _rows(
            conn,
            "story_notes",
            "run_id = 'live' and story_id = any(%s) and created_at <= %s",
            [story_ids, at],
        )
        # Articles fetched in the last `doc_days`, plus any older cached article a digest entry or note
        # links to (the fetch cache never expires, so those were served from it that day).
        linked = sorted({url_hash(u) for u in _urls(tables["digest_entries"] + tables["story_notes"])})
        tables["documents"] = _rows(
            conn,
            "documents",
            "coalesce(available_at, fetched_at) <= %s and (fetched_at >= %s or url_hash = any(%s))",
            [at, at - timedelta(days=doc_days), linked],
        )
        hashes = [d["url_hash"] for d in tables["documents"]]
        tables["passages"] = _rows(conn, "passages", "url_hash = any(%s)", [hashes])
        ref = _reference(conn, reference_user, day) if reference_user else None

    # DEMO_AT: the earliest moment at which everything shipped already existed.
    stamps = [_ts(d["at"]) for d in digests]
    stamps += [_ts(n["created_at"]) for n in tables["story_notes"]]
    stamps += [_ts(d.get("available_at") or d["fetched_at"]) for d in tables["documents"]]
    demo_at = max(s for s in stamps if s is not None)
    shipped = [t for t in TABLES if text == "full" or t not in TEXT_TABLES]
    for t in shipped:
        _write_table(out / "tables", t, tables.get(t, []))
    articles = [article_row(d) for d in tables["documents"] if d.get("text")]
    if text == "links":
        with gzip.open(out / "articles.jsonl.gz", "wt", encoding="utf-8") as f:
            for a in sorted(articles, key=lambda a: a["url"]):
                f.write(json.dumps(a, ensure_ascii=False, sort_keys=True) + "\n")
        if ref:
            ref["source_packs"] = strip_passage_text(ref["source_packs"])
    if ref:
        (out / "reference").mkdir(parents=True, exist_ok=True)
        (out / "reference" / "brief.json").write_text(json.dumps(ref, indent=1, ensure_ascii=False))
        (out / "reference" / "brief.md").write_text(_brief_md(ref))
    manifest = {
        "format": FORMAT,
        "date": day.isoformat(),
        "demo_at": _iso(demo_at),
        "exported_at": _iso(datetime.now(UTC)),
        "text": text,
        "beats": {d["beat"]: {"digest_id": d["id"], "at": d["at"]} for d in digests},
        "counts": {t: len(tables.get(t, [])) for t in shipped} | {"articles": len(articles)},
        "reference_brief": bool(ref),
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    print(f"wrote {out}  DEMO_AT={manifest['demo_at']}")
    print("  " + ", ".join(f"{k} {v}" for k, v in manifest["counts"].items()))
    return out


def _reference(conn: Any, user: str, day: date) -> dict[str, Any] | None:
    """The user's brief for the day (script, story set, source packs): what the demo should resemble."""
    b = conn.execute(
        "select id, local_date, arm, status, script, story_set, created_at from briefs"
        " where user_id = %s and run_id = 'live' and local_date = %s order by created_at desc limit 1",
        [user, day],
    ).fetchone()
    if b is None:
        print(f"  (no brief for user {user} on {day}; no reference saved)")
        return None
    packs = conn.execute(
        "select story_id, pack from source_packs where brief_id = %s order by story_id", [b["id"]]
    ).fetchall()
    interests = conn.execute(
        "select label, subtopic, weight from interests where user_id = %s and run_id = 'live'"
        " order by weight desc",
        [user],
    ).fetchall()
    return {
        "brief": {k: (str(v) if isinstance(v, date | datetime) else v) for k, v in b.items()},
        "interests": interests,
        "source_packs": packs,
    }


def _brief_md(ref: dict[str, Any]) -> str:
    b = ref["brief"]
    script = b.get("script") or {}
    lines = [f"# Reference brief, {b['local_date']}", "", "Interests:", ""]
    lines += [f"- {i['label']} ({float(i['weight']):.2f})" for i in ref.get("interests", [])]
    lines += ["", "Stories:", ""]
    lines += [f"- [{s.get('slot')}] {s.get('headline')}" for s in script.get("stories", [])]
    lines += ["", "Script:", ""]
    lines += [s.get("text", "") for s in script.get("sentences", [])]
    return "\n".join(lines) + "\n"


# ---- load -------------------------------------------------------------------------------------------------


def load(src: Path, dsn: str, *, fetch: bool = True, http_client: Any = None) -> dict[str, Any]:
    manifest = info(src, quiet=True)
    load_tables(src, dsn)
    if manifest.get("text", "full") == "links" and fetch:
        report = asyncio.run(fetch_articles(src, dsn, http_client=http_client))
        print(report.summary())
    return manifest


def load_tables(src: Path, dsn: str) -> None:
    with _connect(dsn) as conn:
        cols = {
            t: [
                r["column_name"]
                for r in conn.execute(
                    "select column_name from information_schema.columns"
                    " where table_schema = 'public' and table_name = %s order by ordinal_position",
                    [t],
                ).fetchall()
            ]
            for t in TABLES
        }
        added: dict[str, int] = {}
        for t in TABLES:
            rows = _read_table(src, t)
            if not rows:
                added[t] = 0
                continue
            keep = [c for c in cols[t] if c not in SKIP_COLUMNS.get(t, set()) and c in rows[0]]
            col_list = ", ".join(keep)
            sql = (
                f"insert into {t} ({col_list}) select {col_list}"
                f" from jsonb_populate_recordset(null::{t}, %s::jsonb) on conflict do nothing"
            )
            if t == "story_notes":  # no natural key: skip notes already loaded (same story, same time)
                sql = (
                    f"insert into {t} ({col_list}) select {col_list}"
                    f" from jsonb_populate_recordset(null::{t}, %s::jsonb) n where not exists"
                    f" (select 1 from {t} o where o.run_id = n.run_id and o.story_id = n.story_id"
                    f" and o.created_at = n.created_at)"
                )
            n = 0
            for i in range(0, len(rows), 500):
                n += conn.execute(sql, [json.dumps(rows[i : i + 500])]).rowcount
            added[t] = n
    print(f"loaded {src.name}: " + ", ".join(f"{t} +{n}" for t, n in added.items()))


def read_articles(src: Path) -> list[dict[str, Any]]:
    p = src / "articles.jsonl.gz"
    if not p.exists():
        return []
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return [json.loads(ln) for ln in f if ln.strip()]


class FetchReport:
    def __init__(self, total: int) -> None:
        self.total = total
        self.cached: list[str] = []
        self.same: list[str] = []
        self.changed: list[str] = []
        self.failed: dict[str, str] = {}

    @property
    def fetched(self) -> int:
        return len(self.same) + len(self.changed)

    def summary(self) -> str:
        line = (
            f"articles: {self.fetched + len(self.cached)} of {self.total} available"
            f" ({self.fetched} fetched now, {len(self.cached)} already stored)"
        )
        if self.changed:
            line += f"; {len(self.changed)} differ from what the agent read that day"
        if self.failed:
            line += f"; {len(self.failed)} could not be fetched (paywalled, moved or offline)"
        return line

    def as_json(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "cached": self.cached,
            "same": self.same,
            "changed": self.changed,
            "failed": self.failed,
        }


async def fetch_articles(src: Path, dsn: str, *, http_client: Any = None) -> FetchReport:
    """Fetch a links-only demo day's articles with the agent's own fetch tool, into `documents`.

    Each article is stored as available at the time the agent first read it (so the demo day's search,
    which never returns anything newer than "now", finds it), with its fetch time left real. Articles
    already stored are skipped, so a rerun is quick.
    """
    from app.common.concurrency import gather_bounded
    from app.config.settings import Settings
    from app.contracts.common import TokenBudget, TraceCtx
    from app.contracts.tools import ToolContext
    from app.tools import build_tools
    from app.tools.fetch import InMemoryDocumentCache

    articles = read_articles(src)
    report = FetchReport(len(articles))
    with _connect(dsn) as conn:
        have = {
            r["url_hash"]
            for r in conn.execute(
                "select url_hash from documents where url_hash = any(%s) and text <> ''",
                [[a["url_hash"] for a in articles]],
            ).fetchall()
        }
    todo = [a for a in articles if a["url_hash"] not in have]
    report.cached = sorted(a["url"] for a in articles if a["url_hash"] in have)
    if not todo:
        return report

    cache = InMemoryDocumentCache()
    # No search provider: a Google News link is resolved offline or through Google, never through a key.
    tools = build_tools(
        Settings(search_provider="", search_api_key="", archive_path=""),
        search_provider="",
        search_api_key="",
        doc_cache=cache,
        http_client=http_client,
        check_urls=http_client is None,
    )
    ctx = ToolContext(
        mode="live",
        now=datetime.now(UTC),
        run_id="demo-fetch",
        user_id=None,
        budget=TokenBudget(input_tokens=10**9),
        trace=TraceCtx(run_id="demo-fetch", role="demo.fetch"),
    )
    print(f"  fetching {len(todo)} articles (the agent's fetch tool, {FETCH_CONCURRENCY} at a time)…")
    results = await gather_bounded(
        [lambda a=a: tools["fetch"](ctx, url=a.get("fetch_url") or a["url"]) for a in todo],
        FETCH_CONCURRENCY,
        return_exceptions=True,
    )
    rows = []
    for a, r in zip(todo, results, strict=True):
        if isinstance(r, BaseException) or not r.ok:
            report.failed[a["url"]] = str(r) if isinstance(r, BaseException) else (r.error or "error")
            continue
        target = url_hash(a.get("fetch_url") or a["url"])
        doc = cache.docs.get(target)
        if doc is None or not doc.text:
            report.failed[a["url"]] = "no text"
            continue
        old = a.get("text_len") or 0
        if a.get("text_sha") == _sha(doc.text) or (old and abs(len(doc.text) - old) <= CHANGED_RATIO * old):
            report.same.append(a["url"])
        else:
            report.changed.append(a["url"])
        keys = {a["url_hash"], target}
        if r.data.resolved_url:
            keys.add(url_hash(r.data.resolved_url))
        for k in keys:
            d = cache.docs.get(k) or doc
            rows.append(
                {
                    **d.model_dump(mode="json"),
                    "url_hash": k,
                    "url": a["url"] if k == a["url_hash"] else d.url,
                    # as available as it was that day; the shipped dates win over a re-extraction
                    "available_at": a.get("available_at"),
                    "published_at": a.get("published_at") or d.published_at,
                }
            )
    with _connect(dsn) as conn:
        cols = [
            "url_hash",
            "url",
            "canonical_url",
            "title",
            "source",
            "published_at",
            "available_at",
            "fetched_at",
            "text",
            "extractor_ver",
        ]
        col_list = ", ".join(cols)
        for i in range(0, len(rows), 200):
            conn.execute(
                f"insert into documents ({col_list}) select {col_list}"
                " from jsonb_populate_recordset(null::documents, %s::jsonb)"
                " on conflict (url_hash) do nothing",
                [json.dumps(rows[i : i + 200], default=str)],
            )
    (ROOT / "var").mkdir(exist_ok=True)
    (ROOT / "var" / f"demo-fetch-{src.name}.json").write_text(json.dumps(report.as_json(), indent=1))
    return report


def info(src: Path, quiet: bool = False) -> dict[str, Any]:
    p = src / "manifest.json"
    if not p.exists():
        raise SystemExit(f"{src} is not a demo day (no manifest.json)")
    m = json.loads(p.read_text())
    if m.get("format") != FORMAT:
        raise SystemExit(f"{src}: demo day format {m.get('format')} (this code reads {FORMAT})")
    if not quiet:
        print(json.dumps(m, indent=1))
    return m


def latest_demo_dir() -> Path | None:
    days = sorted(p for p in DEMO_DIR.glob("*/manifest.json"))
    return days[-1].parent if days else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export", help="write demo/<date>/ from the local database")
    e.add_argument("--date", required=True, type=date.fromisoformat, help="the news day (UTC date)")
    e.add_argument("--at", type=_ts, help="freeze the day at this time (default: end of the day)")
    e.add_argument("--doc-days", type=int, default=2, help="ship articles fetched up to N days before")
    e.add_argument("--reference-user", help="also save this user's brief for the day (test accounts only)")
    e.add_argument("--out", type=Path, help="write <out>/<date>/ instead of demo/<date>/")
    e.add_argument(
        "--text",
        choices=["links", "full"],
        default="links",
        help="links (default): ship article links, fetched on load; full: ship the text (private repos only)",
    )
    e.add_argument("--dsn")
    lo = sub.add_parser("load", help="load a demo day into the database")
    lo.add_argument("dir", nargs="?", type=Path)
    lo.add_argument("--dsn")
    lo.add_argument("--no-fetch", action="store_true", help="links mode: don't fetch the articles")
    i = sub.add_parser("info", help="print a demo day's manifest")
    i.add_argument("dir", nargs="?", type=Path)
    i.add_argument("--demo-at", action="store_true", help="print only DEMO_AT")
    a = ap.parse_args(argv)

    if a.cmd == "export":
        export(a.date, a.at, a.dsn or _default_dsn(), a.doc_days, a.reference_user, a.out, a.text)
        return 0
    src = a.dir or latest_demo_dir()
    if src is None:
        raise SystemExit("no demo day in demo/ (export one first: scripts/demo_day.py export --date ...)")
    if a.cmd == "load":
        load(src, a.dsn or _default_dsn(), fetch=not a.no_fetch)
    elif a.demo_at:
        print(info(src, quiet=True)["demo_at"])
    else:
        info(src)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
