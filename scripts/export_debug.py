"""Export one local day (brief, stored set, conversation, notes, digests, traces, logs) for debugging.

    .venv/bin/python scripts/export_debug.py              # today, the dev-bypass user
    .venv/bin/python scripts/export_debug.py --date 2026-11-28 --user <uuid>

Writes `var/debug/<date>/` and `var/debug/<date>.zip`. Send the zip, or copy the folder into
`docs/feedback/<date>/` and push it to the branch. Contains your interests, your brief and what you said
in the voice session; it never includes `.env` or API keys.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import socket
from pathlib import Path
from typing import Any
from uuid import UUID

from app.config.loader import beats
from app.config.settings import get_settings
from app.db.pool import Database

DEV_USER = "00000000-0000-4000-8000-000000000001"


def scrub(text: str, repo: str, home: str, host: str) -> str:
    """Replace this computer's paths, user name and host name (they appear in log tracebacks and the
    worker's start line) with placeholders, so an export can be shared or committed."""
    for old, new in ((repo, "<repo>"), (home, "<home>"), (host, "<computer>")):
        if old and len(old) > 3:
            text = text.replace(old, new)
    return text


def scrub_local_details(out: Path) -> None:
    repo, home, host = str(Path.cwd()), str(Path.home()), socket.gethostname()
    for f in out.iterdir():
        if f.is_file():
            t = f.read_text(errors="replace")
            new = scrub(t, repo, home, host)
            if new != t:
                f.write_text(new)


def dump(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, indent=1, default=str))


async def main(day: str | None, user: str) -> None:
    s = get_settings()
    db = Database(s.database_url, min_size=1, max_size=2, name="export")
    await db.open()
    try:
        uid = UUID(user)
        async with db.user_scope(uid) as sc:
            briefs = await sc.briefs.list(order_by="local_date", desc=True, limit=10)
            if day:
                briefs = [b for b in briefs if str(b["local_date"]) == day]
            if not briefs:
                raise SystemExit("no brief for that date")
            b = briefs[0]
            d = str(b["local_date"])
            out = Path("var/debug") / d
            out.mkdir(parents=True, exist_ok=True)
            dump(
                out / "brief.json",
                {k: b.get(k) for k in ("id", "local_date", "status", "script", "trace_uri")},
            )
            dump(out / "stored_set.json", b.get("story_set"))
            script = b["script"] or {}
            (out / "brief_script.txt").write_text(
                "\n".join(f"[{x['kind']}] {x['text']}" for x in script.get("sentences", [])) + "\n"
            )
            dump(out / "source_packs.json", [p["pack"] for p in await sc.source_packs.list(brief_id=b["id"])])
            sessions = await sc.sessions.list(brief_id=b["id"])
            convo = []
            for sess in sessions:
                for t in await sc.turns.list(session_id=sess["id"]):
                    convo.append(
                        {
                            "session": sess["id"],
                            "role": t["role"],
                            "text": t.get("text"),
                            "citations": t.get("citations"),
                            "at": t.get("created_at"),
                        }
                    )
            dump(out / "conversation.json", convo)
            (out / "conversation.txt").write_text(
                "\n".join(f"{c['role']}: {c['text']}" for c in convo if c["role"] != "system") + "\n"
            )
            dump(
                out / "memory.json",
                {
                    "interests": await sc.interests.list(),
                    "delivery": await sc.delivery_prefs.list(),
                    "open_questions": await sc.open_questions.list(),
                },
            )
            refs = [st["story_ref"] for st in (b.get("story_set") or {}).get("stories", [])]
        async with db.system_scope() as sc:
            notes = {}
            for ref in refs:
                if not ref.startswith("u:"):
                    row = await sc.story_notes.latest(ref, run_id="live")
                    if row:
                        notes[ref] = row["note_json"]
            dump(out / "story_notes.json", notes)
            digests = {}
            for beat in beats():
                dg = await sc.digests.latest(beat, b["created_at"], real_only=True)
                if dg:
                    entries = await sc.digest_entries.list(digest_id=dg["id"])
                    digests[beat] = [
                        {k: e.get(k) for k in ("rank", "story_id", "headline", "importance", "summary")}
                        for e in entries
                    ]
            dump(out / "digests.json", digests)
            calls = await sc.fetch_all(
                "select role, model, round(sum(cost_usd)::numeric, 4) as usd, count(*) as calls "
                "from llm_calls group by 1, 2 order by 3 desc",
                [],
            )
            dump(out / "cost_by_role.json", calls)
        trace = b.get("trace_uri")
        if trace and Path(trace).exists():
            shutil.copy(trace, out / "cos_trace.json")
        for log in ("worker.log", "web.log"):
            p = Path("var/logs") / log
            if p.exists():
                lines = p.read_text(errors="replace").splitlines()[-4000:]
                (out / log).write_text("\n".join(lines) + "\n")
        scrub_local_details(out)
        shutil.make_archive(str(out), "zip", out)
        print(f"wrote {out}/ and {out}.zip")
    finally:
        await db.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--date", default=None)
    ap.add_argument("--user", default=DEV_USER)
    a = ap.parse_args()
    asyncio.run(main(a.date, a.user))
