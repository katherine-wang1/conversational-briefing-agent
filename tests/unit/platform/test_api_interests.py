"""POST /api/memory/interests/propose and /apply against Postgres (docs/feedback/INTERESTS_CONTRACT.md),
plus the voice store's update_interests and the removal suppression read by memory_update."""

from __future__ import annotations

from datetime import UTC, datetime

import psycopg
import pytest

from app.agents.memory.edit import recently_removed_labels
from app.agents.voice.fake_model import ScriptedModel
from app.agents.voice.store import DbSessionStore
from app.contracts.memory import InterestChange
from app.db.pool import Database
from tests.isolation.api_fixtures import ApiUser, make_client
from tests.isolation.fixtures import make_user
from tests.unit.cos.fakes import FakeModelClient


def seed(pgdb, user: ApiUser) -> None:  # noqa: ANN001
    """Kate-like onboarding interests, straight into the table (owner connection)."""
    user.get("/api/me")  # creates the profile
    rows = [
        ("i_open", "open-weight models", "open-models", 0.45),
        ("i_mem", "agent memory research", "agents-and-tools", 0.29),
        ("i_robots", "humanoid robots", "humanoids", 0.3),
    ]
    with psycopg.connect(pgdb.owner_dsn, autocommit=True) as c:
        for iid, label, sub, w in rows:
            c.execute(
                "insert into interests (id, user_id, label, subtopic, weight, confidence, source)"
                " values (%s, %s, %s, %s, %s, 0.3, 'onboarding')",
                [iid, user.id, label, sub, w],
            )


PROPOSAL = {
    "changes": [
        {"op": "remove", "interest_id": "i_robots", "label": "robotics"},
        {"op": "add", "label": "Enterprise AI startups", "subtopic": "business-and-funding"},
        {"op": "more", "interest_id": "i_mem", "label": "agent memory research"},
    ],
    "summary": "I'll drop robotics, add enterprise AI startups and turn up agent memory.",
}


@pytest.fixture
def memory_model():
    return FakeModelClient({"memory.interest_edit": PROPOSAL})


@pytest.fixture
def client(pgdb, tmp_path, memory_model):
    with make_client(pgdb, tmp_path, model=ScriptedModel([]), memory_model=memory_model) as c:
        yield c


def weights(user: ApiUser) -> dict[str, float]:
    return {i["label"]: i["weight"] for i in user.get("/api/memory/interests").json()["interests"]}


