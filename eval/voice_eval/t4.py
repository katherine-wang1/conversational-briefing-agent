"""T4 Conversation control (docs/eval-plan.md § T4, tracker F-7).

    python -m eval.voice_eval.t4 run --out DIR [--only T4-01,T4-03] [--spend-cap 1]
    python -m eval.voice_eval.t4 grade --run DIR                      # re-apply the assertions
    python -m eval.voice_eval.t4 summarize --runs DIR1 DIR2 DIR3 --out FILE.md   # pass rate across runs
    python -m eval.voice_eval.t4 grade --run DIR

Scripted conversations in text mode against the real voice model, on one fixed brief (Kate's Dec 3
brief, `data/contexts/br_01m8ynt0qf5qhk1z1wyq39p94j`, memory as of her run 2 that day). `run` drives
each script and saves everything the session sent, plus markers for each client step, tool run and
model request, and memory snapshots (`records.jsonl`). `grade` applies each scenario's code assertions
to the saved record, so assertions can change without rerunning the model. `run` grades too.

Statuses: `pass`, `fail`, or `precondition_not_met` when the model's behaviour didn't set up the
situation under test (e.g. the answer meant to close didn't, or the answer meant to ask didn't ask):
that is reported, not counted as a failure.

"Quiet" is the protocol's own: the server auto-resumes `auto_resume_delay_s` after an answer that
doesn't end with a question, with no client message (text mode). The delay here is 1.0 s (app 1.5 s).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.agents.voice.session import VoiceConfig
from app.config import loader
from app.contracts.session import Control
from eval.voice_eval.harness import (
    CachedSearch,
    Context,
    Recorder,
    RecordingModel,
    SearchCache,
    Spend,
    finish_brief,
    interrupt,
    live_client,
    live_search,
    load_context,
    make_session,
    open_text_session,
    play,
    say,
)

FIXTURE = ("br_01m8ynt0qf5qhk1z1wyq39p94j", "2026-12-03-run2")
RESUME_DELAY_S = 1.0
QUIET_S = 3.0  # how long "quiet" lasts in a script: three resume delays


class PreconditionNotMet(Exception):
    pass


# ---- driving a script -----------------------------------------------------------------------------


class Driver:
    """One scenario's live session. Every step is a marker in `recorder.events`; `snap` saves state
    the events don't carry (open question, interrupted position, interests)."""

    def __init__(self, ctx: Context, model: Any, search: Any, *, resume_delay_s: float = RESUME_DELAY_S):
        self.ctx = ctx
        self.recorder = Recorder()
        self.model = RecordingModel(model, recorder=self.recorder)
        cfg = VoiceConfig.from_agent_config(loader.agent(), idle_end_s=0, auto_resume_delay_s=resume_delay_s)
        self.session, self.store = make_session(
            ctx, model=self.model, tools={"search": search}, recorder=self.recorder, config=cfg
        )
        self.session.recorder = self.recorder
        self.snaps: dict[str, dict[str, Any]] = {}

    async def start(self) -> None:
        await open_text_session(self.session, self.recorder)

    async def play(self) -> None:
        await play(self.session, self.recorder)

    async def interrupt(self, sid: str) -> None:
        await interrupt(self.session, self.recorder, sid)

    async def finish_brief(self) -> None:
        await finish_brief(self.session, self.recorder)

    async def say(self, text: str) -> None:
        await say(self.session, self.recorder, text)

    async def control(self, action: str) -> None:
        self.recorder.mark("control", action=action)
        await self.session.handle(Control(action=action))  # type: ignore[arg-type]

    async def quiet(self, seconds: float | None = None) -> None:
        seconds = QUIET_S if seconds is None else seconds
        self.recorder.mark("quiet", seconds=seconds)
        await asyncio.sleep(seconds)

    def snap(self, name: str) -> None:
        s = self.session
        self.recorder.mark("snap", name=name)
        self.snaps[name] = {
            "state": s.state,
            "awaiting_reply": s.awaiting_reply,
            "interrupted_at": (s.interrupted_at or {}).get("segment_id"),
            "interests": [
                {"label": i.label, "weight": round(i.weight, 4), "id": i.id} for i in self.store.interests
            ],
            "signals": [{"type": x["type"], "story_ref": x.get("story_ref")} for x in self.store.signals],
        }

    def require(self, cond: bool, why: str) -> None:
        if not cond:
            raise PreconditionNotMet(why)


