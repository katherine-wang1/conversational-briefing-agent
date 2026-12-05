"""Live session state machine (TDD §12.1) over the protocol in app/contracts/session.py.

    READY ──play──► PLAYING_BRIEF ──interrupt──► LISTENING ──utterance──► THINKING ──► SPEAKING_ANSWER
                         │ end of brief                                                    │
                         ▼                                                                 ▼
                    OPEN_FLOOR ◄──────────────── (no brief to resume) ◄──── answer done ───┤
                                                  PLAYING_BRIEF ◄── auto-resume ───────────┘
    any ──"end" / idle / disconnect──► ENDED → enqueue memory_update

Transport-agnostic: `handle(msg)` takes a ClientMessage, `send` delivers ServerMessages.

Protocol notes for clients (W-F web app, W-G simulator):
- Voice mode: the client plays the brief from the AudioManifest and reports `playback`
  (segment_id, offset_ms) every ~2 s; `playback.completed=true` on the last segment ends the brief.
- Text mode (`hello.client.mode == "text"`, used by simulated users): on `play` / resume the server
  sends the brief sentences from the current segment as `transcript` messages (role agent,
  turn_id = segment id). The client "reads" them and may `interrupt` at any segment, or send
  `playback{segment_id: <last>, completed: true}` when done. No `tts_chunk`s in text mode.
- Answers stream as one `transcript` message per sentence (same turn_id). In voice mode with server
  TTS, audio follows as `tts_chunk`s: the first sentence of the turn (and the first after a tool call)
  alone, for latency; the rest in groups of a few sentences read in one TTS call, so the intonation
  carries across sentences. sentence_id = "<turn_id>-<n>", n = the group's first sentence.
- After an answer, if the brief was interrupted, the server auto-resumes after a short pause:
  `resume_brief{segment_id}` = restart that segment from 0 (the start of the interrupted sentence).
"""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.agents.memory.edit import render_interests
from app.agents.newsroom.note_store import NoteStore
from app.agents.voice.citations import CitationIndex
from app.agents.voice.context import (
    is_meta_sentence,
    note_cite_id,
    position_line,
    prefix_messages,
    render_note,
    render_stored_fallback,
    spoken_form,
    stored_cite_id,
    turn_messages,
    voice_prompt,
)
from app.agents.voice.dialogue import (
    ACTION_TOOLS,
    ActionOutcome,
    AnswerDecision,
    AnswerPlan,
    ControlAction,
    ControlDecision,
    CoveragePlan,
    DialogueState,
    Offer,
    PlannerDecision,
    ReplyDecision,
    TurnPlan,
    confirmation,
    coverage_complete,
    coverage_head,
    coverage_step,
    merge_confirmations,
    offer_from_args,
    offer_note,
    parse_coverage,
    parse_plan,
    plan_complete,
    plan_head,
    plan_reply,
    route,
)
from app.agents.voice.planner import (
    MAX_EVIDENCE,
    NO_NOTE,
    NOTHING_FOUND_ASK,
    NOTHING_SAID,
    PLAN_REMINDER,
    SEARCH_OFFER_ASK,
    EvidenceIndex,
    cover_prompt,
    coverage_tail,
    evidence_ids,
    fallback_fact,
    plan_prompt,
    planner_offer_note,
    retry_note,
    speak_prompt,
    speaker_form,
    speaker_tail,
    speaker_violation,
    speculative_tail,
    unalias,
)
from app.agents.voice.retrieval import EvidenceRetriever
from app.agents.voice.store import SessionStore
from app.agents.voice.tools import (
    INTEREST_OPS,
    MAX_INTEREST_CHANGES,
    NAV_ACTIONS,
    PREFERENCE_KINDS,
    VOICE_TOOLS,
)
from app.contracts.brief import BriefScript, SourcePack
from app.contracts.common import BudgetExceeded, TokenBudget, TraceCtx
from app.contracts.llm import ChatRequest, Message, ModelClient, ToolCall
from app.contracts.memory import Interest, InterestChange
from app.contracts.notes import StoredStory, UserStorySet
from app.contracts.session import (
    BookmarkCreated,
    ClientHello,
    Control,
    DebugMsg,
    DebugSubscribe,
    ErrorMsg,
    Interrupt,
    Playback,
    ResumeBrief,
    SessionState,
    StateMsg,
    TranscriptMsg,
    TtsChunk,
    Utterance,
    UtteranceAudio,
)
from app.contracts.tools import SearchResult, Tool, ToolContext
from app.db.ids import new_id
from app.feedback import MAX_TEXT as FEEDBACK_MAX_TEXT
from app.speech.base import SpeechMismatch, SpeechUnavailable, STTProvider, TTSProvider
from app.speech.sentence_splitter import SentenceSplitter, strip_citations

log = logging.getLogger(__name__)

Send = Callable[[Any], Awaitable[None]]


# Tools that record or change something and return nothing the answer needs (actions).
RECORD_TOOLS = ACTION_TOOLS
# Tools that fetch something for the answer. The sentence the model says right before calling one is
# its plan ("Let me look that up."), not an answer: it is held and discarded (ARCH-1); the session
# says its own filler while a search runs.
LOOKUP_TOOLS = frozenset({"quick_search", "get_story"})
# Nothing the model says right before (or after, in the same round) one of these is spoken.
SILENT_BEFORE = LOOKUP_TOOLS | ACTION_TOOLS | {"navigate"}


ARCHITECTURES = ("single", "planner_speaker")
PLANNER_EVIDENCE = ("retrieve", "plan")


@dataclass
class VoiceConfig:
    auto_resume: bool = True
    auto_resume_delay_s: float = 1.5
    idle_end_s: float = 90.0
    quick_search_timeout_s: float = 3.0
    max_quick_searches: int = 2
    max_tool_rounds: int = 3
    turn_input_tokens: int = 100_000
    # planner_speaker: three calls over the same ~30k-token context (planner, speculative speaker,
    # speaker), most of it cached reads; the per-turn cap is raised so the third is not refused.
    turn_input_tokens_planner_speaker: int = 200_000
    filler: str = "Let me check."
    # Answer audio after the first sentence: one TTS call per group of up to this many sentences or
    # about this many words (per-sentence TTS resets the intonation every sentence).
    tts_group_sentences: int = 3
    tts_group_words: int = 45
    resume_prompt: str = "Back to the brief?"
    # Hold the brief after an answer whose last sentence is a question but that opened no offer (the
    # model didn't use the offer tool). A safety net, logged as "fallback hold"; the offer is the state.
    question_hold_fallback: bool = True
    voice: str | None = None
    # "single": one streamed model call answers, acts (tools) and speaks (Option A). "planner_speaker":
    # a planner returns only a typed decision, code runs it, a speaker with no tools says the answer
    # (Option B, docs/design/planner-speaker.md). Env VOICE_ARCHITECTURE overrides the config.
    architecture: str = "single"
    # planner_speaker: start the speaker while the planner runs; its words are kept only if the plan needs
    # no evidence (no action, cited passage or story: PlannerDecision.needs_evidence), else it is cancelled
    # and the speaker starts once the answer plan has streamed, with the plan's EVIDENCE.
    planner_speculate: bool = True
    # planner_speaker: where the answer's evidence comes from. "retrieve" (B v3): code retrieves it at the
    # start of the turn and the speaker starts on it at once, in parallel with the planner, which only
    # judges whether it covers the question (yes / partly / no); code decides the search from that
    # verdict (dialogue.coverage_step). "plan" (B v2): the planner cites it and the speaker waits for
    # the plan. Env VOICE_PLANNER_EVIDENCE overrides.
    planner_evidence: str = "retrieve"
    # B v3: the first turn waits at most this long for the story notes to load into the retriever
    notes_wait_s: float = 0.3

    @classmethod
    def from_agent_config(cls, agent_cfg: dict[str, Any], **overrides: Any) -> VoiceConfig:
        v = agent_cfg.get("voice", {})
        b = (agent_cfg.get("budgets") or {}).get("voice_turn", {})
        arch = os.environ.get("VOICE_ARCHITECTURE") or v.get("architecture") or "single"
        if arch not in ARCHITECTURES:
            raise ValueError(f"voice.architecture must be one of {ARCHITECTURES}, not {arch!r}")
        evidence = os.environ.get("VOICE_PLANNER_EVIDENCE") or v.get("planner_evidence") or "retrieve"
        if evidence not in PLANNER_EVIDENCE:
            raise ValueError(f"voice.planner_evidence must be one of {PLANNER_EVIDENCE}, not {evidence!r}")
        kw: dict[str, Any] = {
            "architecture": arch,
            "planner_speculate": bool(v.get("planner_speculate", True)),
            "planner_evidence": evidence,
            "auto_resume_delay_s": v.get("auto_resume_delay_s", 1.5),
            "idle_end_s": v.get("idle_end_s", 90),
            "quick_search_timeout_s": b.get("quick_search_timeout_s", 3),
            "max_quick_searches": b.get("quick_searches", 2),
            "turn_input_tokens": b.get("input_tokens", 100_000),
            "turn_input_tokens_planner_speaker": b.get("input_tokens_planner_speaker", 200_000),
        }
        kw.update(overrides)
        return cls(**kw)


class _Ended(Exception):
    pass