def test_propose_saves_nothing_and_fills_before_after(client, pgdb, memory_model):
    u = ApiUser(client, pgdb)
    seed(pgdb, u)
    before = weights(u)
    r = u.post(
        "/api/memory/interests/propose", json={"text": "drop robotics, add enterprise AI, more agent memory"}
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["summary"].startswith("I'll drop robotics")
    got = [(c["op"], c["interest_id"], c["label"], c["before"], c["after"]) for c in body["changes"]]
    assert got[0] == ("remove", "i_robots", "humanoid robots", 0.3, None)
    assert got[1][:3] == ("add", None, "Enterprise AI startups") and got[1][4] == pytest.approx(0.5)
    assert got[2][:3] == ("more", "i_mem", "agent memory research") and got[2][4] == pytest.approx(0.59)
    assert set(body["changes"][0]) >= {"op", "interest_id", "label", "kind", "before", "after"}
    assert weights(u) == before  # nothing saved
    assert u.post("/api/memory/interests/propose", json={"text": "   "}).status_code == 422
    # one memory.interest_edit call, which saw the user's current interests
    assert memory_model.roles() == ["memory.interest_edit"]
    assert "i_robots" in memory_model.calls[0].messages[-1].content


def test_propose_model_failure_returns_the_same_shape(pgdb, tmp_path):
    bad = FakeModelClient({"memory.interest_edit": "not json"})
    with make_client(pgdb, tmp_path, model=ScriptedModel([]), memory_model=bad) as c:
        u = ApiUser(c, pgdb)
        seed(pgdb, u)
        body = u.post("/api/memory/interests/propose", json={"text": "drop robotics"}).json()
    assert body["changes"] == [] and body["summary"] and body["error"] == "model_failed"


def test_apply_weights_removal_audit_and_user_scope(client, pgdb):
    u = ApiUser(client, pgdb)
    seed(pgdb, u)
    proposed = u.post("/api/memory/interests/propose", json={"text": "x"}).json()["changes"]
    r = u.post("/api/memory/interests/apply", json={"changes": proposed})
    assert r.status_code == 200, r.text
    rows = r.json()["interests"]
    w = {i["label"]: i for i in rows}
    assert "humanoid robots" not in w
    assert w["Enterprise AI startups"]["weight"] == pytest.approx(0.5)
    assert w["Enterprise AI startups"]["source"] == "explicit"
    assert w["Enterprise AI startups"]["subtopic"] == "business-and-funding"
    assert w["agent memory research"]["weight"] == pytest.approx(0.59)
    assert [i["weight"] for i in rows] == sorted((i["weight"] for i in rows), reverse=True)
    assert [a["op"] for a in r.json()["applied"]] == ["remove", "add", "more"]
    assert weights(u) == {i["label"]: i["weight"] for i in rows}

    # audit: one explicit memory_signals row per applied change; the removal is a stop_covering
    with psycopg.connect(pgdb.owner_dsn) as c:
        sig = c.execute(
            "select type, interest_hint, explicit, session_id, payload from memory_signals"
            " where user_id = %s order by created_at",
            [u.id],
        ).fetchall()
    assert [(t, h) for t, h, *_ in sig] == [
        ("stop_covering", "humanoid robots"),
        ("more_like", "Enterprise AI startups"),
        ("more_like", "agent memory research"),
    ]
    assert all(
        e and sid is None and p["applied"] and p["via"] == "interests_apply" for _, _, e, sid, p in sig
    )
    assert sig[2][4]["before"] == pytest.approx(0.29) and sig[2][4]["after"] == pytest.approx(0.59)

    # another user can't touch these interests: in their scope the ids don't exist
    other = ApiUser(client, pgdb)
    other.get("/api/me")
    r = other.post(
        "/api/memory/interests/apply",
        json={"changes": [{"op": "remove", "interest_id": "i_mem", "label": "agent memory research"}]},
    )
    assert r.status_code == 200 and r.json() == {"interests": [], "applied": []}
    assert "agent memory research" in weights(u)

    assert u.post("/api/memory/interests/apply", json={"changes": [{"op": "explode"}]}).status_code == 422
    assert client.post("/api/memory/interests/apply", json={"changes": []}).status_code == 401


async def test_voice_store_update_interests_and_removal_suppression(db: Database):
    uid = await make_user(db, timezone="UTC")
    async with db.user_scope(uid) as s:
        await s.interests.insert(
            id="i_r",
            label="humanoid robots",
            subtopic="humanoids",
            weight=0.3,
            confidence=0.3,
            source="onboarding",
        )
        await s.sessions.insert(id="sessV")
    store = DbSessionStore(db, uid, "sessV")
    applied, interests = await store.update_interests(
        [InterestChange(op="remove", label="humanoid robots"), InterestChange(op="add", label="FDE")], "t1"
    )
    assert [a.op for a in applied] == ["remove", "add"]
    assert [(i.label, i.weight) for i in interests] == [("FDE", 0.5)]
    async with db.user_scope(uid) as s:
        sigs = await s.memory_signals.list(session_id="sessV")
        removed = await recently_removed_labels(s, datetime.now(UTC))
    assert {(x["type"], x["turn_id"], x["payload"]["via"]) for x in sigs} == {
        ("stop_covering", "t1", "update_interests"),
        ("more_like", "t1", "update_interests"),
    }
    assert removed == ["humanoid robots"]