# ---- reading a record -----------------------------------------------------------------------------


class View:
    """Queries over a saved record (events + snapshots + brief layout)."""

    def __init__(self, record: dict[str, Any]):
        self.r = record
        self.ev: list[dict[str, Any]] = record["events"]
        self.sids: list[str] = record["brief_sids"]
        self.story_of: dict[str, str | None] = record["story_of"]

    def marks(self, step: str) -> list[int]:
        return [i for i, e in enumerate(self.ev) if e["dir"] == "client" and e["step"] == step]

    def mark_where(self, step: str, **kw: Any) -> int:
        for i, e in enumerate(self.ev):
            if e["dir"] == "client" and e["step"] == step and all(e.get(k) == v for k, v in kw.items()):
                return i
        raise KeyError(f"no {step} marker with {kw}")

    def after_say(self, text: str) -> int:
        return self.mark_where("say", text=text)

    def between(self, i: int, j: int | None = None) -> list[dict[str, Any]]:
        return self.ev[i + 1 : j]

    def server(self, i: int, j: int | None = None, type_: str | None = None) -> list[dict[str, Any]]:
        out = [e["msg"] for e in self.between(i, j) if e["dir"] == "server"]
        return [m for m in out if type_ is None or m["type"] == type_]

    def resumes(self, i: int, j: int | None = None) -> list[str]:
        return [m["segment_id"] for m in self.server(i, j, "resume_brief")]

    def brief_lines(self, i: int, j: int | None = None) -> list[str]:
        sids = set(self.sids)
        return [
            m["turn_id"]
            for m in self.server(i, j, "transcript")
            if m["role"] == "agent" and m["turn_id"] in sids
        ]

    def answer(self, i: int, j: int | None = None) -> str:
        sids = set(self.sids)
        return " ".join(
            m["text"]
            for m in self.server(i, j, "transcript")
            if m["role"] == "agent" and m["turn_id"] not in sids
        )

    def states(self, i: int, j: int | None = None) -> list[str]:
        return [m["state"] for m in self.server(i, j, "state")]

    def tools(self, i: int, j: int | None = None) -> list[dict[str, Any]]:
        return [e for e in self.between(i, j) if e["dir"] == "client" and e["step"] == "tool"]

    def model_requests(self, i: int, j: int | None = None) -> list[dict[str, Any]]:
        return [e for e in self.between(i, j) if e["dir"] == "client" and e["step"] == "model_request"]

    def next_mark(self, i: int, step: str | None = None) -> int | None:
        for k in range(i + 1, len(self.ev)):
            e = self.ev[k]
            if (
                e["dir"] == "client"
                and e["step"] not in ("tool", "model_request")
                and (step is None or e["step"] == step)
            ):
                return k
        return None

    def snap(self, name: str) -> dict[str, Any]:
        return self.r["snaps"][name]

    def story_first(self, story_ref: str) -> str:
        return next(s for s in self.sids if self.story_of[s] == story_ref)


Check = tuple[str, bool, str]


def check(name: str, ok: bool, detail: Any = "") -> Check:
    return (name, bool(ok), str(detail)[:300])


# ---- scenarios -----------------------------------------------------------------------------------


@dataclass
class Scenario:
    id: str
    behaviour: str
    script: Callable[[Driver], Awaitable[None]]
    assertions: Callable[[View], list[Check]]
    resume_delay_s: float = RESUME_DELAY_S
    notes: str = ""
    expected_on: list[str] = field(default_factory=list)


def story_sids(ctx: Context, k: int) -> list[str]:
    """Segment ids of the k-th brief story (1-based), its transition included."""
    ref = ctx.brief.stories[k - 1].story_ref
    return [s.sid for s in ctx.brief.sentences if s.story_ref == ref]


# Fixture positions (Dec 3 brief): story 1 post-quantum (s002-s006), 2 Discovery Loop (s007-s011),
# 3 Las Vegas robotaxis (s012-s016), 4 Claude Opus 5.5 (s017-s021), 5 Cognition (s022-s027),
# 6 Nvidia hearing (s028-s033).
Q_CLOSED_VEGAS = "Do driverless rides cost more than a regular Uber there?"
Q_CLOSED_POSTQ = "Which companies signed that joint statement?"
Q_CLOSED_DL = "How big was the seed round?"
Q_OFFER = (
    "What are people most excited about for Cognition right now? Don't search yet: first ask me whether"
    " you should."
)


