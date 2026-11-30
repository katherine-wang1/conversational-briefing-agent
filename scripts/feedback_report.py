"""Write a review report of new session feedback (docs/feedback/CONTRACT.md, docs/feedback/PROCESS.md).

    .venv/bin/python scripts/feedback_report.py                      # all new feedback, dev-bypass user
    .venv/bin/python scripts/feedback_report.py --since 2026-11-28   # only feedback from that day on
    .venv/bin/python scripts/feedback_report.py --user <uuid> --mark-reviewed
    .venv/bin/python scripts/feedback_report.py --mark-reviewed-from docs/feedback/2026-11-30/feedback.md

Writes `docs/feedback/<today>/feedback.md` (or feedback-2.md, -3, … if that exists): each new piece of
feedback (text, source, moment, topic, time), grouped by brief, with that brief's spoken script, the
conversation turns of the session (the last turn before each item is marked) and the build trace path
(`briefs.trace_uri`). `--mark-reviewed` then sets status 'reviewed' on exactly the items in the report.
`--mark-reviewed-from <report>` writes nothing and marks the items listed in an earlier report (use it
after working through that report, so items that arrived meanwhile stay 'new').
Reads the local database only: no model calls, no spend. The report contains what you said in your
sessions; it never includes `.env` or API keys.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
from datetime import date, datetime, time
from pathlib import Path
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from app.db.pool import Database

DEV_USER = "00000000-0000-4000-8000-000000000001"
REPO = Path(__file__).resolve().parents[1]
TRACE_DIR = Path("var/traces/cos")


def _json(v: Any) -> Any:
    return json.loads(v) if isinstance(v, str) else v


async def collect(db: Database, uid: UUID, since: date | None = None) -> dict[str, Any]:
    """New feedback for `uid` (from local midnight of `since`, their timezone), grouped by brief."""
    async with db.user_scope(uid) as s:
        prof = await s.profiles.me()
        tz = (prof or {}).get("timezone") or "UTC"
        q = "select * from session_feedback where status = 'new'"
        params: list[Any] = []
        if since:
            q += " and created_at >= %s"
            params.append(datetime.combine(since, time(0), ZoneInfo(tz)))
        items = await s.fetch_all(q + " order by created_at", params)
        groups: dict[str | None, dict[str, Any]] = {}
        for fb in items:
            bid = fb["brief_id"]
            if bid not in groups:
                brief = await s.briefs.get(bid) if bid else None
                sessions = await s.sessions.list(brief_id=bid, order_by="started_at") if brief else []
                groups[bid] = {
                    "brief_id": bid,
                    "brief": brief,
                    "sessions": sessions,
                    "items": [],
                    "turns": {},
                }
            g = groups[bid]
            g["items"].append(fb)
            sid = fb["session_id"] or _session_before(g["sessions"], fb["created_at"])
            fb["_session"] = sid
            if sid and sid not in g["turns"]:
                turns = await s.turns.list(session_id=sid, order_by="seq")
                g["turns"][sid] = [t for t in turns if t["role"] != "system"]
    return {"tz": tz, "items": items, "groups": list(groups.values())}


def _session_before(sessions: list[dict[str, Any]], at: datetime) -> str | None:
    """Button feedback without a session id: the brief's latest session that started before it."""
    before = [x for x in sessions if x.get("started_at") and x["started_at"] <= at]
    return before[-1]["id"] if before else None


def nearest_turn(turns: list[dict[str, Any]], at: datetime) -> str | None:
    """The last turn at or before the feedback: what the listener had just said or heard. Spoken
    feedback lands on its own utterance; feedback given before anything was said marks nothing (live
    2026-11-30: closest-in-time marked later, unrelated turns and the agent's reply)."""
    before = [t for t in turns if t["created_at"] <= at]
    return max(before, key=lambda t: t["created_at"])["id"] if before else None


def trace_path(brief_id: str | None, brief: dict[str, Any] | None) -> str | None:
    if brief and brief.get("trace_uri"):
        return str(brief["trace_uri"])
    if brief_id and (TRACE_DIR / f"{brief_id}.json").exists():
        return str(TRACE_DIR / f"{brief_id}.json")
    return None