class VoiceSession:
    def __init__(
        self,
        *,
        session_id: str,
        user_id: Any,
        brief: BriefScript | None,
        packs: list[SourcePack],
        model: ModelClient,
        tools: dict[str, Tool],
        store: SessionStore,
        send: Send,
        tool_ctx: Callable[[TokenBudget], ToolContext],
        tts: TTSProvider | None = None,
        stt: STTProvider | None = None,
        config: VoiceConfig | None = None,
        run_id: str = "live",
        open_questions: str = "",
        citations: CitationIndex | None = None,
        story_set: UserStorySet | None = None,
        note_store: NoteStore | None = None,
        interests: list[Interest] | None = None,
    ):
        self.session_id = session_id
        self.user_id = user_id
        self.brief = brief
        self.packs = packs
        self.model = model
        self.tools = tools
        self.store = store
        self._send = send
        self.tool_ctx = tool_ctx
        self.tts = tts
        self.stt = stt
        self.cfg = config or VoiceConfig()
        self.run_id = run_id
        self.open_questions = open_questions
        # The listener's long-term interests (shown every turn; update_interests replaces the list).
        self.interests: list[Interest] = list(interests or [])
        # The user's stored set (brief + the next best stories) and where shared notes are read.
        # No note store configured: get_story answers from the stored story alone.
        self.story_set = story_set
        self.note_store = note_store
        stored = story_set.stories if story_set else []
        self._stored: dict[str, StoredStory] = {s.story_ref: s for s in stored}

        self.state: SessionState = "READY"
        self.text_mode = False
        self.position: dict[str, Any] | None = None  # last playback {segment_id, offset_ms}
        self.interrupted_at: dict[str, Any] | None = None
        self.brief_completed = False
        # What the conversation is waiting for (open offer, fallback question, stopped): holds the brief.
        self.dialogue = DialogueState()
        # The last thing the listener heard was an answer, not the brief ("say that again" means it).
        self._answer_last = False
        self.furthest_idx = -1
        self.history: list[tuple[str, str]] = []
        self.turn_seq = 0
        self.tts_seq = 0
        self.asked_about: dict[str, int] = {}
        self.ended = False
        self._prefix = prefix_messages(brief, packs, story_set)
        # planner_speaker: the planner's and the speaker's system prompts over the same cached context
        self._plan_prefix: list[Message] = []
        self._speak_prefix: list[Message] = []
        # B v3 (planner_evidence "retrieve"): code retrieves each turn's evidence; the planner judges it
        self.retriever: EvidenceRetriever | None = None
        self._notes_task: asyncio.Task | None = None
        self._last_story: str | None = None  # the story the last answer was about (retrieval focus)
        if self.cfg.architecture == "planner_speaker":
            # CORPUS facts carry short labels (f1, f2, ...): the planner names the answer's evidence by them
            plan_text = (cover_prompt() if self.cfg.planner_evidence == "retrieve" else plan_prompt())[0]
            for name, prompt in (("_plan_prefix", plan_text), ("_speak_prefix", speak_prompt()[0])):
                setattr(self, name, prefix_messages(brief, packs, story_set, prompt=prompt, labels=True))
            if self.cfg.planner_evidence == "retrieve":
                self.retriever = EvidenceRetriever(packs, stored)
        self._last_search_hits = 0  # hits of the last quick_search (0: failed, timed out or empty)
        self._turn_task: asyncio.Task | None = None
        self._resume_task: asyncio.Task | None = None
        self._idle_task: asyncio.Task | None = None
        self._send_lock = asyncio.Lock()
        self._sids = [s.sid for s in brief.sentences] if brief else []
        self.citations = citations or CitationIndex(packs)
        if self.retriever is not None:
            for st in stored:  # retrieved stored summaries are cited as stored:<story>
                self.citations.add_source(
                    stored_cite_id(st.story_ref), st.urls[0] if st.urls else None, None, st.headline
                )
        # planner_speaker: id -> text of everything an answer can rest on (the speaker's EVIDENCE)
        self.evidence = EvidenceIndex(packs)
        # Live log ("under the hood"): off until the client sends debug_subscribe.
        self.debug = False
        self._debug_cost = 0.0
        self._last_applied: list[InterestChange] = []  # the last update_interests call's applied changes
        # An offer a "yes" resolved, until the turn starts its offered call: if that turn is cancelled first
        # (a barge-in, a second "yes", stop), the offer is open again rather than lost.
        self._accepted_offer: Offer | None = None

    @property
    def awaiting_reply(self) -> str | None:
        """What the held brief is waiting on, in words (the open offer's question); None when nothing is
        open. A view of `dialogue` (kept for clients of the old field)."""
        return self.dialogue.hold_text

    @awaiting_reply.setter
    def awaiting_reply(self, question: str | None) -> None:
        """Replaying a recorded conversation: the agent's last turn asked this, with no structured offer."""
        self.dialogue.clear()
        self.dialogue.open_question = question or None

    # ---- plumbing -----------------------------------------------------------------------------------

    async def send(self, msg: Any) -> None:
        async with self._send_lock:
            await self._send(msg)

    async def debug_event(self, kind: str, text: str, **data: Any) -> None:
        """Send a live-log event to this session's own client (only when it subscribed). Never
        include secrets: model names, timings, token counts, costs and the user's own text only."""
        if not self.debug or self.ended:
            return
        try:
            await self.send(DebugMsg(kind=kind, text=text[:500], ts=time.time(), data=data))
        except Exception:  # noqa: BLE001 - the live log must never break the session
            log.debug("debug event dropped", exc_info=True)

    async def set_state(self, state: SessionState) -> None:
        if state == self.state and state != "READY":
            return
        prev = self.state
        self.state = state
        await self.debug_event("state", f"{prev} → {state}", prev=prev, state=state)
        await self.send(StateMsg(state=state, awaiting_reply=self.dialogue.hold_reason is not None))
        if state in ("OPEN_FLOOR", "LISTENING"):
            self._arm_idle()
        elif self._idle_task:
            self._idle_task.cancel()

    def _arm_idle(self) -> None:
        if self._idle_task:
            self._idle_task.cancel()
            self._idle_task = None
        # Stopped (pause control, headphones, a sheet open): the listener resumes when they want; a paused
        # session never ends as idle (it used to stay PLAYING_BRIEF on the server, with no idle timer).
        if self.cfg.idle_end_s > 0 and not self.dialogue.stopped:
            self._idle_task = asyncio.create_task(self._idle_timer())

    async def _idle_timer(self) -> None:
        await asyncio.sleep(self.cfg.idle_end_s)
        await self.end("idle")

    def _story_of(self, sid: str | None) -> str | None:
        if not self.brief or sid not in self._sids:
            return None
        return self.brief.sentences[self._sids.index(sid)].story_ref

    def _current_sid(self) -> str | None:
        pos = self.interrupted_at or self.position
        return pos["segment_id"] if pos else None

    def _valid_story(self, story_id: str | None) -> str | None:
        """Voice tools may only reference stories in this user's brief or stored set (never arbitrary
        ids)."""
        if not story_id:
            return None
        if story_id in self._stored:
            return story_id
        if not self.brief:
            return None
        return story_id if story_id in {s.story_ref for s in self.brief.stories} else None

    def _note_position(self, sid: str | None, offset_ms: int = 0) -> None:
        if sid is None:
            return
        self.position = {"segment_id": sid, "offset_ms": offset_ms}
        if sid in self._sids:
            self.furthest_idx = max(self.furthest_idx, self._sids.index(sid))

    async def _signal(
        self,
        type_: str,
        *,
        story_ref: str | None = None,
        explicit: bool = False,
        strength: float = 1.0,
        turn_id: str | None = None,
        **payload: Any,
    ) -> None:
        await self.store.add_signal(
            {
                "type": type_,
                "story_ref": story_ref,
                "explicit": explicit,
                "strength": strength,
                "turn_id": turn_id,
                "payload": payload,
            }
        )
        extra = f" ({payload['value']})" if "value" in payload else ""
        await self.debug_event(
            "memory",
            f"signal {type_}{' on ' + story_ref if story_ref else ''}{extra}",
            type=type_,
            story_ref=story_ref,
            explicit=explicit,
            strength=strength,
        )

    async def _error(self, code: str, message: str) -> None:
        await self.send(ErrorMsg(code=code, message=message))

    # ---- inbound --------------------------------------------------------------------------------------

    async def handle(self, msg: Any) -> None:
        if self.ended:
            await self._error("session_ended", "this session has ended")
            return
        if self.state in ("OPEN_FLOOR", "LISTENING"):
            self._arm_idle()
        if isinstance(msg, ClientHello):
            await self._on_hello(msg)
        elif isinstance(msg, Playback):
            await self._on_playback(msg)
        elif isinstance(msg, Interrupt):
            await self._on_interrupt(msg)
        elif isinstance(msg, Utterance):
            await self._start_turn(msg.text, msg.end_of_speech_ts)
        elif isinstance(msg, UtteranceAudio):
            await self._on_audio(msg)
        elif isinstance(msg, Control):
            await self._on_control(msg)
        elif isinstance(msg, DebugSubscribe):
            self.debug = msg.enabled
            await self.debug_event(
                "info", f"live log on · session {self.session_id} · state {self.state}", state=self.state
            )

    async def _on_hello(self, msg: ClientHello) -> None:
        if msg.session_id != self.session_id:
            await self._error("bad_session", "session_id does not match this connection")
            return
        self.text_mode = msg.client.get("mode") == "text" or msg.client.get("tts") == "browser"
        await self.store.update_session(client=msg.client)
        self.state = "READY"
        await self.send(StateMsg(state="READY"))
        self._start_notes()

    async def _on_playback(self, msg: Playback) -> None:
        self._note_position(msg.segment_id, msg.offset_ms)
        if (
            msg.completed
            and self._sids
            and msg.segment_id == self._sids[-1]
            and self.state == "PLAYING_BRIEF"
        ):
            self.brief_completed = True
            self.interrupted_at = None
            await self.store.update_session(position=self.position)
            await self.set_state("OPEN_FLOOR")

    async def _on_interrupt(self, msg: Interrupt) -> None:
        was = self.state
        await self.debug_event(
            "info",
            f"interrupt in {was} at {msg.segment_id or '-'} +{msg.offset_ms} ms",
            segment_id=msg.segment_id,
            offset_ms=msg.offset_ms,
        )
        await self._cancel_tasks()
        if was == "PLAYING_BRIEF":
            sid = msg.segment_id or (self.position or {}).get("segment_id")
            if sid:
                self._note_position(sid, msg.offset_ms)
                self.interrupted_at = {"segment_id": sid, "offset_ms": msg.offset_ms}
                await self.store.update_session(position=self.interrupted_at)
        await self.store.add_turn(
            {
                "id": new_id("t"),
                "seq": self._next_seq(),
                "role": "system",
                "action": "interrupt",
                "story_ref": self._story_of(msg.segment_id),
                "playback_pos": {"segment_id": msg.segment_id, "offset_ms": msg.offset_ms, "state": was},
            }
        )
        await self.set_state("LISTENING")

    async def _on_audio(self, msg: UtteranceAudio) -> None:
        if self.stt is None:
            await self._error("stt_unavailable", "server speech-to-text is not configured; use browser STT")
            return
        try:
            text = await self.stt.transcribe(base64.b64decode(msg.data_b64), format=msg.format)
        except SpeechUnavailable as e:
            await self._error("stt_failed", str(e))
            return
        if not text.strip():
            await self._error("stt_empty", "didn't catch that")
            return
        await self.debug_event("heard", f"server STT: {text}", stt="server")
        await self._start_turn(text, msg.end_of_speech_ts, stt="server")

    async def _on_control(self, msg: Control) -> None:
        if msg.action == "end":
            await self.end("natural" if self.brief_completed else "cut_short")
        elif msg.action == "play":
            await self._cancel_tasks()
            start = self._current_sid() if not self.brief_completed else None
            await self._play_from(start or (self._sids[0] if self._sids else None))
        elif msg.action == "resume":
            await self._cancel_tasks()
            await self._resume(immediate=True)
        elif msg.action in ("skip", "next"):
            await self._cancel_tasks()
            self.dialogue.clear()
            await self._skip_story()
        elif msg.action == "stop":
            # The client stopped playback itself (stop control, "stop", headphones pause, a sheet opened):
            # end any turn in flight and hold until the listener resumes.
            await self._stop()

    # ---- brief playback -------------------------------------------------------------------------------

    async def _play_from(self, sid: str | None, *, announce: bool = False, immediate: bool = False) -> None:
        if sid is None or sid not in self._sids:
            self.brief_completed = True
            await self.set_state("OPEN_FLOOR")
            return
        self.interrupted_at = None
        self._answer_last = False
        self.dialogue.clear()
        self._note_position(sid, 0)
        if announce:
            await self.send(ResumeBrief(segment_id=sid, immediate=immediate))
        await self.set_state("PLAYING_BRIEF")
        if self.text_mode and self.brief:
            for s in self.brief.sentences[self._sids.index(sid) :]:
                text, cites = strip_citations(s.text)
                await self.send(
                    TranscriptMsg(role="agent", text=text, turn_id=s.sid, citations=s.cites or cites)
                )

    async def _resume(self, *, immediate: bool = False) -> None:
        self.dialogue.clear()
        sid = (self.interrupted_at or self.position or {}).get("segment_id")
        if sid is None or self.brief_completed:
            await self.set_state("OPEN_FLOOR")
            return
        await self._play_from(sid, announce=True, immediate=immediate)

    async def _skip_story(self) -> None:
        sid = self._current_sid()
        story = self._story_of(sid)
        if story:
            await self._signal("skip", story_ref=story)
        idx = self._sids.index(sid) if sid in self._sids else -1
        nxt = None
        if self.brief:
            for s in self.brief.sentences[idx + 1 :]:
                if s.story_ref and s.story_ref != story:
                    nxt = s.sid
                    break
        await self._play_from(nxt, announce=True, immediate=True)

    # ---- turns ------------------------------------------------------------------------------------------

    def _next_seq(self) -> int:
        self.turn_seq += 1
        return self.turn_seq

    async def _cancel_tasks(self) -> None:
        for t in (self._turn_task, self._resume_task):
            if t and not t.done():
                t.cancel()
                try:
                    await t
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
        self._turn_task = self._resume_task = None
        if self._accepted_offer is not None:
            # The "yes" turn ended before its offered call ran: the offer is still open.
            self.dialogue.open_offer = self._accepted_offer
            self._accepted_offer = None

    async def _start_turn(self, text: str, end_of_speech_ts: float | None, stt: str = "client") -> None:
        if self.state == "PLAYING_BRIEF" and self.interrupted_at is None and self.position:
            self.interrupted_at = dict(self.position)  # implicit interrupt (barge-in)
        await self._cancel_tasks()
        decision = route(text, self.dialogue, after_answer=self._answer_last)
        if isinstance(decision, ControlDecision):
            # A control command ("go on", "skip this one", "start this story again", "stop"): done in code,
            # no model call (VO-11; one router for voice and typed input, Option A item 4).
            if await self._control(decision.action, None, text=text):
                return
            decision = route("", self.dialogue)  # not possible here (e.g. nothing to resume): the model
        plan: TurnPlan | None = None
        note = ""
        asked = ""
        if isinstance(decision, ReplyDecision):
            # A bare yes / no to what is open: resolved here, never sent to the model as a new question.
            plan = plan_reply(decision)
            what = (
                decision.offer.describe() if decision.offer else f"question {self.dialogue.open_question!r}"
            )
            await self.debug_event("info", f'"{text}" = {decision.kind} to {what}'[:300], reply=decision.kind)
            if decision.offer is None and decision.kind == "accept":
                asked = self.dialogue.open_question or ""
        elif isinstance(decision, AnswerDecision):
            planned = self.cfg.architecture == "planner_speaker"
            note = (planner_offer_note if planned else offer_note)(decision.open_offer)
            asked = decision.open_question or ""
        self.dialogue.clear()  # whatever was open is answered (or superseded) by this utterance
        if plan is not None and plan.calls and isinstance(decision, ReplyDecision):
            self._accepted_offer = decision.offer
        self._turn_task = asyncio.create_task(
            self._run_turn(
                text, end_of_speech_ts, plan=plan, note=note or (plan.note if plan else ""), asked=asked
            )
        )

    async def _run_turn(
        self,
        text: str,
        end_of_speech_ts: float | None,
        *,
        plan: TurnPlan | None = None,
        note: str = "",
        asked: str = "",
    ) -> None:
        t0 = time.time()
        turn_id = new_id("t")
        plan = plan or TurnPlan()
        await self.set_state("THINKING")
        target = self._story_of(self._current_sid()) if not self.brief_completed else None
        await self.store.add_turn(
            {
                "id": turn_id + "u",
                "seq": self._next_seq(),
                "role": "user",
                "text": text,
                "story_ref": target,
                "playback_pos": self.interrupted_at,
                "timings": {"end_of_speech_ts": end_of_speech_ts},
            }
        )
        await self.send(TranscriptMsg(role="user", text=text, turn_id=turn_id + "u"))
        await self.debug_event(
            "heard",
            f"heard: {text}",
            turn_id=turn_id,
            eos_lag_ms=int((t0 - end_of_speech_ts) * 1000) if end_of_speech_ts else None,
        )
        self.history.append(("user", text))

        spoken: list[str] = []
        # The same sentences with their [p:...] markers: the history the model sees next turn keeps
        # its citations (it copied uncited history before: 0 of 49 sentences cited, root-cause doc).
        spoken_cited: list[str] = []
        citations: list[str] = []
        nav: list[tuple[str, str | None]] = []
        timings: dict[str, Any] = {}
        n_sent = 0
        story_hits: set[str] = set()
        aborted = False

        audio_on = self.tts is not None and not self.text_mode
        group: list[tuple[int, str]] = []  # said, not yet synthesized: (n, text)
        last_audio: str | None = None  # the last text synthesized (TTS retry context, never read)
        lead = True  # the next sentence is synthesized alone: start of the turn, or after a tool call

        async def send_audio(items: list[tuple[int, str]], context: str | None) -> None:
            """One TTS call for these sentences, sent as one tts_chunk. A refused group falls back to
            one call per sentence; only sentences still refused are reported."""
            nonlocal last_audio
            assert self.tts is not None
            text = " ".join(t for _, t in items)
            n0, n1 = items[0][0], items[-1][0]
            label = f"#{n0}" if n0 == n1 else f"#{n0}-{n1}"
            ts0 = time.time()
            try:
                # Context is for a retry only (never read): a sentence read alone can be refused by the
                # chat-model TTS (ARCH-1).
                audio = await self.tts.synthesize(text, voice=self.cfg.voice, context=context)
            except SpeechMismatch as e:
                if len(items) > 1:
                    await self.debug_event("error", f"TTS refused {label} together; reading them one by one")
                    for i, item in enumerate(items):
                        await send_audio([item], items[i - 1][1] if i else context)
                    return
                log.warning("voice turn %s: TTS would not read %r: %s", turn_id, text[:200], e)
                await self._error("tts_failed", "That sentence couldn't be read aloud; it's on screen.")
                await self.debug_event("error", f"TTS refused a sentence (shown, not spoken): {text[:200]}")
                return
            except SpeechUnavailable as e:
                await self._error("tts_failed", str(e))
                await self.debug_event("error", f"TTS failed: {e}"[:300])
                return
            last_audio = text
            tts_ms = int((time.time() - ts0) * 1000)
            if "first_audio_ms" not in timings:
                timings["first_audio_ms"] = int((time.time() - t0) * 1000)
            await self.debug_event(
                "tts",
                f"TTS {label}: {tts_ms} ms, {len(audio.data) // 1024} KB {audio.format}",
                ms=tts_ms,
                bytes=len(audio.data),
                sentences=len(items),
            )
            self.tts_seq += 1
            await self.send(
                TtsChunk(
                    seq=self.tts_seq,
                    format=audio.format,
                    sentence_id=f"{turn_id}-{n0}",
                    data_b64=base64.b64encode(audio.data).decode(),
                )
            )

        async def flush_audio() -> None:
            """Synthesize the sentences said but not yet voiced (round end, before a tool, turn end)."""
            if not group:
                return
            items = group[:]
            group.clear()  # cleared first: an interrupt mid-call drops them
            await send_audio(items, last_audio)

        async def speak(sentence: str, *, alone: bool = False) -> bool:
            """Say one sentence; False when it was not said (empty, or narration about the listener).
            The transcript line goes out at once; the audio is grouped (see VoiceConfig.tts_group_*).
            `alone`: voice it at once in its own TTS call (the filler before a search)."""
            nonlocal n_sent, lead
            clean, cites = strip_citations(sentence)
            if not clean:
                return False
            clean = spoken_form(clean)
            if is_meta_sentence(clean):
                log.info("voice turn %s: dropped a meta sentence: %r", turn_id, clean[:200])
                await self.debug_event("drop", f"dropped a meta sentence: {clean[:200]}", turn_id=turn_id)
                return False
            if "first_sentence_ms" not in timings:
                timings["first_sentence_ms"] = int((time.time() - t0) * 1000)
                if end_of_speech_ts:
                    timings["eos_to_first_sentence_ms"] = int((time.time() - end_of_speech_ts) * 1000)
                await self.set_state("SPEAKING_ANSWER")
            n_sent += 1
            spoken.append(clean)
            spoken_cited.append(_with_cites(clean, cites))
            citations.extend(c for c in cites if c not in citations)
            sources = self.citations.resolve_many(cites)
            await self.send(
                TranscriptMsg(role="agent", text=clean, turn_id=turn_id, citations=cites, sources=sources)
            )
            names = ", ".join(sorted({c.source or "?" for c in sources}))
            await self.debug_event(
                "speak",
                f"say #{n_sent}: {clean}" + (f"  [{names}]" if names else ""),
                turn_id=turn_id,
                n=n_sent,
                at_ms=int((time.time() - t0) * 1000),
                cites=len(cites),
            )
            if not audio_on:
                return True
            if alone:
                await flush_audio()  # what was said before it plays first
            group.append((n_sent, clean))
            words = sum(len(t.split()) for _, t in group)
            full = len(group) >= self.cfg.tts_group_sentences or words >= self.cfg.tts_group_words
            if alone or lead or full:
                if not alone:
                    lead = False
                await flush_audio()
            return True

        async def release(held: list[str], said: list[str]) -> None:
            for h in held:
                if await speak(h):
                    said.append(h)
            held.clear()

        async def take_rest(held: list[str], said: list[str], splitter: SentenceSplitter) -> None:
            """The splitter's unfinished text is the newest sentence: what was held before it is said."""
            rest = [r for r in splitter.flush() if r.strip()]
            if rest:
                await release(held, said)
                held.extend(rest[-1:])
                for r in rest[:-1]:  # never more than one in practice
                    if await speak(r):
                        said.append(r)

        async def discard_preamble(held: list[str], tool_calls: list[ToolCall]) -> None:
            """Drop the held sentence(s) when the next event is a tool call that acts or looks up: a lookup's
            plan ("Let me look that up."), an action's announcement ("Noted, I'll weight it higher.": an
            action is confirmed only after its result, from the result), or a wind-up before a navigation
            ("Back to the Nvidia story now." before the brief itself says it, live 2026-12-02)."""
            names = [c.name for c in tool_calls]
            if held and "offer" in names and _asks(held[-1]):
                # the offer's own question, said by the session from the offer itself
                await self.debug_event(
                    "drop", f"not said (the offer says it): {held[-1][:200]}", turn_id=turn_id
                )
                held.pop()
            if not held or not any(n in SILENT_BEFORE for n in names):
                return
            for h in held:
                log.info("voice turn %s: dropped the plan before %s: %r", turn_id, ", ".join(names), h[:200])
                note = f"not said (said before {', '.join(names)} ran): {h[:200]}"
                await self.debug_event("drop", note, turn_id=turn_id)
            held.clear()

        messages = turn_messages(
            self._prefix,
            self.history[:-1],
            position_line(self.brief, self._current_sid(), self.brief_completed),
            text,
            self.open_questions,
            render_interests(self.interests),
            asked=asked,
            note=note,
        )
        planner_speaker = self.cfg.architecture == "planner_speaker"
        cap = self.cfg.turn_input_tokens_planner_speaker if planner_speaker else self.cfg.turn_input_tokens
        budget = TokenBudget(input_tokens=cap, searches=self.cfg.max_quick_searches)
        searches = 0
        filler_said = False
        pending_confirm: list[str] = []  # confirmations of this turn's actions, said if the model doesn't
        said_before_next = 0
        offered: Offer | None = None  # an offer the model made this turn (opened once its question is said)
        # every tool run this turn with its result (the planner_speaker speaker's RESULTS)
        ran: list[tuple[ToolCall, str]] = []
        search_hits: list[int] = []  # hits per quick_search run this turn

        async def run_calls(calls: list[ToolCall], said: list[str]) -> list[ActionOutcome]:
            """Run the tool calls of one round (or of the turn plan), in order, and add them and their
            results to the model's messages."""
            nonlocal searches, filler_said, offered
            messages.append(Message(role="assistant", content=" ".join(said), tool_calls=calls))
            outcomes: list[ActionOutcome] = []
            for call in calls:
                sid_arg = self._valid_story(call.arguments.get("story_id") or call.arguments.get("story_ref"))
                if sid_arg:
                    story_hits.add(sid_arg)
                await self.debug_event(
                    "tool",
                    f"tool call {call.name}({_args_summary(call.arguments)})",
                    name=call.name,
                    turn_id=turn_id,
                )
                if call.name == "offer":
                    offer, err = offer_from_args(call.arguments, self._valid_story)
                    if offer is None:
                        result = f"<tool_error>{err}</tool_error>"
                    else:
                        offered = offer.model_copy(update={"turn_id": turn_id})
                        result = (
                            "offer open: your question is spoken for you and the brief waits for their reply."
                            " Say nothing more."
                        )
                elif call.name == "quick_search":
                    if searches >= self.cfg.max_quick_searches:
                        result = "<tool_error>quick_search limit reached for this turn</tool_error>"
                    else:
                        searches += 1
                        if not filler_said:
                            filler_said = True
                            await speak(self.cfg.filler, alone=True)
                        result = await self._quick_search(str(call.arguments.get("query", "")), budget)
                        search_hits.append(self._last_search_hits)
                else:
                    self._last_applied = []
                    result = await self._run_voice_tool(call, turn_id, nav)
                failed = result.startswith("<tool_error>")
                if not failed and call.name in ("quick_search", "get_story"):
                    self.evidence.add_result(result)
                    if self.retriever is not None:
                        self.retriever.add_result(result, self._valid_story(call.arguments.get("story_id")))
                ran.append((call, result))
                if call.name in ACTION_TOOLS:
                    conf = None if failed else confirmation(call.name, call.arguments, self._last_applied)
                    outcomes.append(
                        ActionOutcome(
                            name=call.name,
                            args=call.arguments,
                            ok=not failed,
                            result=result,
                            confirmation=conf,
                        )
                    )
                    if conf:
                        result += (
                            f'\nDone. Tell the listener in one short sentence, for example: "{conf}"'
                            " Then answer anything else they asked."
                        )
                messages.append(Message(role="tool", tool_call_id=call.id, content=result))
            return outcomes

        def b_messages(
            prefix: list[Message], *, reminder: str | None = None, tail: str = ""
        ) -> list[Message]:
            """planner_speaker: the turn's messages over another role's prefix. The planner gets the open
            offer / question; the speaker gets only what to say (and, after a yes, what was done)."""
            for_planner = reminder is not None
            return turn_messages(
                prefix,
                self.history[:-1],
                position_line(self.brief, self._current_sid(), self.brief_completed),
                text,
                self.open_questions,
                render_interests(self.interests),
                asked=asked if for_planner else "",
                note=note if for_planner else (plan.note if plan.calls else ""),
                reminder=reminder,
                tail=tail,
            )

        async def say_from_speaker(
            queue: asyncio.Queue[tuple[str, Any]], allowed: set[str], aliases: dict[str, str] | None = None
        ) -> tuple[int, list[tuple[str, str]]]:
            """Say the speaker's sentences as they arrive. A question is held until the next sentence: one
            that ends the answer is not said (questions are the plan's offers, asked by the session).
            Returns how many sentences were said and the ones that were not (with why). `allowed`: the ids
            of the turn's evidence; citations are counted against it (logged, for the eval)."""
            held: str | None = None
            n_said = 0
            dropped: list[tuple[str, str]] = []

            async def say_one(s: str) -> None:
                nonlocal n_said
                s = speaker_form(unalias(s, aliases or {}))
                why = speaker_violation(s)
                if why:
                    log.info("voice turn %s: speaker sentence not said (%s): %r", turn_id, why, s[:200])
                    await self.debug_event("drop", f"not said ({why}): {s[:200]}", turn_id=turn_id)
                    dropped.append((s, why))
                    return
                if not await speak(s):
                    dropped.append((s, "narration"))
                    return
                n_said += 1
                _, cites = strip_citations(s)
                timings["speaker_sentences"] = timings.get("speaker_sentences", 0) + 1
                if not cites:
                    timings["speaker_uncited"] = timings.get("speaker_uncited", 0) + 1
                elif allowed and any(c not in allowed for c in cites):
                    timings["speaker_cites_outside"] = timings.get("speaker_cites_outside", 0) + 1
                    outside = [c for c in cites if c not in allowed]
                    await self.debug_event("info", f"cited outside the evidence: {outside}"[:300])

            while True:
                kind, val = await queue.get()
                if kind == "error":
                    raise val
                if kind == "end":
                    break
                if held is not None:
                    await say_one(held)
                    held = None
                if _asks(val):
                    held = val
                else:
                    await say_one(val)
            if held is not None:
                log.info("voice turn %s: speaker ended on a question, not said: %r", turn_id, held[:200])
                await self.debug_event("drop", f"not said (a question outside the plan): {held[:200]}")
                dropped.append((held, "a closing question"))
            return n_said, dropped

        def turn_evidence(decision: PlannerDecision) -> list[str]:
            """The answer plan's evidence: its cited ids, else the facts of the story it is about. This
            turn's lookups are added by `speaker_tail` from their results."""
            a = decision.answer
            if a is None:
                return []
            lines, unknown = self.evidence.render(a.cite[:MAX_EVIDENCE])
            if unknown:
                log.info("voice turn %s: plan cites unknown ids %s", turn_id, unknown[:8])
            if not lines and a.story_id:
                lines = self.evidence.story_facts(self._valid_story(a.story_id) or a.story_id)
            return lines

        async def run_planned() -> None:
            """planner_speaker: plan (typed decision) -> code runs it -> the speaker says the answer.

            The planner streams its JSON with control, actions and offer before the answer plan: once those
            are in (the plan's head), code acts on them without waiting for the answer plan. The speaker
            starts once the answer plan has closed in the stream, with the plan's EVIDENCE (cited passages,
            this turn's results) in front of it. A speculative speaker started with the planner is kept only
            when the plan needs no evidence (nothing to run, no cited passage, no story)."""
            nonlocal offered, lead
            spec: tuple[asyncio.Task[None], asyncio.Queue[tuple[str, Any]]] | None = None
            plan_task: asyncio.Task[PlannerDecision | None] | None = None
            evidence: list[str] = []
            try:
                if plan.calls:  # a yes resolved in code: the offered action has run; speak from its result
                    decision = PlannerDecision(intent="accepted", answer=AnswerPlan())
                else:
                    if self.cfg.planner_speculate:
                        spec = self._speaker(
                            b_messages(self._speak_prefix, tail=speculative_tail()), budget, turn_id
                        )
                    p0 = time.time()
                    loop = asyncio.get_running_loop()
                    head_ready: asyncio.Future[PlannerDecision] = loop.create_future()
                    full_ready: asyncio.Future[PlannerDecision] = loop.create_future()
                    plan_task = asyncio.create_task(
                        self._plan(
                            b_messages(self._plan_prefix, reminder=PLAN_REMINDER),
                            budget,
                            turn_id,
                            head_ready,
                            full_ready,
                        )
                    )
                    await asyncio.wait({plan_task, head_ready}, return_when=asyncio.FIRST_COMPLETED)
                    if head_ready.done():
                        head = head_ready.result()
                    else:
                        head = plan_task.result() or PlannerDecision(intent="unparsed", answer=AnswerPlan())
                    timings["plan_head_ms"] = int((time.time() - p0) * 1000)
                    await self.debug_event("info", f"plan: {head.describe()}"[:300], turn_id=turn_id)
                    if head.offer:
                        offer, err = offer_from_args(head.offer, self._valid_story)
                        if offer is None:
                            await self.debug_event("error", f"planner offer rejected: {err}"[:300])
                        else:
                            offered = offer.model_copy(update={"turn_id": turn_id})
                    if spec is not None and (head.control is not None or head.actions):
                        spec[0].cancel()
                        spec = None
                    if head.control is not None:
                        c = head.control
                        if c.action == "stop":
                            self.dialogue.stopped = True
                        else:
                            nav.append((c.action, self._valid_story(c.story_id)))
                        return  # the brief speaks (or waits); nothing is said
                    calls = head.tool_calls()
                    if calls:
                        lead = True
                        outcomes = await run_calls(calls, [])
                        for line in merge_confirmations(outcomes):
                            await speak(line)
                    # The answer plan says what the answer rests on: the speaker waits for it.
                    await asyncio.wait({plan_task, full_ready}, return_when=asyncio.FIRST_COMPLETED)
                    full = full_ready.result() if full_ready.done() else plan_task.result()
                    timings["plan_ms"] = int((time.time() - p0) * 1000)
                    decision = head.model_copy(
                        update={"answer": full.answer if full else (head.answer or AnswerPlan())}
                    )
                    # The speculative speaker's words are kept only when the answer needs no evidence and
                    # nothing ran before it (an offer is asked by code after it; not a choice, where the
                    # plan may want only the question asked).
                    keep = (
                        decision.answer is not None
                        and not decision.needs_evidence
                        and (offered is None or offered.action != "choose")
                    )
                    if spec is not None and not keep:
                        spec[0].cancel()
                        spec = None
                    timings["speculative"] = spec is not None
                    if (
                        decision.answer is not None
                        and calls
                        and "quick_search" not in [c.name for c in calls]
                    ):
                        # a stored story with no note and no search planned: search for it (the planner
                        # can't see get_story's answer before it decides)
                        bare = [c for c, r in ran if c.name == "get_story" and NO_NOTE in r]
                        if bare:
                            ref = str(bare[0].arguments.get("story_ref") or "")
                            query = self._stored[ref].headline if ref in self._stored else text
                            await run_calls(
                                [
                                    ToolCall(
                                        id=f"{turn_id}-gs", name="quick_search", arguments={"query": query}
                                    )
                                ],
                                [],
                            )
                if decision.answer is None:
                    return
                empty = bool(search_hits) and not any(search_hits)
                if empty and offered is None:
                    # nothing found: offer a bookmark, as state (prompt v18's rule, in code)
                    offered = Offer(
                        action="bookmark_question",
                        ask=NOTHING_FOUND_ASK,
                        args={"question": text[:500]},
                        turn_id=turn_id,
                    )
                evidence = turn_evidence(decision)
                timings["evidence_items"] = len(evidence) + sum(
                    1 for c, _ in ran if c.name in ("quick_search", "get_story")
                )

                def tail(note: str = "") -> tuple[str, dict[str, str]]:
                    return speaker_tail(
                        decision,
                        ran,
                        evidence=evidence,
                        said=list(spoken),
                        ask_after=offered.ask if offered else None,
                        nothing_found=empty,
                        note=note,
                    )

                allowed = evidence_ids(
                    evidence + [r for c, r in ran if c.name in ("quick_search", "get_story")]
                )
                aliases: dict[str, str] = {}
                if spec is None:
                    lead = True
                    text_tail, aliases = tail()
                    spec = self._speaker(b_messages(self._speak_prefix, tail=text_tail), budget, turn_id)
                n_said, dropped = await say_from_speaker(spec[1], allowed, aliases)
                if n_said == 0:
                    # Nothing the speaker wrote could be said (an offer, a closing question, tool text, or
                    # nothing at all): the listener is never left with silence. One more try, told why;
                    # then a fact from the evidence, said as written, or a plain "no clear answer".
                    await self.debug_event("info", "speaker said nothing; asking again", turn_id=turn_id)
                    timings["speaker_retry"] = True
                    text_tail, aliases = tail(retry_note(dropped))
                    spec = self._speaker(b_messages(self._speak_prefix, tail=text_tail), budget, turn_id)
                    n_said, _ = await say_from_speaker(spec[1], allowed, aliases)
                if n_said == 0:
                    timings["speaker_fallback"] = True
                    await self.debug_event("info", "speaker said nothing twice; fallback", turn_id=turn_id)
                    await speak(fallback_fact(evidence) or NOTHING_SAID)
            finally:
                for t in (spec[0] if spec else None, plan_task):
                    if t is not None and not t.done():
                        t.cancel()

        async def run_retrieved() -> None:
            """B v3: code retrieves the evidence -> the speaker starts on it at once while the planner
            judges whether it covers the question -> code decides from the verdict (`coverage_step`).

            The speaker's sentences are held (queued, not said) until the verdict is in. The verdict is
            the head of the planner's JSON (control, answer, coverage): on yes / partly / none_needed with
            nothing to control, the held sentences are said at once, while the rest of the plan (search
            query, actions, offer) streams; its actions run and its offer is asked after the answer. On
            no, or control, or nothing to answer, the speaker's words are dropped unheard and the whole
            plan decides: a search, or the CORPUS items it named, and a new speaker on that evidence."""
            nonlocal offered, lead
            assert self.retriever is not None
            spec: tuple[asyncio.Task[None], asyncio.Queue[tuple[str, Any]]] | None = None
            cover_task: asyncio.Task[CoveragePlan | None] | None = None
            empty = False

            async def say_answer(
                ev: list[str], looked: list[tuple[ToolCall, str]], aliases: dict[str, str]
            ) -> None:
                """The speaker's sentences, then (if nothing could be said) one retry, then a fallback."""
                nonlocal spec

                def tail(note: str = "") -> tuple[str, dict[str, str]]:
                    return speaker_tail(
                        None,
                        looked,
                        evidence=ev,
                        said=list(spoken),
                        ask_after=offered.ask if offered else None,
                        nothing_found=empty,
                        note=note,
                        retrieved=True,
                    )

                allowed = evidence_ids(ev + [r for _, r in looked])
                if spec is None:  # search / expand: a new speaker on the evidence it now has
                    text_tail, aliases = tail()
                    spec = self._speaker(b_messages(self._speak_prefix, tail=text_tail), budget, turn_id)
                n_said, dropped = await say_from_speaker(spec[1], allowed, aliases)
                if n_said == 0:
                    await self.debug_event("info", "speaker said nothing; asking again", turn_id=turn_id)
                    timings["speaker_retry"] = True
                    text_tail, aliases = tail(retry_note(dropped))
                    spec = self._speaker(b_messages(self._speak_prefix, tail=text_tail), budget, turn_id)
                    n_said, _ = await say_from_speaker(spec[1], allowed, aliases)
                if n_said == 0:
                    timings["speaker_fallback"] = True
                    await self.debug_event("info", "speaker said nothing twice; fallback", turn_id=turn_id)
                    await speak(fallback_fact(ev) or NOTHING_SAID)

            async def decided(cp: CoveragePlan, also_lines: list[str]) -> str:
                """Log the verdict -> step, open the plan's offer, run its actions (confirmed by code)."""
                nonlocal offered, lead
                step, why = coverage_step(cp, also_known=bool(also_lines))
                timings["coverage"] = cp.coverage
                timings["step"] = step
                log.info("voice turn %s: coverage %s -> %s (%s)", turn_id, cp.coverage, step, why)
                await self.debug_event(
                    "info", f"coverage: {cp.describe()} -> {step} ({why})"[:400], turn_id=turn_id, step=step
                )
                if cp.offer:
                    offer, err = offer_from_args(cp.offer, self._valid_story)
                    if offer is None:
                        await self.debug_event("error", f"planner offer rejected: {err}"[:300])
                    else:
                        offered = offer.model_copy(update={"turn_id": turn_id})
                if step == "answer_offer" and offered is None:
                    offered = Offer(
                        action="quick_search",
                        ask=SEARCH_OFFER_ASK,
                        args={"query": (cp.search or text)[:500]},
                        turn_id=turn_id,
                    )
                calls = cp.tool_calls() if step != "control" else []
                if calls:
                    lead = True
                    for line in merge_confirmations(await run_calls(calls, [])):
                        await speak(line)
                return step

            try:
                r0 = time.time()
                if self._notes_task is None:
                    self._start_notes()
                if self._notes_task is not None and not self._notes_task.done():
                    await asyncio.wait({self._notes_task}, timeout=self.cfg.notes_wait_s)
                focus = self._last_story if self._answer_last else None
                focus = focus or (self._story_of(self._current_sid()) if not self.brief_completed else None)
                context = [strip_citations(t)[0] for _, t in self.history[:-1][-2:]]
                items = self.retriever.retrieve(text, context, focus)
                evidence = [it.line for it in items]
                if items:
                    self._last_story = items[0].story_ref
                timings["retrieve_ms"] = int((time.time() - r0) * 1000)
                timings["evidence_items"] = len(evidence)
                await self.debug_event(
                    "info",
                    f"retrieved {len(items)} items (focus {focus}): "
                    + ", ".join(f"{it.kind}:{it.id[:30]}" for it in items[:10]),
                    turn_id=turn_id,
                )
                meta: dict[str, float] = {}
                spk_tail, aliases = speaker_tail(None, [], evidence=evidence, retrieved=True)
                spec = self._speaker(b_messages(self._speak_prefix, tail=spk_tail), budget, turn_id, meta)
                p0 = time.time()
                loop = asyncio.get_running_loop()
                head_f: asyncio.Future[CoveragePlan] = loop.create_future()
                full_f: asyncio.Future[CoveragePlan] = loop.create_future()
                cover_task = asyncio.create_task(
                    self._cover(
                        b_messages(self._plan_prefix, reminder=PLAN_REMINDER, tail=coverage_tail(evidence)),
                        budget,
                        turn_id,
                        head_f,
                        full_f,
                    )
                )
                await asyncio.wait({cover_task, head_f}, return_when=asyncio.FIRST_COMPLETED)
                head = head_f.result() if head_f.done() else cover_task.result()
                verdict_at = time.time()
                timings["verdict_ms"] = int((verdict_at - p0) * 1000)
                if head is None:  # unreadable verdict: the speaker's evidence-bound answer is said
                    head = CoveragePlan(intent="unparsed")
                asked_first = bool(head.offer) and (head.offer or {}).get("action") == "quick_search"
                if (
                    head.control is None
                    and head.answer
                    and (head.coverage in ("yes", "none_needed", "partly") or asked_first)
                ):
                    # The evidence answers it (or most of it): the held sentences are said now.
                    first_at = meta.get("first_at")
                    timings["hold_ms"] = int((verdict_at - first_at) * 1000) if first_at else 0
                    await say_answer(evidence, [], aliases)
                    await asyncio.wait({cover_task, full_f}, return_when=asyncio.FIRST_COMPLETED)
                    cp = full_f.result() if full_f.done() else (cover_task.result() or head)
                    await decided(cp, [])
                    return
                # Not answered by the evidence, control or no answer: the whole plan decides. The held
                # sentences are said only if it is an asked-first offer (answer what you can, then ask).
                await asyncio.wait({cover_task, full_f}, return_when=asyncio.FIRST_COMPLETED)
                cp = full_f.result() if full_f.done() else (cover_task.result() or head)
                also_lines, _ = self.evidence.render(cp.also)
                also_lines = [x for x in also_lines if x not in evidence]
                step = await decided(cp, also_lines)
                if step in ("answer", "answer_offer"):
                    await say_answer(evidence, [], aliases)
                    return
                spec[0].cancel()
                spec = None
                if step == "control":
                    assert cp.control is not None
                    if cp.control.action == "stop":
                        self.dialogue.stopped = True
                    else:
                        nav.append((cp.control.action, self._valid_story(cp.control.story_id)))
                    return
                if step == "act":
                    return
                if step == "search":
                    lead = True
                    query = (cp.search or text)[:500]
                    await run_calls(
                        [ToolCall(id=f"{turn_id}-cs", name="quick_search", arguments={"query": query})], []
                    )
                    empty = bool(search_hits) and not any(search_hits)
                    if empty and offered is None:
                        offered = Offer(
                            action="bookmark_question",
                            ask=NOTHING_FOUND_ASK,
                            args={"question": text[:500]},
                            turn_id=turn_id,
                        )
                lead = True
                looked = [(c, r) for c, r in ran if c.name in ("quick_search", "get_story")]
                await say_answer(evidence + also_lines, looked, {})
            finally:
                for t in (spec[0] if spec else None, cover_task):
                    if t is not None and not t.done():
                        t.cancel()

        try:
            call_model = plan.call_model
            if plan.calls:  # decided before the model: e.g. the action the listener just said yes to
                self._accepted_offer = None  # running it: from here the offer is resolved
                planned = await run_calls(plan.calls, [])
                pending_confirm = merge_confirmations(planned)
                said_before_next = n_sent
                lead = True
                if any(not o.ok for o in planned):
                    call_model = True  # a failed action is never confirmed: the model says what happened
            for line in plan.say:
                await speak(line)
            if planner_speaker and call_model:
                if self.retriever is not None and not plan.calls:
                    await run_retrieved()
                else:
                    await run_planned()
            for round_no in range(self.cfg.max_tool_rounds if call_model and not planner_speaker else 0):
                req = ChatRequest(
                    role="voice.turn",
                    messages=messages,
                    tools=VOICE_TOOLS,
                    max_output_tokens=700,  # room for a fuller "tell me more" answer (voice.turn v3)
                    budget=budget,
                    trace=TraceCtx(run_id=self.run_id, user_id=self.user_id, role="voice.turn", step=turn_id),
                    cache_namespace=self.run_id,
                )
                splitter = SentenceSplitter()
                round_said: list[str] = []  # what was actually said this round (the model's history)
                calls: list[ToolCall] = []
                rt0 = time.time()
                first_ms: int | None = None
                # Each finished sentence waits for the model's next event (ARCH-1): more text means it was
                # part of the answer and is said; a lookup tool call means it was the plan for that call
                # ("Let me look that up.") and is dropped. Costs only the gap to the next token.
                held: list[str] = []
                # Text streamed after a tool call in the same round: said only once the round is known
                # not to act (an action's "Done, I've added it." would otherwise be said before it ran).
                after_call: list[str] = []
                streamed_call = False
                async for ev in self.model.stream(req):
                    if first_ms is None and ev.type in ("text_delta", "tool_call"):
                        first_ms = int((time.time() - rt0) * 1000)
                    if ev.type == "done" and ev.response:
                        await self._debug_model(ev.response, round_no, first_ms)
                    if ev.type == "text_delta" and ev.text:
                        for s in splitter.feed(ev.text):
                            if calls:
                                after_call.append(s)
                                continue
                            await release(held, round_said)
                            held.append(s)
                    elif ev.type == "tool_call" and ev.tool_call:
                        if calls:
                            after_call.extend(r for r in splitter.flush() if r.strip())
                        else:
                            await take_rest(held, round_said, splitter)
                        await discard_preamble(held, [ev.tool_call])
                        calls.append(ev.tool_call)
                        streamed_call = True
                    elif ev.type == "done" and ev.response:
                        if "ttft_ms" not in timings:
                            timings["model_latency_ms"] = ev.response.latency_ms
                        for c in ev.response.tool_calls:
                            if all(c.id != x.id for x in calls):
                                calls.append(c)
                    elif ev.type == "error":
                        raise RuntimeError(ev.error or "model error")
                if streamed_call:
                    after_call.extend(r for r in splitter.flush() if r.strip())
                else:
                    await take_rest(held, round_said, splitter)
                await discard_preamble(held, calls)
                await release(held, round_said)
                if after_call:
                    if any(c.name == "offer" for c in calls):
                        after_call = [a for a in after_call if not _asks(a)]  # the offer's question is said
                    if any(c.name in SILENT_BEFORE for c in calls):
                        for a in after_call:
                            await self.debug_event("drop", f"not said (after {calls[0].name}): {a[:200]}")
                    else:
                        for a in after_call:
                            if await speak(a):
                                round_said.append(a)
                await flush_audio()  # the round's audio goes out before any tool runs
                if not calls:
                    break
                lead = True  # a tool call is a pause: the next sentence is voiced alone again
                outcomes = await run_calls(calls, round_said)
                if nav:  # the brief speaks next, at once (immediate resume): nothing more is said
                    break
                # The next round speaks after the results: it confirms what was done and answers anything
                # else they asked. If it says nothing (or there is no next round: an offer in the same
                # round), the confirmations derived from the results are said.
                pending_confirm = merge_confirmations(outcomes) or pending_confirm
                said_before_next = n_sent
                if offered is not None:
                    break
            if pending_confirm and n_sent == said_before_next:
                for line in pending_confirm:
                    await speak(line)
            if offered is not None:
                # The offer is open once its question has been said: from now on the brief waits for the
                # reply, and a bare yes / no is resolved against it in code.
                await speak(offered.ask)
                self.dialogue.open_offer = offered
                await self.debug_event(
                    "info", f"offer open: {offered.describe()}"[:300], offer=offered.action
                )
        except asyncio.CancelledError:
            aborted = True
            raise
        except BudgetExceeded:
            await speak("Sorry, I can't look into that right now.")
        except Exception as e:  # noqa: BLE001
            log.exception("voice turn failed")
            await self._error("turn_failed", type(e).__name__)
            await self.debug_event("error", f"turn failed: {type(e).__name__}")
            if not spoken:
                await speak("Sorry, something went wrong there.")
        finally:
            if not aborted:
                await flush_audio()  # the last group (an interrupted turn just drops it)
            timings["total_ms"] = int((time.time() - t0) * 1000)
            if not aborted:
                first = timings.get("first_sentence_ms")
                await self.debug_event(
                    "info",
                    f"turn done: {n_sent} sentences in {timings['total_ms']} ms"
                    + (f", first after {first} ms" if first is not None else ""),
                    turn_id=turn_id,
                    **timings,
                )
            answer = " ".join(spoken)
            if answer:
                self.history.append(("agent", " ".join(spoken_cited)))
                self._answer_last = True
            # Fallback only (the state is the open offer): an answer whose last sentence asks the listener
            # something but opened no offer still holds the brief, so a question is never talked over.
            if (
                not aborted
                and self.dialogue.open_offer is None
                and self.cfg.question_hold_fallback
                and not planner_speaker  # B: a question is an offer in the plan, never inferred
                and spoken
                and _asks(spoken[-1])
            ):
                self.dialogue.open_question = spoken[-1].strip()
                await self.debug_event("info", f"fallback hold (question, no offer): {spoken[-1][:200]}")
            await asyncio.shield(
                self._finish_turn(turn_id, answer, citations, timings, aborted, target, story_hits)
            )
        await self._after_turn(nav)

    async def _finish_turn(
        self,
        turn_id: str,
        answer: str,
        citations: list[str],
        timings: dict[str, Any],
        aborted: bool,
        target: str | None,
        story_hits: set[str],
    ) -> None:
        await self.store.add_turn(
            {
                "id": turn_id,
                "seq": self._next_seq(),
                "role": "agent",
                "text": answer,
                "citations": citations,
                "action": "interrupted" if aborted else "answer",
                "story_ref": target,
                "timings": timings,
            }
        )
        for story in story_hits or ({target} if target else set()):
            n = self.asked_about.get(story, 0)
            self.asked_about[story] = n + 1
            await self._signal("dive" if n == 0 else "followup", story_ref=story, turn_id=turn_id)

    async def _after_turn(self, nav: list[tuple[str, str | None]]) -> None:
        for action, story in nav:
            if await self._navigate(action, story):  # type: ignore[arg-type]
                return
        if self.interrupted_at and not self.brief_completed:
            if self.dialogue.hold_reason is not None:
                # Something is open (an offer, or a fallback question): hold the brief until the listener
                # answers, says "go on", or resumes it themselves (VO-11; live 2026-12-01 run 2: "Sure"
                # landed as an interruption of the next story because the brief had already resumed).
                await self.debug_event(
                    "info",
                    f"brief held ({self.dialogue.hold_reason}): {(self.dialogue.hold_text or '')[:120]}",
                    hold=self.dialogue.hold_reason,
                )
                await self.set_state("OPEN_FLOOR")
            elif self.cfg.auto_resume:
                await self.set_state("OPEN_FLOOR")
                self._resume_task = asyncio.create_task(self._auto_resume())
            else:
                await self.set_state("OPEN_FLOOR")
        else:
            await self.set_state("OPEN_FLOOR")

    async def _control(self, action: ControlAction, story: str | None, *, text: str | None = None) -> bool:
        """Run a control command decided by the router. False when it can't apply here (nothing to resume,
        no brief): the utterance then goes to the model."""
        if action != "stop" and action != "end_session" and not self._can_navigate(action):
            return False
        await self.debug_event(
            "info", f'"{text}" taken as {action}' if text else f"control {action}", control=action
        )
        if text is not None:
            turn_id = new_id("t")
            self.history.append(("user", text))
            await self.store.add_turn(
                {
                    "id": turn_id + "u",
                    "seq": self._next_seq(),
                    "role": "user",
                    "text": text,
                    "action": f"control:{action}",
                    "story_ref": self._story_of(self._current_sid()),
                    "playback_pos": self.interrupted_at,
                }
            )
            await self.send(TranscriptMsg(role="user", text=text, turn_id=turn_id + "u"))
        if action == "stop":
            await self._stop()
            return True
        return await self._navigate(action, story)

    def _can_navigate(self, action: str) -> bool:
        if not self.brief or self.brief_completed:
            return False
        if action == "resume_brief":
            return self.interrupted_at is not None
        return self._current_sid() is not None

    async def _stop(self) -> None:
        """The listener stopped: cancel what's running, keep the position, resume only when asked. An open
        offer stays open (stopping, or opening the menu, does not answer it: a later "yes" still runs it)."""
        await self._cancel_tasks()
        if self.state == "PLAYING_BRIEF" and self.interrupted_at is None and self.position:
            self.interrupted_at = dict(self.position)
            await self.store.update_session(position=self.interrupted_at)
        self.dialogue.stopped = True
        self._arm_idle()  # cancels the idle timer: it may already be armed when the state is unchanged
        await self.set_state("OPEN_FLOOR")

    async def _navigate(self, action: str, story: str | None) -> bool:
        """Brief navigation, whoever decided it (the router, the model's navigate call, a client control).
        The listener asked for it: the client plays it at once (`resume_brief.immediate`)."""
        self.dialogue.clear()
        if action == "end_session":
            await self.end("natural" if self.brief_completed else "cut_short")
            return True
        if action == "resume_brief":
            await self._resume(immediate=True)
            return True
        if action in ("skip_story", "next_story"):
            if story and self.brief:
                first = next((s.sid for s in self.brief.sentences if s.story_ref == story), None)
                self.interrupted_at = {"segment_id": first, "offset_ms": 0} if first else self.interrupted_at
            await self._skip_story() if action == "skip_story" else await self._next_story(story)
            return True
        if action == "previous_story":
            await self._previous_story()
            return True
        if action == "repeat":
            sid = self._current_sid()
            story_ref = story or self._story_of(sid)
            first = (
                next((s.sid for s in self.brief.sentences if s.story_ref == story_ref), sid)
                if self.brief
                else sid
            )
            await self._play_from(first, announce=True, immediate=True)
            return True
        return False

    async def _previous_story(self) -> None:
        sid = self._current_sid()
        story = self._story_of(sid)
        if not self.brief or sid not in self._sids:
            await self._resume(immediate=True)
            return
        refs: list[str] = []
        for x in self.brief.sentences[: self._sids.index(sid)]:
            if x.story_ref and x.story_ref != story and x.story_ref not in refs:
                refs.append(x.story_ref)
        target = refs[-1] if refs else story
        first = next((x.sid for x in self.brief.sentences if x.story_ref == target), sid)
        await self._play_from(first, announce=True, immediate=True)

    async def _next_story(self, story: str | None) -> None:
        if story and self.brief:
            first = next((s.sid for s in self.brief.sentences if s.story_ref == story), None)
            if first:
                await self._play_from(first, announce=True, immediate=True)
                return
        await self._skip_story()

    async def _auto_resume(self) -> None:
        await asyncio.sleep(self.cfg.auto_resume_delay_s)
        await self._resume()

    # ---- tools ------------------------------------------------------------------------------------------

    async def _quick_search(self, query: str, budget: TokenBudget) -> str:
        tool = self.tools.get("search")
        if tool is None or not query:
            return "<tool_error>search unavailable</tool_error>"
        ctx = self.tool_ctx(budget)
        q0 = time.time()
        self._last_search_hits = 0
        try:
            r = await asyncio.wait_for(tool(ctx, query=query, max_results=5), self.cfg.quick_search_timeout_s)
        except TimeoutError:
            await self.debug_event("tool", f"search {query!r}: timed out", query=query)
            return (
                "<tool_error>search timed out; answer without it or offer to bookmark the question"
                "</tool_error>"
            )
        ms = int((time.time() - q0) * 1000)
        if r.ok and isinstance(r.data, SearchResult):
            self._last_search_hits = len(r.data.hits)
            self.citations.add_hits(r.data.hits)
            await self.debug_event(
                "tool",
                f"search {query!r}: {len(r.data.hits)} hits in {ms} ms",
                query=query,
                hits=len(r.data.hits),
                ms=ms,
            )
        else:
            await self.debug_event("tool", f"search {query!r}: failed in {ms} ms ({(r.error or '')[:120]})")
        return r.as_untrusted_text()

    async def _debug_model(
        self, resp: Any, round_: int, first_ms: int | None, role: str = "voice.turn"
    ) -> None:
        if not self.debug:
            return
        u = resp.usage
        cost = u.cost_usd or 0.0
        self._debug_cost += cost
        await self.debug_event(
            "model",
            f"{role} round {round_ + 1}: {resp.model} · {resp.latency_ms} ms"
            + (f" (first token {first_ms} ms)" if first_ms is not None else "")
            + f" · {u.tokens_in} in ({u.tokens_cached} cached) / {u.tokens_out} out"
            + f" · ${cost:.4f} (session ${self._debug_cost:.4f})"
            + (f" · {len(resp.tool_calls)} tool call(s)" if resp.tool_calls else ""),
            role=role,
            model=resp.model,
            provider=resp.provider,
            latency_ms=resp.latency_ms,
            first_ms=first_ms,
            tokens_in=u.tokens_in,
            tokens_out=u.tokens_out,
            tokens_cached=u.tokens_cached,
            cost_usd=cost,
            cached=resp.cached,
        )

    # ---- planner_speaker (Option B) ---------------------------------------------------------------------

    def _trace(self, role: str, turn_id: str) -> TraceCtx:
        return TraceCtx(run_id=self.run_id, user_id=self.user_id, role=role, step=turn_id)

    async def _plan(
        self,
        messages: list[Message],
        budget: TokenBudget,
        turn_id: str,
        head: asyncio.Future[PlannerDecision] | None = None,
        full: asyncio.Future[PlannerDecision] | None = None,
    ) -> PlannerDecision | None:
        """The planner's decision for this turn (None when its output can't be read: the caller answers).
        `head` gets the decision without its answer plan as soon as control, actions and offer have
        streamed (`plan_head`); `full` gets the whole decision as soon as its JSON object has closed
        (`plan_complete`), before the stream's end."""
        req = ChatRequest(
            role="voice.plan",
            messages=messages,
            max_output_tokens=500,
            budget=budget,
            trace=self._trace("voice.plan", turn_id),
            cache_namespace=self.run_id,
        )
        text = ""
        t0 = time.time()
        first_ms: int | None = None
        async for ev in self.model.stream(req):
            if ev.type == "text_delta" and ev.text:
                first_ms = first_ms if first_ms is not None else int((time.time() - t0) * 1000)
                text += ev.text
                if head is not None and not head.done():
                    h = plan_head(text)
                    if h is not None:
                        head.set_result(h)
                if full is not None and not full.done() and "}" in ev.text:
                    d = plan_complete(text)
                    if d is not None:
                        if head is not None and not head.done():
                            head.set_result(d)
                        full.set_result(d)
            elif ev.type == "done" and ev.response:
                text = text or ev.response.content
                await self._debug_model(ev.response, 0, first_ms, role="voice.plan")
            elif ev.type == "error":
                raise RuntimeError(ev.error or "planner error")
        decision, err = parse_plan(text)
        await self.debug_event("info", f"planner output: {text}"[:500], turn_id=turn_id)
        if decision is None:
            log.warning("voice turn %s: planner output unusable (%s): %r", turn_id, err, text[:300])
            await self.debug_event("error", f"planner output unusable ({err}); answering"[:300])
        return decision

    async def _cover(
        self,
        messages: list[Message],
        budget: TokenBudget,
        turn_id: str,
        head: asyncio.Future[CoveragePlan] | None = None,
        full: asyncio.Future[CoveragePlan] | None = None,
    ) -> CoveragePlan | None:
        """B v3: the planner's coverage verdict and actions (None when its output can't be read). `head`
        gets the verdict (control, answer, coverage) as soon as those keys have streamed (`coverage_head`);
        `full` the whole plan as soon as its JSON object has closed, before the stream's end."""
        req = ChatRequest(
            role="voice.plan",
            messages=messages,
            max_output_tokens=400,
            budget=budget,
            trace=self._trace("voice.plan", turn_id),
            cache_namespace=self.run_id,
        )
        text = ""
        t0 = time.time()
        first_ms: int | None = None
        async for ev in self.model.stream(req):
            if ev.type == "text_delta" and ev.text:
                first_ms = first_ms if first_ms is not None else int((time.time() - t0) * 1000)
                text += ev.text
                if head is not None and not head.done():
                    h = coverage_head(text)
                    if h is not None:
                        head.set_result(h)
                if full is not None and not full.done() and "}" in ev.text:
                    d = coverage_complete(text)
                    if d is not None:
                        if head is not None and not head.done():
                            head.set_result(d)
                        full.set_result(d)
            elif ev.type == "done" and ev.response:
                text = text or ev.response.content
                await self._debug_model(ev.response, 0, first_ms, role="voice.plan")
            elif ev.type == "error":
                raise RuntimeError(ev.error or "planner error")
        await self.debug_event("info", f"planner output: {text}"[:500], turn_id=turn_id)
        decision, err = parse_coverage(text)
        if decision is None:
            log.warning("voice turn %s: planner output unusable (%s): %r", turn_id, err, text[:300])
            await self.debug_event("error", f"planner output unusable ({err}); answering"[:300])
        return decision

    def _start_notes(self) -> None:
        """B v3: load the stored stories' notes into the retriever in the background (once)."""
        if self.retriever is None or self.note_store is None or self._notes_task is not None:
            return
        try:
            self._notes_task = asyncio.create_task(self._load_notes())
        except RuntimeError:  # no running loop (constructed outside one)
            self._notes_task = None

    async def _load_notes(self) -> None:
        assert self.retriever is not None and self.note_store is not None
        refs = [ref for ref, st in self._stored.items() if st.note_status == "shared"]
        store = self.note_store

        async def one(ref: str) -> None:
            try:
                note = await store.get(ref)
            except Exception:  # noqa: BLE001 - a note read must never break the session
                log.warning("note store read failed for %s", ref, exc_info=True)
                return
            if note is not None and self.retriever is not None:
                self._register_note(ref, note)
                self.retriever.add_note(note)

        await asyncio.gather(*(one(r) for r in refs))

    def _register_note(self, ref: str, note: Any) -> None:
        """Citations for a note's facts (note:<story>:<n> -> the fact's source)."""
        ok = {src.url: src.outlet for src in note.sources if src.status in ("ok", "snippet")}
        for i, f in enumerate(note.facts):
            url = next((u for u in f.source_urls if u in ok), f.source_urls[0] if f.source_urls else None)
            self.citations.add_source(note_cite_id(ref, i), url, ok.get(url or ""), note.headline)

    def _speaker(
        self,
        messages: list[Message],
        budget: TokenBudget,
        turn_id: str,
        meta: dict[str, float] | None = None,
    ) -> tuple[asyncio.Task[None], asyncio.Queue[tuple[str, Any]]]:
        """Start the speaker (no tools): its sentences go to the queue as ("s", text), then ("end", None);
        a failure as ("error", exc). `meta["first_at"]`: when its first sentence was ready."""
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        req = ChatRequest(
            role="voice.speak",
            messages=messages,
            max_output_tokens=700,
            budget=budget,
            trace=self._trace("voice.speak", turn_id),
            cache_namespace=self.run_id,
        )

        async def run() -> None:
            splitter = SentenceSplitter()
            t0 = time.time()
            first_ms: int | None = None
            try:
                async for ev in self.model.stream(req):
                    if ev.type == "text_delta" and ev.text:
                        first_ms = first_ms if first_ms is not None else int((time.time() - t0) * 1000)
                        for s in splitter.feed(ev.text):
                            if meta is not None and "first_at" not in meta:
                                meta["first_at"] = time.time()
                            queue.put_nowait(("s", s))
                    elif ev.type == "done" and ev.response:
                        await self._debug_model(ev.response, 0, first_ms, role="voice.speak")
                    elif ev.type == "error":
                        raise RuntimeError(ev.error or "speaker error")
                for r in splitter.flush():
                    if r.strip():
                        if meta is not None and "first_at" not in meta:
                            meta["first_at"] = time.time()
                        queue.put_nowait(("s", r))
                queue.put_nowait(("end", None))
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - handed to the turn, which reports it
                queue.put_nowait(("error", e))

        return asyncio.create_task(run()), queue

    async def _get_story(self, ref: str) -> str:
        """L2: the shared note for a stored story, else the stored story's own headline, summary and
        links (flagged as "no detail stored" so the model falls back to quick_search)."""
        story = self._stored.get(ref)
        if story is None and self._valid_story(ref) is None:
            bad = ref[:40]
            return f"<tool_error>unknown story_ref {bad!r}: use one from the STORED STORIES list</tool_error>"
        note = None
        if self.note_store is not None and (story is None or story.note_status == "shared"):
            try:
                note = await self.note_store.get(ref)
            except Exception:  # noqa: BLE001 - a note read must never break the turn
                log.warning("note store read failed for %s", ref, exc_info=True)
        if note is not None:
            self._register_note(ref, note)
            await self.debug_event("tool", f"get_story {ref}: note with {len(note.facts)} facts", ref=ref)
            return render_note(note)
        if story is None:  # a brief story missing from the stored set (old briefs): no detail here
            stories = self.brief.stories if self.brief else []
            head = next((s.headline for s in stories if s.story_ref == ref), ref)
            story = StoredStory(story_ref=ref, rank=1, headline=head, in_brief=True)
        self.citations.add_source(
            stored_cite_id(ref), story.urls[0] if story.urls else None, None, story.headline
        )
        await self.debug_event("tool", f"get_story {ref}: no note stored; headline and summary only", ref=ref)
        return render_stored_fallback(story, in_corpus=any(p.story_ref == ref for p in self.packs))

    async def _run_voice_tool(self, call: ToolCall, turn_id: str, nav: list[tuple[str, str | None]]) -> str:
        a = call.arguments
        if call.name == "get_story":
            ref = str(a.get("story_ref") or a.get("story_id") or "").strip()
            if not ref:
                return "<tool_error>story_ref is required</tool_error>"
            return await self._get_story(ref)
        story = self._valid_story(a.get("story_id"))
        if a.get("story_id") and story is None:
            bad = str(a.get("story_id"))[:40]
            return f"<tool_error>unknown story_id {bad!r}: use one from the brief or stored list</tool_error>"
        if call.name == "bookmark_question":
            q = str(a.get("question", "")).strip()
            if not q:
                return "<tool_error>question is required</tool_error>"
            story = story or self._story_of(self._current_sid())
            qid = await self.store.create_question(
                q[:500], story, {"session_id": self.session_id, "turn_id": turn_id}
            )
            await self._signal("bookmark", story_ref=story, explicit=True, turn_id=turn_id, question_id=qid)
            await self.send(BookmarkCreated(question_id=qid))
            return "bookmarked; it will be researched before the next brief"
        if call.name == "save_for_later":
            if story is None:
                return "<tool_error>story_id is required</tool_error>"
            await self.store.save_item(story)
            await self._signal("save_for_later", story_ref=story, explicit=True, turn_id=turn_id)
            return "saved"
        if call.name == "note_preference":
            kind = a.get("kind")
            if kind not in PREFERENCE_KINDS:
                return f"<tool_error>kind must be one of {PREFERENCE_KINDS}</tool_error>"
            value = str(a.get("value", ""))[:200]
            if kind == "time_available":
                secs = _seconds(value)
                if secs:
                    await self.store.update_session(time_available_s=secs)
            await self._signal(kind, explicit=True, turn_id=turn_id, value=value)
            return "noted"
        if call.name == "update_interests":
            return await self._update_interests(a.get("changes"), turn_id)
        if call.name == "session_feedback":
            text = " ".join(str(a.get("text", "")).split())[:FEEDBACK_MAX_TEXT]
            if not text:
                return "<tool_error>text is required: the listener's feedback in their own words</tool_error>"
            row = await self.store.add_feedback(text, story, self.brief.brief_id if self.brief else None)
            topic = row.get("topic")
            await self.debug_event(
                "tool",
                f"feedback saved{' (' + topic + ')' if topic else ''}: {text[:200]}",
                name="session_feedback",
                feedback_id=row.get("id"),
                topic=topic,
                story_ref=story,
                turn_id=turn_id,
            )
            return "feedback saved"
        if call.name == "navigate":
            action = a.get("action")
            if action not in NAV_ACTIONS:
                return f"<tool_error>action must be one of {NAV_ACTIONS}</tool_error>"
            nav.append((action, story))
            return "ok"
        return f"<tool_error>unknown tool {call.name}</tool_error>"

    async def _update_interests(self, raw: Any, turn_id: str) -> str:
        if not isinstance(raw, list) or not raw:
            return "<tool_error>changes must be a non-empty list of {op, label}</tool_error>"
        changes: list[InterestChange] = []
        for c in raw[:MAX_INTEREST_CHANGES]:
            if not isinstance(c, dict) or c.get("op") not in INTEREST_OPS:
                return f"<tool_error>each change needs op (one of {INTEREST_OPS}) and label</tool_error>"
            label = " ".join(str(c.get("label") or "").split())[:200]
            if not label and not c.get("interest_id"):
                return "<tool_error>each change needs a label (or an interest_id)</tool_error>"
            kind = c.get("kind") if c.get("kind") in ("topic", "entity", "keep_posted") else "topic"
            story = self._valid_story(c.get("story_id"))
            if c.get("story_id") and story is None:
                bad = str(c.get("story_id"))[:40]
                return (
                    f"<tool_error>unknown story_id {bad!r}: use one from the brief or stored list"
                    "</tool_error>"
                )
            changes.append(
                InterestChange(
                    op=c["op"],
                    label=label,
                    interest_id=str(c["interest_id"])[:80] if c.get("interest_id") else None,
                    kind=kind,
                    subtopic=str(c["subtopic"])[:80] if c.get("subtopic") else None,
                    story_ref=story,
                )
            )
        try:
            applied, interests = await self.store.update_interests(changes, turn_id)
        except Exception:  # noqa: BLE001 - a failed write must not break the turn
            log.warning("update_interests failed", exc_info=True)
            await self.debug_event("error", "update_interests failed")
            return "<tool_error>couldn't save that change right now; tell the listener</tool_error>"
        self.interests = list(interests)
        self._last_applied = list(applied)
        done = "; ".join(_change_text(a) for a in applied) or "nothing (no matching interest)"
        await self.debug_event(
            "memory",
            f"interests updated: {done}",
            name="update_interests",
            turn_id=turn_id,
            changes=[a.model_dump(include={"op", "interest_id", "label", "after"}) for a in applied],
        )
        return f"applied: {done}. The listener's interests are now: {render_interests(self.interests)}."

    # ---- end ----------------------------------------------------------------------------------------------

    async def end(self, reason: str) -> None:
        if self.ended:
            return
        self.ended = True
        current = asyncio.current_task()
        for t in (self._turn_task, self._resume_task, self._idle_task):
            if t and not t.done() and t is not current:
                t.cancel()
        if self.brief and not self.brief_completed:
            reached = {s.story_ref for s in self.brief.sentences[: self.furthest_idx + 1] if s.story_ref}
            for st in self.brief.stories:
                if st.story_ref not in reached:
                    await self._signal("not_reached", story_ref=st.story_ref, strength=0.0)
        await self.store.update_session(
            ended_at=datetime.now(UTC), end_reason=reason, state="ENDED", position=self.position
        )
        await self.store.on_end()  # persist everything before telling the client (it may hang up at once)
        self.state = "ENDED"
        try:
            await self.send(StateMsg(state="ENDED"))
        except Exception:  # noqa: BLE001 - the socket may already be gone
            pass