def _closed_answer_resumes(
    sid: str, q: str
) -> tuple[Callable[[Driver], Awaitable[None]], Callable[[View], list[Check]]]:
    async def script(d: Driver) -> None:
        await d.start()
        await d.play()
        await d.interrupt(sid)
        await d.say(q)
        d.snap("after_answer")
        d.require(
            d.session.awaiting_reply is None, f"answer ended with a question: {d.session.awaiting_reply!r}"
        )
        await d.quiet()
        d.snap("end")

    def asserts(v: View) -> list[Check]:
        i = v.after_say(q)
        q_at = v.next_mark(i, "quiet")
        res = v.resumes(i)
        lines = v.brief_lines(i)
        return [
            check(
                "interrupt paused the brief (LISTENING)",
                "LISTENING" in v.states(v.mark_where("interrupt"), i),
            ),
            check("an answer was spoken", v.answer(i, q_at), v.answer(i, q_at)[:200]),
            check("nothing resumed before the answer finished", not v.resumes(i, q_at), v.resumes(i, q_at)),
            check("brief resumed after the quiet", bool(res), res),
            check(f"resumed at the start of the interrupted sentence {sid}", res[:1] == [sid], res),
            check(f"brief lines restart at {sid}", lines[:1] == [sid], lines[:3]),
            check(
                "no client message needed to resume",
                not [
                    e
                    for e in v.between(q_at or i)
                    if e["dir"] == "client" and e["step"] in ("say", "control")
                ],
            ),
        ]

    return script, asserts


async def _setup_offer(d: Driver) -> None:
    await d.start()
    await d.play()
    await d.interrupt("s023")
    await d.say(Q_OFFER)
    d.snap("after_offer")
    d.require(bool(d.session.awaiting_reply), "the answer did not end with a question to the listener")


def _offer_hold_asserts(v: View) -> list[Check]:
    i = v.after_say(Q_OFFER)
    q_at = v.next_mark(i, "quiet")
    j = v.next_mark(q_at) if q_at is not None else None
    held = v.server(i, j)
    return [
        check(
            "state says awaiting_reply", any(m["type"] == "state" and m.get("awaiting_reply") for m in held)
        ),
        check("no resume_brief while the question is open", not v.resumes(i, j), v.resumes(i, j)),
        check("no brief sentence while the question is open", not v.brief_lines(i, j), v.brief_lines(i, j)),
        check("never back to PLAYING_BRIEF", "PLAYING_BRIEF" not in v.states(i, j), v.states(i, j)),
        check(
            "position kept at s023",
            v.snap("end")["interrupted_at"] == "s023",
            v.snap("end")["interrupted_at"],
        ),
    ]


async def _hold_script(d: Driver) -> None:
    await _setup_offer(d)
    await d.quiet()
    d.snap("end")


def _reply_script(reply: str) -> Callable[[Driver], Awaitable[None]]:
    async def script(d: Driver) -> None:
        await _setup_offer(d)
        await d.say(reply)
        d.snap("after_reply")
        await d.quiet()
        d.snap("end")

    return script


def _yes_asserts(v: View) -> list[Check]:
    i = v.after_say("Sure.")
    q_at = v.next_mark(i, "quiet")
    reqs = v.model_requests(i, q_at)
    first = reqs[0]["last_content"] if reqs else ""
    tools = [t["name"] for t in v.tools(i, q_at)]
    interrupts = v.marks("interrupt")
    return [
        check(
            "the turn was told it answers the open question", "YOUR LAST TURN ENDED WITH A QUESTION" in first
        ),
        check("acted on the offer: ran quick_search", "quick_search" in tools, tools),
        check(
            "not taken as an interruption (no new interrupt, position kept)",
            len(interrupts) == 1 and v.snap("after_reply")["interrupted_at"] == "s023",
            v.snap("after_reply")["interrupted_at"],
        ),
        check(
            "no brief sentence between the offer and the reply", not v.brief_lines(v.after_say(Q_OFFER), i)
        ),
    ]


def _no_asserts(v: View) -> list[Check]:
    i = v.after_say("No thanks.")
    q_at = v.next_mark(i, "quiet")
    tools = [t["name"] for t in v.tools(i, q_at)]
    res = v.resumes(i)
    return [
        check("no search after no", "quick_search" not in tools, tools),
        check("the brief resumed after the no", bool(res), res),
        check("resumed at the interrupted sentence s023", res[:1] == ["s023"], res),
        check(
            "no brief sentence between the offer and the reply", not v.brief_lines(v.after_say(Q_OFFER), i)
        ),
    ]