def render(report: dict[str, Any], *, today: date, since: date | None = None) -> str:
    tz = ZoneInfo(report["tz"])

    def when(dt: datetime) -> str:
        return dt.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S")

    items = report["items"]
    out = [
        f"# Session feedback, {today.isoformat()}",
        "",
        f"{len(items)} new item(s)" + (f" since {since.isoformat()}" if since else "")
        + f", grouped by brief. Times in {report['tz']}. How to work through this: docs/feedback/PROCESS.md.",
        "",
    ]  # fmt: skip
    if not items:
        out.append("No new feedback.")
        return "\n".join(out) + "\n"
    for g in report["groups"]:
        b, bid = g["brief"], g["brief_id"]
        if bid is None:
            out += ["## No brief", ""]
        else:
            head = f"## Brief {bid}"
            if b:
                head += f" ({b['local_date']}, {b['status']}, arm {b.get('arm')})"
            out += [head, ""]
        tp = trace_path(bid, b)
        if bid is not None:
            out.append(f"- Trace: `{tp}`" if tp else "- Trace: none found")
            if b is None:
                out.append("- The brief row is gone (rebuilt or deleted); only the trace is left.")
            out.append("")
        out += ["### Feedback", ""]
        for fb in g["items"]:
            meta = [fb["source"], fb["moment"], f"topic {fb['topic'] or 'none'}", when(fb["created_at"])]
            if fb.get("story_ref"):
                meta.append(f"story {fb['story_ref']}")
            if fb.get("session_id"):
                meta.append(f"session {fb['session_id']}")
            out += [f"- **{fb['id']}** ({', '.join(meta)})", f"  > {fb['text']}".replace("\n", "\n  > ")]
        out.append("")
        script = _json(b.get("script")) if b else None
        if script:
            out += ["### Spoken script", ""]
            for st in script.get("sentences", []):
                ref = f" {st['story_ref']}" if st.get("story_ref") else ""
                out.append(f"- `{st['sid']}` [{st['kind']}{ref}] {st['text']}")
            out.append("")
        for sid, turns in g["turns"].items():
            mine = [fb for fb in g["items"] if fb["_session"] == sid]
            marks: dict[str, list[str]] = {}
            for fb in mine:
                tid = nearest_turn(turns, fb["created_at"])
                if tid:
                    marks.setdefault(tid, []).append(fb["id"])
            out += [f"### Conversation, session {sid}", ""]
            if not turns:
                out += ["(no turns)", ""]
                continue
            for t in turns:
                mark = f" **<-- nearest to {', '.join(marks[t['id']])}**" if t["id"] in marks else ""
                out.append(f"- {when(t['created_at'])} {t['role']}: {t['text']}{mark}")
            out.append("")
    return "\n".join(out) + "\n"


def report_path(today: date, base: Path | None = None) -> Path:
    d = (base or REPO / "docs" / "feedback") / today.isoformat()
    p = d / "feedback.md"
    n = 2
    while p.exists():
        p = d / f"feedback-{n}.md"
        n += 1
    return p


async def mark_reviewed(db: Database, uid: UUID, ids: list[str]) -> int:
    if not ids:
        return 0
    async with db.user_scope(uid) as s:
        rows = await s.session_feedback.update_where({"id": ids, "status": "new"}, status="reviewed")
    return len(rows)


def ids_in_report(text: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"\*\*(fb_[0-9a-z]+)\*\*", text)))


async def run(
    db: Database, uid: UUID, *, since: date | None, mark: bool, today: date, base: Path | None = None
) -> tuple[Path, int, int]:
    report = await collect(db, uid, since)
    path = report_path(today, base)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(report, today=today, since=since))
    n_marked = await mark_reviewed(db, uid, [fb["id"] for fb in report["items"]]) if mark else 0
    return path, len(report["items"]), n_marked


async def main(since: date | None, user: str, mark: bool, mark_from: Path | None) -> None:
    from app.config.settings import get_settings

    s = get_settings()
    db = Database(s.database_url, min_size=1, max_size=2, name="feedback-report")
    await db.open()
    try:
        if mark_from is not None:
            ids = ids_in_report(mark_from.read_text())
            n_marked = await mark_reviewed(db, UUID(user), ids)
            print(f"{mark_from}: {len(ids)} item(s) listed; marked {n_marked} reviewed")
            return
        path, n, n_marked = await run(db, UUID(user), since=since, mark=mark, today=date.today())
    finally:
        await db.close()
    print(f"wrote {path} ({n} item(s))" + (f"; marked {n_marked} reviewed" if mark else ""))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--since", type=date.fromisoformat, default=None, help="YYYY-MM-DD (local date)")
    ap.add_argument("--user", default=DEV_USER)
    ap.add_argument(
        "--mark-reviewed", action="store_true", help="set status 'reviewed' on the reported items"
    )
    ap.add_argument(
        "--mark-reviewed-from", type=Path, default=None, metavar="REPORT",
        help="mark the items listed in an earlier report as reviewed (writes no new report)",
    )  # fmt: skip
    a = ap.parse_args()
    asyncio.run(main(a.since, a.user, a.mark_reviewed, a.mark_reviewed_from))
