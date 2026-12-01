"""Session feedback against Postgres (docs/feedback/CONTRACT.md): POST/GET /api/feedback, the voice
session store, and scripts/feedback_report.py."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import psycopg
import pytest

from app.agents.voice.fake_model import ScriptedModel
from app.agents.voice.store import DbSessionStore
from app.db.pool import Database
from scripts import feedback_report
from tests.isolation.api_fixtures import ApiUser, make_client
from tests.isolation.fixtures import make_user


@pytest.fixture
def client(pgdb, tmp_path):
    with make_client(pgdb, tmp_path, model=ScriptedModel([])) as c:
        yield c


def _brief_and_session(pgdb, uid, local_date: date, *, brief_id: str | None = None) -> tuple[str, str]:
    bid = brief_id or f"br_{uuid.uuid4().hex[:10]}"
    sid = f"se_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(pgdb.owner_dsn, autocommit=True) as c:
        c.execute(
            "insert into briefs (id, user_id, local_date, status) values (%s, %s, %s, 'ready')",
            [bid, uid, local_date],
        )
        c.execute("insert into sessions (id, user_id, brief_id) values (%s, %s, %s)", [sid, uid, bid])
    return bid, sid


def test_post_and_list_feedback(client, pgdb):
    u = ApiUser(client, pgdb)
    assert u.get("/api/me").status_code == 200  # creates the profile
    old, _ = _brief_and_session(pgdb, u.id, date(2026, 11, 28))
    latest, sess = _brief_and_session(pgdb, u.id, date(2026, 11, 30))

    r = u.post(
        "/api/feedback",
        json={"text": "  The transitions felt forced  ", "source": "button", "moment": "brief_end"},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["id"].startswith("fb_") and body["topic"] == "brief_writing" and body["created_at"]

    r = u.post(
        "/api/feedback",
        json={"text": "It didn't hear me", "session_id": sess, "moment": "session_end", "story_ref": "st1"},
    )
    assert r.status_code == 201 and r.json()["topic"] == "speech_input"
    r = u.post("/api/feedback", json={"text": "nice", "brief_id": old, "source": "typed"})
    assert r.status_code == 201 and r.json()["topic"] is None

    items = u.get("/api/feedback").json()["feedback"]
    assert [i["text"] for i in items] == ["nice", "It didn't hear me", "The transitions felt forced"]
    assert set(items[0]) == {
        "id", "text", "source", "moment", "topic", "brief_id", "session_id", "story_ref", "created_at",
    }  # fmt: skip
    first = items[2]
    assert first["brief_id"] == latest  # defaults to the latest brief
    assert (first["source"], first["moment"], first["session_id"]) == ("button", "brief_end", None)
    second = items[1]
    assert (second["brief_id"], second["session_id"], second["story_ref"]) == (latest, sess, "st1")
    assert items[0]["brief_id"] == old and items[0]["source"] == "typed" and items[0]["moment"] == "anytime"

    only_old = u.get("/api/feedback", params={"brief_id": old}).json()["feedback"]
    assert [i["text"] for i in only_old] == ["nice"]
    with psycopg.connect(pgdb.owner_dsn) as c:
        row = c.execute("select status from session_feedback where id = %s", [body["id"]]).fetchone()
    assert row == ("new",)


def test_post_feedback_validation(client, pgdb):
    u = ApiUser(client, pgdb)
    assert u.post("/api/feedback", json={"text": "no brief yet"}).json()["topic"] is None
    assert u.get("/api/feedback").json()["feedback"][0]["brief_id"] is None
    for bad in (
        {},
        {"text": ""},
        {"text": "   "},
        {"text": "x" * 4001},
        {"text": "ok", "source": "email"},
        {"text": "ok", "moment": "later"},
    ):
        assert u.post("/api/feedback", json=bad).status_code == 422, bad
    assert u.post("/api/feedback", json={"text": " " + "x" * 4000 + " "}).status_code == 201
    assert u.post("/api/feedback", json={"text": "ok", "brief_id": "br_nope"}).status_code == 404
    assert u.post("/api/feedback", json={"text": "ok", "session_id": "se_nope"}).status_code == 404
    assert client.post("/api/feedback", json={"text": "ok"}).status_code == 401
    assert client.get("/api/feedback").status_code == 401


def test_feedback_is_private_to_its_user(client, pgdb):
    a, b = ApiUser(client, pgdb), ApiUser(client, pgdb)
    a.get("/api/me")
    b.get("/api/me")
    b_brief, b_sess = _brief_and_session(pgdb, b.id, date(2026, 11, 30))
    assert b.post("/api/feedback", json={"text": "B's secret feedback"}).status_code == 201
    assert a.post("/api/feedback", json={"text": "x", "brief_id": b_brief}).status_code == 404
    assert a.post("/api/feedback", json={"text": "x", "session_id": b_sess}).status_code == 404
    assert a.get("/api/feedback").json()["feedback"] == []
    assert a.get("/api/feedback", params={"brief_id": b_brief}).json()["feedback"] == []
    assert len(b.get("/api/feedback").json()["feedback"]) == 1


async def test_db_session_store_add_feedback(db: Database, pgdb):
    uid = await make_user(db)
    bid, sid = _brief_and_session(pgdb, uid, date(2026, 11, 30))
    store = DbSessionStore(db, uid, sid)
    row = await store.add_feedback("That transition was forced", "st1", None)  # brief from the session row
    assert row["id"].startswith("fb_")
    assert (row["source"], row["moment"], row["topic"]) == ("voice", "in_conversation", "brief_writing")
    assert (row["brief_id"], row["session_id"], row["story_ref"], row["status"]) == (bid, sid, "st1", "new")
    row2 = await store.add_feedback("the voice is too fast", None, "br_other")
    assert row2["brief_id"] == "br_other" and row2["topic"] == "audio"


async def test_feedback_report_groups_evidence_and_marks_reviewed(db: Database, pgdb, tmp_path):
    uid = await make_user(db)
    bid, sid = _brief_and_session(pgdb, uid, date(2026, 11, 30))
    t0 = datetime.now(UTC) - timedelta(minutes=10)
    script = (
        '{"sentences": [{"sid": "s0", "kind": "intro", "text": "Good morning."},'
        ' {"sid": "s1", "kind": "transition", "story_ref": "st2", "text": "Speaking of chips, batteries."}]}'
    )
    with psycopg.connect(pgdb.owner_dsn, autocommit=True) as c:
        c.execute(
            "update briefs set script = %s::jsonb, trace_uri = 'var/traces/cos/x.json' where id = %s",
            [script, bid],
        )
        c.execute("update sessions set started_at = %s where id = %s", [t0, sid])
        for i, (role, text, mins) in enumerate(
            [("system", "", 0), ("user", "who led the round?", 1), ("agent", "Gridline did.", 2),
             ("user", "that transition was forced", 5), ("agent", "Got it, I've noted that.", 6)]
        ):  # fmt: skip
            c.execute(
                "insert into turns (id, session_id, user_id, seq, role, text, created_at)"
                " values (%s, %s, %s, %s, %s, %s, %s)",
                [f"t{i}-{sid}", sid, uid, i, role, text, t0 + timedelta(minutes=mins)],
            )
    store = DbSessionStore(db, uid, sid)
    fb_voice = await store.add_feedback("that transition was forced", "st2", bid)
    with psycopg.connect(pgdb.owner_dsn, autocommit=True) as c:
        c.execute(
            "update session_feedback set created_at = %s where id = %s",
            [t0 + timedelta(minutes=5), fb_voice["id"]],
        )
        # button feedback without a session, and one already reviewed (left out)
        c.execute(
            "insert into session_feedback (id, user_id, brief_id, source, moment, text, created_at)"
            " values ('fb_button1', %s, %s, 'button', 'session_end', 'Too long overall', %s)",
            [uid, bid, t0 + timedelta(minutes=7)],
        )
        # button feedback in the session before anything was said: no turn is marked for it
        c.execute(
            "insert into session_feedback"
            " (id, user_id, brief_id, session_id, source, moment, text, created_at)"
            " values ('fb_early', %s, %s, %s, 'typed', 'anytime', 'Intro was slow', %s)",
            [uid, bid, sid, t0 + timedelta(seconds=30)],
        )
        c.execute(
            "insert into session_feedback (id, user_id, source, moment, text, status)"
            " values ('fb_old', %s, 'typed', 'anytime', 'old one', 'reviewed')",
            [uid],
        )

    path, n, marked = await feedback_report.run(
        db, uid, since=None, mark=False, today=date(2026, 11, 30), base=tmp_path
    )
    assert path == tmp_path / "2026-11-30" / "feedback.md" and n == 3 and marked == 0
    md = path.read_text()
    assert f"## Brief {bid}" in md and "`var/traces/cos/x.json`" in md
    assert f"**{fb_voice['id']}** (voice, in_conversation, topic brief_writing" in md
    assert "**fb_button1** (button, session_end, topic none" in md and "old one" not in md
    assert "> that transition was forced" in md
    assert "- `s1` [transition st2] Speaking of chips, batteries." in md
    assert f"### Conversation, session {sid}" in md
    marked_lines = [ln for ln in md.splitlines() if "nearest to" in ln]
    assert len(marked_lines) == 2
    assert "user: that transition was forced" in marked_lines[0] and fb_voice["id"] in marked_lines[0]
    assert "Got it" in marked_lines[1] and "fb_button1" in marked_lines[1]
    assert "system:" not in md
    assert "fb_early" not in "".join(marked_lines)
    assert feedback_report.ids_in_report(md) == ["fb_early", fb_voice["id"], "fb_button1"]

    # a second run does not overwrite; --mark-reviewed marks exactly what it reported
    path2, n2, marked2 = await feedback_report.run(
        db, uid, since=date(2026, 1, 1), mark=True, today=date(2026, 11, 30), base=tmp_path
    )
    assert path2.name == "feedback-2.md" and n2 == 3 and marked2 == 3
    path3, n3, _ = await feedback_report.run(
        db, uid, since=None, mark=False, today=date(2026, 11, 30), base=tmp_path
    )
    assert n3 == 0 and "No new feedback." in path3.read_text()


async def test_feedback_report_since_and_mark_from(db: Database, pgdb, tmp_path):
    uid = await make_user(db)
    with psycopg.connect(pgdb.owner_dsn, autocommit=True) as c:
        for fid, day in (("fb_a", "2026-11-20"), ("fb_b", "2026-11-29")):
            c.execute(
                "insert into session_feedback (id, user_id, source, moment, text, created_at)"
                " values (%s, %s, 'button', 'anytime', 'the app crashed', %s)",
                [fid, uid, f"{day}T12:00:00Z"],
            )
    path, n, _ = await feedback_report.run(
        db, uid, since=date(2026, 11, 25), mark=False, today=date(2026, 11, 30), base=tmp_path
    )
    md = path.read_text()
    assert n == 1 and "fb_b" in md and "fb_a" not in md and "## No brief" in md
    assert await feedback_report.mark_reviewed(db, uid, feedback_report.ids_in_report(md)) == 1
    async with db.user_scope(uid) as s:
        status = {r["id"]: r["status"] for r in await s.session_feedback.list()}
    assert status == {"fb_a": "new", "fb_b": "reviewed"}