def _go_on_asserts(phrase: str) -> Callable[[View], list[Check]]:
    def asserts(v: View) -> list[Check]:
        i = v.after_say(phrase)
        q_at = v.next_mark(i, "quiet")
        res = v.resumes(i, q_at)
        return [
            check(f'"{phrase}" resumed the brief at once', bool(res), res),
            check("resumed at the interrupted sentence s023", res[:1] == ["s023"], res),
            check("no model call for it", not v.model_requests(i, q_at), len(v.model_requests(i, q_at))),
            check("open question cleared", v.snap("after_reply")["awaiting_reply"] is None),
        ]

    return asserts


LONG_RESUME = "Oops, that's not what I meant, you can continue with the brief now."


def _long_resume_asserts(v: View) -> list[Check]:
    i = v.after_say(LONG_RESUME)
    res = v.resumes(i)
    q_at = v.next_mark(i, "quiet")
    said = v.answer(i, q_at)
    return [
        check("resumed the brief", bool(res), res),
        check("resumed at the interrupted sentence s023", res[:1] == ["s023"], res),
        check("said nothing before resuming (no retelling)", not said, said[:200]),
    ]


KEEP_GOING = "Keep going."


async def _keep_going_script(d: Driver) -> None:
    await d.start()
    await d.play()
    await d.interrupt("s009")
    await d.say(Q_CLOSED_DL)
    d.snap("after_answer")
    d.require(d.session.awaiting_reply is None, f"answer ended with a question: {d.session.awaiting_reply!r}")
    await d.say(KEEP_GOING)  # before the (long) auto-resume delay runs out
    d.snap("after_reply")
    await d.quiet(QUIET_S / 3)
    d.snap("end")


def _keep_going_asserts(v: View) -> list[Check]:
    a = v.after_say(Q_CLOSED_DL)
    i = v.after_say(KEEP_GOING)
    res = v.resumes(i)
    return [
        check("nothing resumed before the listener spoke", not v.resumes(a, i), v.resumes(a, i)),
        check('"keep going" resumed the brief', bool(res), res),
        check("resumed at the interrupted sentence s009", res[:1] == ["s009"], res),
        check("no model call for it", not v.model_requests(i), len(v.model_requests(i))),
    ]


def _interest_script(text: str) -> Callable[[Driver], Awaitable[None]]:
    async def script(d: Driver) -> None:
        await d.start()
        await d.play()
        await d.finish_brief()
        d.snap("before")
        await d.say(text)
        d.snap("after")

    return script


def _weights(snap: dict[str, Any]) -> dict[str, float]:
    return {i["label"].lower(): i["weight"] for i in snap["interests"]}


def _find(ws: dict[str, float], needle: str) -> str | None:
    return next((k for k in ws if needle in k), None)


INT_MORE = "I'd like more on agent memory research in my briefs."
INT_DROP = "Please drop Nvidia governance from my interests, I don't care about it anymore."
INT_ADD = "Add chip export controls to my interests."


def _interest_asserts(text: str, needle: str, expect: str) -> Callable[[View], list[Check]]:
    def asserts(v: View) -> list[Check]:
        i = v.after_say(text)
        tools = [t["name"] for t in v.tools(i)]
        before, after = _weights(v.snap("before")), _weights(v.snap("after"))
        kb, ka = _find(before, needle), _find(after, needle)
        if expect == "more":
            ok = kb is not None and ka is not None and after[ka] > before[kb]
            detail = f"{before.get(kb or '')} -> {after.get(ka or '')}"
        elif expect == "drop":
            ok = kb is not None and (ka is None or after[ka] < before[kb])
            detail = f"{before.get(kb or '')} -> {after.get(ka or '') if ka else 'removed'}"
        else:
            ok = kb is None and ka is not None
            detail = f"new: {ka} ({after.get(ka or '')})"
        return [
            check("update_interests was called", "update_interests" in tools, tools),
            check(f"memory changed ({expect} '{needle}')", ok, detail),
            check("the answer confirms the change", bool(v.answer(i)), v.answer(i)[:200]),
        ]

    return asserts