def _change_text(c: InterestChange) -> str:
    verb = {
        "add": "added",
        "remove": "removed",
        "more": "more on",
        "less": "less on",
        "pin": "pinned",
        "unpin": "unpinned",
    }[c.op]
    return f"{verb} {c.label}"


def _with_cites(sentence: str, cites: list[str]) -> str:
    """'Gridline led it.' + ['p2'] -> 'Gridline led it [p:p2].' (the form the prompt asks for)."""
    if not cites:
        return sentence
    marks = " ".join(f"[p:{c}]" for c in cites)
    body = sentence.rstrip()
    end = len(body.rstrip(".!?\"'”’)"))
    return f"{body[:end]} {marks}{body[end:]}"


def _asks(sentence: str) -> bool:
    return sentence.rstrip().rstrip("\"'”’)").endswith("?")


def _args_summary(args: dict[str, Any]) -> str:
    parts = []
    for k, v in args.items():
        sv = repr(v) if isinstance(v, str) else str(v)
        parts.append(f"{k}={sv[:80]}")
    return ", ".join(parts)[:240]


def _seconds(value: str) -> int | None:
    m = re.search(r"(\d+(?:\.\d+)?)\s*(h|hour|m|min|minute|s|sec|second)?", value.lower())
    if not m:
        return None
    n = float(m.group(1))
    unit = (m.group(2) or "s")[0]
    return int(n * {"h": 3600, "m": 60, "s": 1}[unit])


__all__ = ["VoiceConfig", "VoiceSession", "voice_prompt"]
