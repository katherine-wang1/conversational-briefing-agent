"""Persistence for a live session: turns, signals, open questions, saved items, session feedback,
explicit interest edits (update_interests), the session row, and the jobs a session triggers.
`DbSessionStore` writes in the session owner's scope; `MemorySessionStore` is for tests and the
simulator."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import UUID

from app.agents.memory.edit import SIGNAL_FOR_OP, apply_interest_changes, apply_interest_edits
from app.contracts.memory import Interest, InterestChange, MemorySnapshot
from app.db.ids import new_id
from app.db.memory_io import row_to_interest
from app.feedback import classify_topic

VIA_VOICE = "update_interests"


class SessionStore(Protocol):
    async def add_turn(self, turn: dict[str, Any]) -> None: ...

    async def add_signal(self, signal: dict[str, Any]) -> None: ...

    async def create_question(self, question: str, story_ref: str | None, context: dict[str, Any]) -> str: ...

    async def save_item(self, story_id: str) -> None: ...

    async def add_feedback(self, text: str, story_ref: str | None, brief_id: str | None) -> dict[str, Any]:
        """Store spoken session feedback (source voice, moment in_conversation); returns the row."""
        ...

    async def update_interests(
        self, changes: list[InterestChange], turn_id: str | None
    ) -> tuple[list[InterestChange], list[Interest]]:
        """Apply explicit interest edits now (audited like the REST apply); returns (applied changes,
        the new interests list)."""
        ...

    async def update_session(self, **fields: Any) -> None: ...

    async def on_end(self) -> None: ...


class MemorySessionStore:
    def __init__(self, session_id: str = "sess"):
        self.session_id = session_id
        self.turns: list[dict[str, Any]] = []
        self.signals: list[dict[str, Any]] = []
        self.questions: list[dict[str, Any]] = []
        self.saved: list[str] = []
        self.feedback: list[dict[str, Any]] = []
        self.session: dict[str, Any] = {}
        self.jobs: list[tuple[str, dict[str, Any]]] = []
        self.interests: list[Interest] = []

    async def add_turn(self, turn: dict[str, Any]) -> None:
        self.turns.append(turn)

    async def add_signal(self, signal: dict[str, Any]) -> None:
        self.signals.append(signal)

    async def create_question(self, question: str, story_ref: str | None, context: dict[str, Any]) -> str:
        qid = new_id("q")
        self.questions.append({"id": qid, "question": question, "story_ref": story_ref, "context": context})
        self.jobs.append(("followup_research", {"question_id": qid}))
        return qid

    async def save_item(self, story_id: str) -> None:
        self.saved.append(story_id)

    async def add_feedback(self, text: str, story_ref: str | None, brief_id: str | None) -> dict[str, Any]:
        row = {
            "id": new_id("fb"),
            "text": text,
            "source": "voice",
            "moment": "in_conversation",
            "topic": classify_topic(text),
            "brief_id": brief_id,
            "session_id": self.session_id,
            "story_ref": story_ref,
        }
        self.feedback.append(row)
        return row

    async def update_interests(
        self, changes: list[InterestChange], turn_id: str | None
    ) -> tuple[list[InterestChange], list[Interest]]:
        now = utcnow()
        snap = MemorySnapshot(user_id="u", as_of=now.date(), interests=self.interests, delivery=[])
        new, applied, _ = apply_interest_changes(snap, changes, now=now, evidence=[self.session_id])
        self.interests = list(new.interests)
        for a in applied:
            self.signals.append(
                {
                    "type": SIGNAL_FOR_OP[a.op],
                    "story_ref": a.story_ref,
                    "interest_hint": a.label,
                    "explicit": True,
                    "strength": 1.0,
                    "turn_id": turn_id,
                    "payload": {
                        "via": VIA_VOICE,
                        "applied": True,
                        **a.model_dump(include={"op", "interest_id", "label", "before", "after"}),
                    },
                }
            )
        return applied, sorted(self.interests, key=lambda i: -i.weight)

    async def update_session(self, **fields: Any) -> None:
        self.session.update(fields)

    async def on_end(self) -> None:
        self.jobs.append(("memory_update", {"session_id": self.session_id}))


class DbSessionStore:
    def __init__(self, db: Any, user_id: UUID, session_id: str, run_id: str = "live"):
        from app.jobs.queue import JobQueue

        self.db = db
        self.queue = JobQueue(db)
        self.user_id = user_id
        self.session_id = session_id
        self.run_id = run_id

    def _scope(self):  # noqa: ANN202
        return self.db.user_scope(self.user_id, run_id=self.run_id)

    async def add_turn(self, turn: dict[str, Any]) -> None:
        async with self._scope() as s:
            await s.turns.insert(session_id=self.session_id, **turn)

    async def add_signal(self, signal: dict[str, Any]) -> None:
        async with self._scope() as s:
            await s.memory_signals.insert(session_id=self.session_id, **signal)

    async def create_question(self, question: str, story_ref: str | None, context: dict[str, Any]) -> str:
        qid = new_id("q")
        async with self._scope() as s:
            await s.open_questions.insert(
                id=qid, session_id=self.session_id, story_ref=story_ref, question=question, context=context
            )
        await self.queue.enqueue(
            "followup_research",
            {"question_id": qid},
            user_id=self.user_id,
            run_id=self.run_id,
            dedupe_key=f"fup:{qid}",
        )
        return qid

    async def save_item(self, story_id: str) -> None:
        async with self._scope() as s:
            await s.saved_items.upsert(
                conflict=("user_id", "run_id", "story_id"), story_id=story_id, session_id=self.session_id
            )

    async def add_feedback(self, text: str, story_ref: str | None, brief_id: str | None) -> dict[str, Any]:
        async with self._scope() as s:
            if brief_id is None:
                sess = await s.sessions.get(self.session_id)
                brief_id = sess["brief_id"] if sess else None
            return await s.session_feedback.add(
                text=text,
                source="voice",
                moment="in_conversation",
                brief_id=brief_id,
                session_id=self.session_id,
                story_ref=story_ref,
            )

    async def update_interests(
        self, changes: list[InterestChange], turn_id: str | None
    ) -> tuple[list[InterestChange], list[Interest]]:
        async with self._scope() as s:
            applied, rows = await apply_interest_edits(
                s, changes, now=utcnow(), session_id=self.session_id, turn_id=turn_id, via=VIA_VOICE
            )
        return applied, [row_to_interest(r) for r in rows]

    async def update_session(self, **fields: Any) -> None:
        async with self._scope() as s:
            await s.sessions.update(self.session_id, **fields)

    async def on_end(self) -> None:
        await self.queue.enqueue(
            "memory_update",
            {"session_id": self.session_id},
            user_id=self.user_id,
            run_id=self.run_id,
            dedupe_key=f"mem:{self.session_id}",
        )


def utcnow() -> datetime:
    return datetime.now(UTC)