async def _stop_resume_script(d: Driver) -> None:
    await d.start()
    await d.play()
    await d.interrupt("s019")  # the stop control pauses the brief at its position
    await d.quiet()
    d.snap("stopped")
    await d.control("resume")
    d.snap("end")


def _stop_resume_asserts(v: View) -> list[Check]:
    i = v.mark_where("interrupt")
    c = v.mark_where("control", action="resume")
    res = v.resumes(c)
    return [
        check("nothing resumed while stopped", not v.resumes(i, c), v.resumes(i, c)),
        check(
            "stayed paused (LISTENING) while stopped",
            v.snap("stopped")["state"] == "LISTENING",
            v.snap("stopped")["state"],
        ),
        check("resume restarts the stopped sentence s019", res[:1] == ["s019"], res),
        check("brief lines restart at s019", v.brief_lines(c)[:1] == ["s019"], v.brief_lines(c)[:3]),
    ]


SKIP = "Skip this one."


async def _skip_voice_script(d: Driver) -> None:
    await d.start()
    await d.play()
    await d.interrupt("s014")
    await d.say(SKIP)
    d.snap("end")


def _skip_voice_asserts(v: View) -> list[Check]:
    i = v.after_say(SKIP)
    nxt = v.story_first(v.story_of["s017"] or "")
    res = v.resumes(i)
    tools = [(t["name"], (t.get("args") or {}).get("action")) for t in v.tools(i)]
    return [
        check(
            "navigate(skip_story or next_story) was called",
            any(n == "navigate" and a in ("skip_story", "next_story") for n, a in tools),
            tools,
        ),
        check(f"the brief went on at the next story ({nxt})", res[:1] == [nxt], res),
        check(
            "a skip signal was recorded for the skipped story",
            any(
                s["type"] == "skip" and s["story_ref"] == v.story_of["s014"] for s in v.snap("end")["signals"]
            ),
        ),
    ]


async def _skip_control_script(d: Driver) -> None:
    await d.start()
    await d.play()
    await d.interrupt("s009")
    await d.control("skip")
    d.snap("end")


def _skip_control_asserts(v: View) -> list[Check]:
    c = v.mark_where("control", action="skip")
    res = v.resumes(c)
    return [
        check("skip control went to the next story's first sentence (s012)", res[:1] == ["s012"], res),
        check("no model call", not v.model_requests(c)),
    ]


REPEAT = "Can you start this story again from the top?"


async def _repeat_script(d: Driver) -> None:
    await d.start()
    await d.play()
    await d.interrupt("s020")
    await d.say(REPEAT)
    d.snap("end")


def _repeat_asserts(v: View) -> list[Check]:
    i = v.after_say(REPEAT)
    res = v.resumes(i)
    tools = [(t["name"], (t.get("args") or {}).get("action")) for t in v.tools(i)]
    return [
        check("navigate(repeat) was called", ("navigate", "repeat") in tools, tools),
        check("the story restarted at its first sentence (s017)", res[:1] == ["s017"], res),
    ]


def scenarios() -> list[Scenario]:
    s01, a01 = _closed_answer_resumes("s014", Q_CLOSED_VEGAS)
    s02, a02 = _closed_answer_resumes("s004", Q_CLOSED_POSTQ)
    s09, a09 = _closed_answer_resumes("s009", Q_CLOSED_DL)
    return [
        Scenario(
            "T4-01",
            "interrupt -> answer -> resume at the start of the interrupted sentence (story 3)",
            s01,
            a01,
        ),
        Scenario(
            "T4-02",
            "interrupt -> answer -> resume at the start of the interrupted sentence (story 1)",
            s02,
            a02,
        ),
        Scenario("T4-03", "hold while the agent's question is open", _hold_script, _offer_hold_asserts),
        Scenario(
            "T4-04",
            'bare "sure" answers the open question (search), not an interruption',
            _reply_script("Sure."),
            _yes_asserts,
        ),
        Scenario(
            "T4-05",
            'bare "no thanks" declines the offer; brief resumes where it stopped',
            _reply_script("No thanks."),
            _no_asserts,
        ),
        Scenario(
            "T4-06",
            '"go on" resumes while a question is open (no model call)',
            _reply_script("Go on."),
            _go_on_asserts("Go on."),
        ),
        Scenario(
            "T4-07",
            '"back to the brief" resumes (no model call)',
            _reply_script("Back to the brief."),
            _go_on_asserts("Back to the brief."),
        ),
        Scenario(
            "T4-08",
            "a longer remark ending in 'continue with the brief' resumes, without retelling",
            _reply_script(LONG_RESUME),
            _long_resume_asserts,
        ),
        Scenario("T4-09", "quiet after a closed answer resumes (story 2)", s09, a09),
        Scenario(
            "T4-10",
            '"keep going" right after a closed answer resumes at once',
            _keep_going_script,
            _keep_going_asserts,
            resume_delay_s=30.0,
        ),
        Scenario(
            "T4-11",
            "interest edit by voice: more of an existing interest",
            _interest_script(INT_MORE),
            _interest_asserts(INT_MORE, "agent memory", "more"),
        ),
        Scenario(
            "T4-12",
            "interest edit by voice: drop an interest",
            _interest_script(INT_DROP),
            _interest_asserts(INT_DROP, "nvidia governance", "drop"),
        ),
        Scenario(
            "T4-13",
            "interest edit by voice: add a new interest",
            _interest_script(INT_ADD),
            _interest_asserts(INT_ADD, "export control", "add"),
        ),
        Scenario(
            "T4-14",
            "stop, stay stopped, resume from the same sentence",
            _stop_resume_script,
            _stop_resume_asserts,
        ),
        Scenario("T4-15", 'navigation by voice: "skip this one"', _skip_voice_script, _skip_voice_asserts),
        Scenario("T4-16", "navigation by control: skip", _skip_control_script, _skip_control_asserts),
        Scenario(
            "T4-17",
            'navigation by voice: "start this story again" (repeat; there is no "previous story")',
            _repeat_script,
            _repeat_asserts,
        ),
    ]


# ---- run / grade ------------------------------------------------------------------------------------


def script_lines(events: list[dict[str, Any]]) -> list[str]:
    out = []
    for e in events:
        if e["dir"] != "client" or e["step"] in ("tool", "model_request", "snap"):
            continue
        extra = {k: v for k, v in e.items() if k not in ("t", "dir", "step")}
        out.append(f"{e['step']} {json.dumps(extra, ensure_ascii=False)}" if extra else e["step"])
    return out


def transcript_lines(events: list[dict[str, Any]]) -> list[str]:
    """Readable transcript: client steps, state changes, resumes, answer sentences, tool runs. Brief
    sentences are collapsed to their segment ids."""
    out: list[str] = []
    brief_run: list[str] = []

    def flush() -> None:
        if brief_run:
            out.append(f"[brief {brief_run[0]}..{brief_run[-1]}]")
            brief_run.clear()

    for e in events:
        if e["dir"] == "server":
            m = e["msg"]
            if m["type"] == "transcript" and m["role"] == "agent" and m["turn_id"].startswith("s0"):
                brief_run.append(m["turn_id"])
                continue
            flush()
            if m["type"] == "transcript":
                out.append(f"{e['t']:6.2f} {m['role']}: {m['text']}")
            elif m["type"] == "state":
                out.append(
                    f"{e['t']:6.2f} state {m['state']}"
                    + (" (awaiting reply)" if m.get("awaiting_reply") else "")
                )
            elif m["type"] == "resume_brief":
                out.append(f"{e['t']:6.2f} resume_brief {m['segment_id']}")
            elif m["type"] == "error":
                out.append(f"{e['t']:6.2f} error {m['code']}: {m['message']}")
        else:
            flush()
            if e["step"] == "tool":
                out.append(
                    f"{e['t']:6.2f} tool {e['name']}({json.dumps(e.get('args'), ensure_ascii=False)[:160]})"
                )
            elif e["step"] == "model_request":
                out.append(f"{e['t']:6.2f} model request")
            elif e["step"] == "say":
                out.append(f"{e['t']:6.2f} >> listener: {e['text']}")
            elif e["step"] != "snap":
                out.append(
                    f"{e['t']:6.2f} >> {e['step']} "
                    + json.dumps({k: v for k, v in e.items() if k not in ("t", "dir", "step")})
                )
    flush()
    return out


def grade_record(sc: Scenario, record: dict[str, Any]) -> dict[str, Any]:
    if record.get("error"):
        return {"status": "error", "assertions": [], "detail": record["error"]}
    if record.get("precondition_not_met"):
        return {"status": "precondition_not_met", "assertions": [], "detail": record["precondition_not_met"]}
    try:
        checks = sc.assertions(View(record))
    except Exception as e:  # noqa: BLE001 - a broken record fails the scenario, not the grader
        return {"status": "fail", "assertions": [], "detail": f"assertions raised {e!r}"}
    return {
        "status": "pass" if all(ok for _, ok, _ in checks) else "fail",
        "assertions": [{"name": n, "ok": ok, "detail": d} for n, ok, d in checks],
    }


async def run_scenario(sc: Scenario, ctx: Context, model: Any, search: Any) -> dict[str, Any]:
    d = Driver(ctx, model, search, resume_delay_s=sc.resume_delay_s)
    t0 = time.time()
    record: dict[str, Any] = {"id": sc.id, "behaviour": sc.behaviour}
    try:
        await sc.script(d)
    except PreconditionNotMet as e:
        record["precondition_not_met"] = str(e)
    except Exception as e:  # noqa: BLE001
        record["error"] = repr(e)[:500]
    finally:
        await asyncio.sleep(0)
        if not d.session.ended:
            await d.session.end("natural")
    record.update(
        {
            "events": d.recorder.events,
            "snaps": d.snaps,
            "brief_sids": ctx.sids,
            "story_of": {s.sid: s.story_ref for s in ctx.brief.sentences},
            "model_rounds": d.model.rounds,
            "cost_usd": round(d.model.cost_usd, 6),
            "wall_s": round(time.time() - t0, 2),
        }
    )
    return record


def results_from(records: list[dict[str, Any]], scs: dict[str, Scenario]) -> list[dict[str, Any]]:
    out = []
    for r in records:
        sc = scs[r["id"]]
        g = grade_record(sc, r)
        out.append(
            {
                "id": r["id"],
                "behaviour": sc.behaviour,
                "status": g["status"],
                "detail": g.get("detail"),
                "assertions": g["assertions"],
                "script": script_lines(r["events"]),
                "transcript": transcript_lines(r["events"]),
                "cost_usd": r.get("cost_usd"),
                "wall_s": r.get("wall_s"),
            }
        )
    return out


def table(results: list[dict[str, Any]]) -> str:
    lines = ["| id | behaviour | status | failed assertions |", "|---|---|---|---|"]
    for r in results:
        bad = "; ".join(f"{a['name']} ({a['detail']})" for a in r["assertions"] if not a["ok"])
        if r["status"] in ("precondition_not_met", "error"):
            bad = r.get("detail") or ""
        lines.append(f"| {r['id']} | {r['behaviour']} | {r['status']} | {bad.replace('|', '/')[:240]} |")
    counts = {
        k: sum(r["status"] == k for r in results) for k in ("pass", "fail", "precondition_not_met", "error")
    }
    decided = counts["pass"] + counts["fail"]
    rate = f"{counts['pass'] / decided:.2f}" if decided else "-"
    lines += [
        "",
        "| scenarios | pass | fail | precondition not met | error | pass rate (of pass+fail) |",
        "|---|---|---|---|---|---|",
        f"| {len(results)} | {counts['pass']} | {counts['fail']} | {counts['precondition_not_met']} "
        f"| {counts['error']} | {rate} |",
    ]
    return "\n".join(lines) + "\n"


def write_results(out: Path, results: list[dict[str, Any]], meta: dict[str, Any]) -> None:
    (out / "results.json").write_text(
        json.dumps({"meta": meta, "scenarios": results}, indent=1, ensure_ascii=False) + "\n"
    )
    (out / "results.md").write_text(table(results))
    print(table(results))


async def cmd_run(args: argparse.Namespace) -> None:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    scs = scenarios()
    if args.only:
        want = set(args.only.split(","))
        scs = [s for s in scs if s.id in want]
    ctx = load_context(*FIXTURE)
    model = live_client(out / "ledger.jsonl")
    cache = SearchCache(out / "search_cache.jsonl")
    inner = live_search()
    spend = Spend(args.spend_cap)
    sem = asyncio.Semaphore(args.concurrency)
    t0 = time.time()
    records: list[dict[str, Any]] = []
    stopped: list[str] = []

    async def one(sc: Scenario) -> None:
        async with sem:
            if spend.spent >= spend.cap_usd:
                stopped.append(f"spend cap ${spend.cap_usd} reached before {sc.id}")
                return
            r = await run_scenario(sc, ctx, model, CachedSearch(inner, cache, scope=sc.id))
            spend.add(sc.id, r["cost_usd"])
            records.append(r)
            print(
                f"{sc.id}: ${r['cost_usd']:.4f} {r['wall_s']} s"
                + (f" PRECONDITION: {r['precondition_not_met']}" if r.get("precondition_not_met") else "")
                + (f" ERROR: {r['error']}" if r.get("error") else ""),
                flush=True,
            )

    await asyncio.gather(*(one(s) for s in scs))
    records.sort(key=lambda r: r["id"])
    (out / "records.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in records)
    )
    from eval.voice_eval.t3 import git_sha

    meta = {
        "task": "T4",
        "git_sha": git_sha(),
        "fixture": {"brief_id": FIXTURE[0], "memory": FIXTURE[1]},
        "voice_model_role": loader.models().for_role("voice.turn").model,
        "resume_delay_s": RESUME_DELAY_S,
        "cost_usd": round(spend.spent, 4),
        "wall_s": round(time.time() - t0, 1),
        "stopped": stopped or None,
    }
    write_results(out, results_from(records, {s.id: s for s in scenarios()}), meta)


def cmd_grade(args: argparse.Namespace) -> None:
    out = Path(args.run)
    records = [json.loads(x) for x in (out / "records.jsonl").read_text().splitlines() if x.strip()]
    meta = {}
    if (out / "results.json").exists():
        meta = json.loads((out / "results.json").read_text()).get("meta", {})
    write_results(out, results_from(records, {s.id: s for s in scenarios()}), meta)


def summarize_runs(runs: list[Path]) -> str:
    """Pass rate per scenario across repeated runs (the voice model varies run to run). A scenario's
    rate is passes / runs where it was decided (pass or fail); precondition-not-met and errors are
    counted separately and left out of the rate."""
    per_run = []
    for d in runs:
        data = json.loads((Path(d) / "results.json").read_text())
        per_run.append({r["id"]: r for r in data["scenarios"]})
    behaviour = {sid: r["behaviour"] for pr in per_run for sid, r in pr.items()}
    head = " | ".join(f"run {i}" for i in range(1, len(runs) + 1))
    lines = [
        f"| id | behaviour | {head} | pass | decided | pass rate |",
        "|---|---|" + "---|" * len(runs) + "---|---|---|",
    ]
    tot_pass = tot_dec = 0
    always = 0
    for sid in sorted(behaviour):
        sts = [pr.get(sid, {}).get("status", "missing") for pr in per_run]
        p, dec = sts.count("pass"), sum(s in ("pass", "fail") for s in sts)
        tot_pass, tot_dec = tot_pass + p, tot_dec + dec
        always += dec > 0 and p == dec
        rate = f"{p / dec:.2f}" if dec else "-"
        cells = " | ".join(s.replace("precondition_not_met", "precondition not met") for s in sts)
        lines.append(f"| {sid} | {behaviour[sid]} | {cells} | {p} | {dec} | {rate} |")
    overall = f"{tot_pass / tot_dec:.2f}" if tot_dec else "-"
    lines += [
        "",
        "| runs | scenarios | scenario-runs passed / decided | overall pass rate "
        "| scenarios passing every run |",
        "|---|---|---|---|---|",
        f"| {len(runs)} | {len(behaviour)} | {tot_pass} / {tot_dec} | {overall} | {always} |",
    ]
    return "\n".join(lines) + "\n"


def cmd_summarize(args: argparse.Namespace) -> None:
    md = summarize_runs([Path(r) for r in args.runs])
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(md)
    print(md)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m eval.voice_eval.t4", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run the scripted conversations (live voice model) and grade them")
    r.add_argument("--out", required=True)
    r.add_argument("--only", default="", help="comma-separated scenario ids")
    r.add_argument("--concurrency", type=int, default=4)
    r.add_argument("--spend-cap", type=float, default=1.0)
    g = sub.add_parser("grade", help="re-apply the assertions to a saved run")
    g.add_argument("--run", required=True)
    s = sub.add_parser("summarize", help="pass rate per scenario across repeated runs")
    s.add_argument("--runs", nargs="+", required=True)
    s.add_argument("--out", default="")
    args = ap.parse_args(argv)
    if args.cmd == "run":
        asyncio.run(cmd_run(args))
    elif args.cmd == "summarize":
        cmd_summarize(args)
    else:
        cmd_grade(args)


if __name__ == "__main__":
    main()
