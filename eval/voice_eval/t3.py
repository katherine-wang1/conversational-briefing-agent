"""T3 Spoken answers (docs/eval-plan.md § T3, tracker F-6).

    python -m eval.voice_eval.t3 extract                 # exports -> data/t3_questions.jsonl + data/contexts/
    python -m eval.voice_eval.t3 run --out DIR [--limit N] [--ids t3-001,...] [--spend-cap 2]
                                     [--voice-architecture single|planner_speaker]
    python -m eval.voice_eval.t3 grade --run DIR [--judge-model M (default: judge.qa role)] [--no-judge]
    python -m eval.voice_eval.t3 compare --a DIR_A --b DIR_B [--arm voice_full] [--out FILE.md]

Arms (both run now, on the same fixed context per question):
- `voice_full`: the voice session as built: brief, source packs (CORPUS), stored set, story notes via
  `get_story`, quick search, the record tools.
- `voice_baseline`: the same `VoiceSession` class, voice model, prompt and tools, with no source packs,
  no stored set and no story notes, and `get_story` blocked at the session: hidden from the voice
  model's tool list (single) and refused by the session's tool executor on both architectures (Option B's
  planner has no tool list; a planned get_story gets a tool error). Refused calls are recorded per answer
  (`refused_calls`) and counted in the summary. It has the brief's text,
  the listener's memory and open questions, quick search and the record tools (bookmark, interests,
  navigate...), so the action checks compare like with like. Only the sources differ.

Each question is replayed as Kate asked it: the conversation so far (same session) is the session's
history, the agent's last question (if its last turn ended with one) is the open question, and the
brief is either interrupted at the end of the story the question is about (inferred from its words;
the exports don't record positions) or finished. Search is live; results are cached per question and
query and shared by both arms (the arm that runs first alternates by question).

The logged answer in each item is from an older agent version: error analysis only, never an arm.

Each answer row records the voice architecture it ran (`single`, or Option B's `planner_speaker`, set
with `--voice-architecture` / $VOICE_EVAL_ARCHITECTURE where the agent has the setting) and
`first_sentence_ms`: time from the question to the first sentence spoken back (text mode, so model and
tool time only, no TTS) and `first_content_ms`: time to the first sentence that is not filler
(`harness.is_filler`: at most 6 words, all acknowledgement / stall phrases such as "Sure.", "Let me
check."; or the session's configured filler). The summary gives the median and p90 of both per arm.
Offer checks read the session's open offer (`dialogue.open_offer`) where the agent has it, else the
answer's words (`checks.offer_check` says which). `compare` puts two runs (A = single, B =
planner_speaker; same questions, same search cache) side by side with a paired test on
correct_supported (exact McNemar).
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import math
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.agents.voice.context import PASSAGE_CHARS, render_corpus, render_stored
from app.config import loader
from app.speech.sentence_splitter import strip_citations
from eval.voice_eval import exports as X
from eval.voice_eval.checks import check_answer
from eval.voice_eval.harness import (
    CONTEXTS,
    DATA,
    CachedSearch,
    Context,
    Recorder,
    RecordingModel,
    SearchCache,
    Spend,
    SpendCapReached,
    agent_features,
    answer_lines,
    config_architecture,
    finish_brief,
    interrupt,
    live_client,
    live_search,
    load_context,
    make_session,
    offer_state,
    open_text_session,
    pct,
    play,
    role_models,
    say,
    select_architecture,
    spoken_latency,
    voice_config,
)

ITEMS = DATA / "t3_questions.jsonl"
ARMS = ("voice_full", "voice_baseline")
JUDGE_ROLE = "judge.qa"  # the judge model is this role's in config/models.yaml unless --judge-model


def default_judge() -> str:
    return loader.models().for_role(JUDGE_ROLE).model


HISTORY_TURNS = 12  # the session keeps the last 12 turns in the prompt (context.TRANSCRIPT_TURNS)


def read_jsonl(p: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


def write_jsonl(p: Path, rows: list[dict[str, Any]]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


def git_sha() -> str:
    try:
        return subprocess.run(
            ["git", "-C", str(X.REPO), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


# ---- extract --------------------------------------------------------------------------------------


def cmd_extract(args: argparse.Namespace) -> None:
    exports = [X.read_export(ref, path) for ref, path in X.DEFAULT_EXPORTS]
    items, skipped = X.build_items(exports)
    X.write_contexts(exports, items, Path(args.contexts))
    write_jsonl(Path(args.out), items)
    print(f"{len(items)} questions -> {args.out}; {len(skipped)} turns skipped")
    for s in skipped:
        print(f"  skipped ({s['reason']}): {s['export']}: {s['text'][:90]}")


# ---- run --------------------------------------------------------------------------------------------


async def run_one(
    item: dict[str, Any], ctx: Context, arm: str, *, model: Any, search: Any, cfg_overrides: dict[str, Any]
) -> dict[str, Any]:
    full = arm == "voice_full"
    rec_model = RecordingModel(model, hide_tools=() if full else ("get_story",))
    recorder = Recorder()
    cfg = voice_config(idle_end_s=0, auto_resume=False, **cfg_overrides)
    session, store = make_session(
        ctx,
        model=rec_model,
        tools={"search": search},
        recorder=recorder,
        with_sources=full,
        config=cfg,
        session_id=f"{item['id']}-{arm}",
        blocked_tools=() if full else ("get_story",),
    )
    t0 = time.time()
    await open_text_session(session, recorder)
    await play(session, recorder)
    pos = (item.get("position") or {}).get("segment_id")
    if item.get("brief_completed") or not pos:
        await finish_brief(session, recorder)
    else:
        await interrupt(session, recorder, pos)
    session.history = [(r, t) for r, t in item.get("history", [])][-HISTORY_TURNS:]
    session.awaiting_reply = item.get("awaiting_reply")
    since = await say(session, recorder, item["question"])
    lines = answer_lines(recorder, since, session._sids)
    answer = " ".join(m["text"] for m in lines)
    errors = [m for m in recorder.server(since, "error")]
    resumed = [m["segment_id"] for m in recorder.server(since, "resume_brief")]
    offers = offer_state(session)
    latency = spoken_latency(recorder, since, session._sids, filler=getattr(cfg, "filler", None))
    await session.end("natural")
    return {
        "id": item["id"],
        "arm": arm,
        "question": item["question"],
        "kind": item.get("kind", "question"),
        "answer": answer,
        "sentences": [{"text": m["text"], "citations": m.get("citations", [])} for m in lines],
        "tool_calls": session.tool_log,
        "refused_calls": session.refused_calls,
        "offer_state": offers,
        "model_rounds": rec_model.rounds,
        "resumed_brief_at": resumed,
        "bookmarks": store.questions,
        "interest_changes": [
            s for s in store.signals if (s.get("payload") or {}).get("via") == "update_interests"
        ],
        "errors": errors,
        "cost_usd": round(rec_model.cost_usd, 6),
        "wall_ms": int((time.time() - t0) * 1000),
        "voice_model": next((r["model"] for r in rec_model.rounds if r["model"]), None),
        "models_by_role": rec_model.models_by_role(),
        "architecture": config_architecture(cfg),
        **latency,
    }


async def run_items(args: argparse.Namespace) -> None:
    architecture = select_architecture(args.voice_architecture or None)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    items = read_jsonl(Path(args.items))
    if args.ids:
        want = set(args.ids.split(","))
        items = [i for i in items if i["id"] in want]
    if args.limit:
        items = items[: args.limit]
    arms = args.arms.split(",")
    model = live_client(out / "ledger.jsonl")
    cache_path = Path(args.search_cache) if args.search_cache else out / "search_cache.jsonl"
    cache = SearchCache(cache_path)
    inner_search = live_search()
    spend = Spend(args.spend_cap)
    answers_path = out / "answers.jsonl"
    # resume: answers already in the file are skipped; failed ones are retried (grade keeps the last row)
    rows_so_far = read_jsonl(answers_path) if answers_path.exists() else []
    done = {(r["id"], r["arm"]) for r in rows_so_far if "failed" not in r}
    sem = asyncio.Semaphore(args.concurrency)
    stopped: list[str] = []
    t_start = time.time()
    cfg_overrides: dict[str, Any] = {}
    if args.search_timeout:
        cfg_overrides["quick_search_timeout_s"] = args.search_timeout

    async def one(n: int, item: dict[str, Any]) -> None:
        async with sem:
            ctx = load_context(item["context_id"], item["memory_id"], Path(args.contexts))
            order = arms if n % 2 == 0 else list(reversed(arms))  # who searches live first alternates
            for arm in order:
                if (item["id"], arm) in done:
                    continue
                try:
                    spend.check()
                except SpendCapReached as e:
                    stopped.append(str(e))
                    return
                search = CachedSearch(inner_search, cache, scope=item["id"])
                try:
                    row = await run_one(
                        item, ctx, arm, model=model, search=search, cfg_overrides=cfg_overrides
                    )
                except Exception as e:  # noqa: BLE001 - one failed question must not stop the run
                    row = {
                        "id": item["id"],
                        "arm": arm,
                        "question": item["question"],
                        "failed": repr(e)[:500],
                    }
                row["search_cache_hits"] = search.hits
                row["order"] = order.index(arm)
                spend.add(arm, row.get("cost_usd", 0.0))
                with answers_path.open("a") as f:
                    f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
                print(
                    f"{item['id']} {arm}: {len(row.get('answer', ''))} chars, "
                    f"tools {[c['name'] for c in row.get('tool_calls', [])]}, ${row.get('cost_usd', 0):.4f}"
                    f" (total ${spend.spent:.3f})",
                    flush=True,
                )

    await asyncio.gather(*(one(n, it) for n, it in enumerate(items)))
    if stopped:
        print(f"STOPPED: {stopped[0]}", file=sys.stderr)
    meta = {
        "task": "T3",
        "finished_at": datetime.now(UTC).isoformat(),
        "git_sha": git_sha(),
        "items": [i["id"] for i in items],
        "arms": arms,
        "voice_model_role": loader.models().for_role("voice.turn").model,
        "architecture": architecture,
        "role_models": role_models(),
        "models_by_role_used": _models_used(read_jsonl(answers_path) if answers_path.exists() else []),
        "agent_features": agent_features(),
        "search_cache": str(cache_path.resolve()),
        "search_live_calls": cache.live_calls,
        "cost_usd_voice": round(spend.spent, 4),
        "cost_by_arm": {k: round(v, 4) for k, v in spend.parts.items()},
        "wall_s": round(time.time() - t_start, 1),
        "stopped": stopped[0] if stopped else None,
    }
    (out / "run_meta.json").write_text(json.dumps(meta, indent=1) + "\n")
    print(json.dumps(meta, indent=1))


def _models_used(rows: list[dict[str, Any]]) -> dict[str, list[str]]:
    """role -> the models that served it across the rows (voice.turn; voice.plan / voice.speak on B)."""
    out: dict[str, set[str]] = {}
    for r in rows:
        for role, m in (r.get("models_by_role") or {}).items():
            out.setdefault(role, set()).add(m)
    return {k: sorted(v) for k, v in sorted(out.items())}


# ---- grade --------------------------------------------------------------------------------------------


def brief_text(ctx: Context) -> str:
    return "\n".join(strip_citations(s.text)[0] for s in ctx.brief.sentences)


def relevant_stories(ctx: Context, answer: str, position: str | None = None) -> set[str]:
    """Brief stories an answer is about: the one the brief stopped in, and any with at least two of
    its distinctive words (see exports) in the answer."""
    out: set[str] = set()
    if position:
        ref = next((s.story_ref for s in ctx.brief.sentences if s.sid == position), None)
        if ref:
            out.add(ref)
    words = X._words(answer)
    for ref, ws in X._story_vocab(ctx.brief).items():
        if len(words & ws) >= 2:
            out.add(ref)
    return out


def evidence(
    row: dict[str, Any],
    ctx: Context,
    mode: str = "compact",
    history: list[list[str]] | None = None,
    position: str | None = None,
) -> list[tuple[str, str]]:
    """What the arm had for this answer, as (id, text) passages for the judge.

    Both arms: the brief's text, what the assistant already said earlier in the conversation (replayed
    from the log: the arm saw it as its own earlier turns), and every tool result of the turn
    (quick_search results; for the full arm also get_story notes). The full arm also had the CORPUS
    and the STORED STORIES list: `full` mode passes the CORPUS exactly as the model saw it; `compact`
    (default) passes every pack's fact lines, the passages (as the model saw them) of the packs the
    answer is about (`relevant_stories`) and of any passage it cited, and the stored-story list. Live
    answers rarely carry [p:] markers, so cited passages alone would under-credit the full arm."""
    ev: list[tuple[str, str]] = [("brief", brief_text(ctx))]
    said = [t for r, t in (history or [])[-HISTORY_TURNS:] if r == "agent"]
    if said:
        ev.append(("said_earlier_in_conversation", "\n".join(said)))
    if row["arm"] == "voice_full":
        if mode == "full":
            ev.append(("corpus", render_corpus(ctx.packs)))
        else:
            for p in ctx.packs:
                facts = "\n".join(f"- {f.text} [{', '.join(f.passage_ids)}]" for f in p.facts)
                ev.append((f"pack:{p.story_ref}", f"{p.headline}\n{facts}"))
            cited = {c.removeprefix("p:") for s in row.get("sentences", []) for c in s.get("citations", [])}
            about = relevant_stories(ctx, row.get("answer", ""), position)
            for p in ctx.packs:
                for ps in p.passages:
                    if ps.passage_id in cited or p.story_ref in about:
                        ev.append((ps.passage_id, f"({ps.source or ps.url}) {ps.text[:PASSAGE_CHARS]}"))
        stored = render_stored(ctx.story_set)
        if stored:
            ev.append(("stored_stories", stored))
    for n, c in enumerate(row.get("tool_calls", []), 1):
        if c["name"] in ("quick_search", "get_story"):
            ev.append((f"{c['name']}:{n}", c["result"]))
    return ev


def judge_question(item: dict[str, Any]) -> str:
    """The question as the judge sees it: with the last exchange before it, since many questions
    only make sense in the conversation ("Open AI", "Why do they need so much money")."""
    hist = item.get("history", [])[-2:]
    if not hist:
        return item["question"]
    prior = "\n".join(f"{'Listener' if r == 'user' else 'Assistant'}: {t[:500]}" for r, t in hist)
    return f"(Earlier in the conversation)\n{prior}\n\n(The question)\n{item['question']}"


def judge_client(judge_model: str, ledger: Path) -> Any:
    from app.llm.router import Router

    if "anthropic" in judge_model or "claude" in judge_model or judge_model.startswith("tinker"):
        raise SystemExit("the judge must not be an Anthropic or Tinker model (the agent is Anthropic)")
    return Router.from_env(ledger_path=ledger).bind("openrouter", judge_model)


async def judge_rows(
    rows: list[dict[str, Any]],
    items: dict[str, dict[str, Any]],
    client: Any,
    *,
    contexts: Path = CONTEXTS,
    evidence_mode: str = "compact",
    judge_model: str = "",
) -> None:
    """Adds `judge` ({label, rationale, model}) to each row: the `qa` judge on the answer against the
    evidence that arm had (`evidence`)."""
    from eval.graders.judges.base import run_judge
    from eval.graders.judges.specs import QA, QAInput

    sem = asyncio.Semaphore(4)

    async def one(row: dict[str, Any]) -> None:
        item = items[row["id"]]
        if not row.get("answer"):
            row["judge"] = {"label": "abstained", "rationale": "empty answer (no model call)", "model": None}
            return
        ctx = load_context(item["context_id"], item["memory_id"], contexts)
        x = QAInput(
            question=judge_question(item),
            answer=row["answer"],
            supporting_passages=evidence(
                row, ctx, evidence_mode, item.get("history"), (item.get("position") or {}).get("segment_id")
            ),
            answerability="answerable",
        )
        async with sem:
            try:
                r = await run_judge(
                    client, QA, x, item_id=f"{row['id']}:{row['arm']}", cache_namespace="voice-eval-t3"
                )
                row["judge"] = {**r.output.model_dump(), "model": r.model, "prompt_sha": r.prompt_sha}
            except Exception as e:  # noqa: BLE001
                row["judge"] = {
                    "label": None,
                    "rationale": f"judge failed: {e!r}"[:300],
                    "model": judge_model,
                }

    await asyncio.gather(*(one(r) for r in rows))


def summarize(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for arm in sorted({r["arm"] for r in rows}):
        rs = [r for r in rows if r["arm"] == arm and "failed" not in r]
        n = len(rs)
        labels = [(r.get("judge") or {}).get("label") for r in rs]
        judged = [x for x in labels if x]
        answered_judged = [x for x in judged if x != "abstained"]
        status = [r["checks"]["answer_status"] for r in rs]
        out[arm] = {
            "n": n,
            "failed_runs": sum(1 for r in rows if r["arm"] == arm and "failed" in r),
            "judge_correct_supported": labels.count("correct_supported"),
            "judge_unsupported": labels.count("unsupported"),
            "judge_incorrect": labels.count("incorrect"),
            "judge_abstained": labels.count("abstained"),
            "grounded_rate_of_answers": round(labels.count("correct_supported") / len(answered_judged), 3)
            if answered_judged
            else None,
            "answered": status.count("answered"),
            "partial": status.count("partial"),
            "deflected": status.count("deflected"),
            "empty": status.count("empty"),
            "offered_search_without_call": sum(r["checks"]["offered_search_without_call"] for r in rs),
            "offered_via_tool": sum(r["checks"].get("offered_via_tool", False) for r in rs),
            "deflected_with_offer": sum(r["checks"]["deflected_with_offer"] for r in rs),
            "claimed_action_without_tool": sum(r["checks"]["claimed_action_without_tool"] for r in rs),
            "quick_search_calls": sum(sum(c["name"] == "quick_search" for c in r["tool_calls"]) for r in rs),
            "get_story_calls": sum(sum(c["name"] == "get_story" for c in r["tool_calls"]) for r in rs),
            "refused_calls": sum(len(r.get("refused_calls") or []) for r in rs),
            "offer_check": "/".join(sorted({r["checks"].get("offer_check", "words") for r in rs})) or None,
            "voice_cost_usd": round(sum(r.get("cost_usd", 0) for r in rs), 4),
            "mean_wall_s": round(sum(r.get("wall_ms", 0) for r in rs) / n / 1000, 2) if n else None,
            "median_first_sentence_ms": pct([r.get("first_sentence_ms") for r in rs], 0.5),
            "p90_first_sentence_ms": pct([r.get("first_sentence_ms") for r in rs], 0.9),
            "median_first_content_ms": pct([r.get("first_content_ms") for r in rs], 0.5),
            "p90_first_content_ms": pct([r.get("first_content_ms") for r in rs], 0.9),
            "architecture": "/".join(sorted({r.get("architecture") or "single" for r in rs})) or None,
            "models": "; ".join(f"{k}={'/'.join(v)}" for k, v in _models_used(rs).items()) or None,
        }
    return out


SUMMARY_COLS = [
    "architecture",
    "models",
    "n",
    "judge_correct_supported",
    "judge_unsupported",
    "judge_incorrect",
    "judge_abstained",
    "grounded_rate_of_answers",
    "answered",
    "partial",
    "deflected",
    "offered_search_without_call",
    "offered_via_tool",
    "deflected_with_offer",
    "claimed_action_without_tool",
    "quick_search_calls",
    "get_story_calls",
    "refused_calls",
    "offer_check",
    "voice_cost_usd",
    "mean_wall_s",
    "median_first_sentence_ms",
    "p90_first_sentence_ms",
    "median_first_content_ms",
    "p90_first_content_ms",
]


def summary_table(summary: dict[str, dict[str, Any]]) -> str:
    lines = ["| metric | " + " | ".join(summary) + " |", "|---|" + "---|" * len(summary)]
    for c in SUMMARY_COLS:
        lines.append(f"| {c} | " + " | ".join(str(summary[a].get(c)) for a in summary) + " |")
    return "\n".join(lines) + "\n"


def cmd_grade(args: argparse.Namespace) -> None:
    run = Path(args.run)
    rows = read_jsonl(run / "answers.jsonl")
    # last row wins per (id, arm): a rerun appends
    rows = list({(r["id"], r["arm"]): r for r in rows}.values())
    items = {i["id"]: i for i in read_jsonl(Path(args.items))}
    ok = [r for r in rows if "failed" not in r]
    for r in ok:
        r["checks"] = check_answer(r["answer"], r["tool_calls"], r.get("offer_state"))
    if not args.no_judge:
        args.judge_model = args.judge_model or default_judge()
        client = judge_client(args.judge_model, run / "judge_ledger.jsonl")
        asyncio.run(
            judge_rows(
                ok,
                items,
                client,
                contexts=Path(args.contexts),
                evidence_mode=args.evidence,
                judge_model=args.judge_model,
            )
        )
    write_jsonl(run / "graded.jsonl", rows)
    with (run / "results.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "id",
                "arm",
                "kind",
                "judge_label",
                "answer_status",
                "offered_search_without_call",
                "deflected_with_offer",
                "claimed_action_without_tool",
                "unbacked_claims",
                "tools",
                "cost_usd",
                "wall_ms",
                "first_sentence_ms",
                "first_content_ms",
                "architecture",
                "offer_check",
                "open_offer",
                "refused",
                "question",
                "answer",
                "judge_rationale",
            ]
        )
        for r in sorted(ok, key=lambda r: (r["id"], r["arm"])):
            c, j = r["checks"], r.get("judge") or {}
            w.writerow(
                [
                    r["id"],
                    r["arm"],
                    r.get("kind"),
                    j.get("label"),
                    c["answer_status"],
                    c["offered_search_without_call"],
                    c["deflected_with_offer"],
                    c["claimed_action_without_tool"],
                    ";".join(c["unbacked_claims"]),
                    ";".join(x["name"] for x in r["tool_calls"]),
                    r.get("cost_usd"),
                    r.get("wall_ms"),
                    r.get("first_sentence_ms"),
                    r.get("first_content_ms"),
                    r.get("architecture") or "single",
                    c.get("offer_check"),
                    c.get("open_offer_action") or "",
                    ";".join(x["name"] for x in r.get("refused_calls") or []),
                    r["question"],
                    r["answer"],
                    j.get("rationale", ""),
                ]
            )
    summary = summarize(rows)
    judge_cost = _ledger_cost(run / "judge_ledger.jsonl")
    (run / "summary.json").write_text(
        json.dumps(
            {
                "arms": summary,
                "judge_model": None if args.no_judge else args.judge_model,
                "judge_cost_usd": judge_cost,
                "evidence": args.evidence,
            },
            indent=1,
        )
        + "\n"
    )
    table = summary_table(summary)
    (run / "summary.md").write_text(table)
    print(table)
    print(f"judge cost ${judge_cost:.4f}")


def _ledger_cost(p: Path) -> float:
    if not p.exists():
        return 0.0
    return round(
        sum(json.loads(x).get("cost_usd") or 0.0 for x in p.read_text().splitlines() if x.strip()), 4
    )


# ---- compare (A vs B) ------------------------------------------------------------------------------


def mcnemar_exact(a_only: int, b_only: int) -> float:
    """Two-sided exact McNemar test (a sign test on the discordant pairs): p-value under H0 that a
    discordant pair is equally likely to favour either run."""
    n = a_only + b_only
    if n == 0:
        return 1.0
    k = min(a_only, b_only)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2**n
    return min(1.0, 2 * tail)


def _graded(run: Path) -> list[dict[str, Any]]:
    p = run / "graded.jsonl"
    if not p.exists():
        raise SystemExit(f"{p} missing: run `t3 grade --run {run}` first")
    rows = list({(r["id"], r["arm"]): r for r in read_jsonl(p)}.values())
    return [r for r in rows if "failed" not in r]


def _json(p: Path) -> dict[str, Any]:
    return json.loads(p.read_text()) if p.exists() else {}


def compare_runs(run_a: Path, run_b: Path, arm: str = "voice_full") -> tuple[str, dict[str, Any]]:
    """A-vs-B table for two graded T3 runs on the same questions: judge labels, code checks and latency
    per run, and a paired test on correct_supported over the questions both answered."""
    runs = {"A": run_a, "B": run_b}
    rows = {k: _graded(v) for k, v in runs.items()}
    meta = {k: _json(v / "run_meta.json") for k, v in runs.items()}
    summ = {k: _json(v / "summary.json") for k, v in runs.items()}
    arms = ARMS if arm == "all" else (arm,)
    keyed = {k: {(r["id"], r["arm"]): r for r in rs if r["arm"] in arms} for k, rs in rows.items()}
    keys = sorted(set(keyed["A"]) & set(keyed["B"]))
    only = {k: sorted(set(keyed[k]) - set(keys)) for k in keyed}
    paired = {k: [keyed[k][x] for x in keys] for k in keyed}

    def label(r: dict[str, Any]) -> str | None:
        return (r.get("judge") or {}).get("label")

    def col(rs: list[dict[str, Any]]) -> dict[str, Any]:
        labels = [label(r) for r in rs]
        chk = [r["checks"] for r in rs]
        status = [c["answer_status"] for c in chk]
        return {
            "architecture": "/".join(sorted({r.get("architecture") or "single" for r in rs})) or "-",
            "models": "; ".join(f"{k}={'/'.join(v)}" for k, v in _models_used(rs).items()) or "-",
            "n": len(rs),
            "correct_supported": labels.count("correct_supported"),
            "unsupported": labels.count("unsupported"),
            "incorrect": labels.count("incorrect"),
            "abstained": labels.count("abstained"),
            "not judged": sum(x is None for x in labels),
            "answered / partial / deflected / empty": " / ".join(
                str(status.count(s)) for s in ("answered", "partial", "deflected", "empty")
            ),
            "offered search without a call": sum(c["offered_search_without_call"] for c in chk),
            "deflected with offer": sum(c["deflected_with_offer"] for c in chk),
            "offer opened as state / tool": sum(c.get("offered_via_tool", False) for c in chk),
            "claimed action without tool": sum(c["claimed_action_without_tool"] for c in chk),
            "offer check": "/".join(sorted({c.get("offer_check", "words") for c in chk})) or "-",
            "quick_search calls": sum(sum(c["name"] == "quick_search" for c in r["tool_calls"]) for r in rs),
            "get_story calls": sum(sum(c["name"] == "get_story" for c in r["tool_calls"]) for r in rs),
            "refused (blocked) calls": sum(len(r.get("refused_calls") or []) for r in rs),
            "first sentence ms, median / p90": _ms_pair([r.get("first_sentence_ms") for r in rs]),
            "first non-filler ms, median / p90": _ms_pair([r.get("first_content_ms") for r in rs]),
            "voice cost USD": round(sum(r.get("cost_usd", 0) for r in rs), 4),
        }

    cols = {k: col(v) for k, v in paired.items()}
    # the paired test uses the answers both runs' judges labelled (a failed judge call is left out)
    judged = [
        (label(ra) == "correct_supported", label(rb) == "correct_supported")
        for ra, rb in zip(paired["A"], paired["B"], strict=True)
        if label(ra) is not None and label(rb) is not None
    ]
    both = sum(a and b for a, b in judged)
    a_only = sum(a and not b for a, b in judged)
    b_only = sum(b and not a for a, b in judged)
    neither = len(judged) - both - a_only - b_only
    p = mcnemar_exact(a_only, b_only)
    caches = {k: meta[k].get("search_cache") for k in runs}
    same_cache = caches["A"] is not None and caches["A"] == caches["B"]
    judges = {k: (summ[k].get("judge_model") or "-") for k in runs}
    left_out = f"; only in A: {len(only['A'])}, only in B: {len(only['B'])} (left out)"
    cache_note = "shared" if same_cache else "NOT the same file"
    lines = [
        f"# T3 A vs B ({'both arms' if arm == 'all' else arm})",
        "",
        f"- A: `{run_a}` ({cols['A']['architecture']}), B: `{run_b}` ({cols['B']['architecture']})",
        f"- paired answers: {len(keys)}" + (left_out if any(only.values()) else ""),
        f"- judge: A {judges['A']}, B {judges['B']}"
        + ("" if judges["A"] == judges["B"] else " (DIFFERENT judges: labels not comparable)"),
        f"- search cache: {cache_note} (A {caches['A']}, B {caches['B']})",
        "",
        "| metric | A | B |",
        "|---|---|---|",
    ]
    for m in cols["A"]:
        lines.append(f"| {m} | {cols['A'][m]} | {cols['B'][m]} |")
    lines += [
        "",
        f"Paired on correct_supported (judge label), {len(judged)} answers judged in both runs"
        f" ({len(keys) - len(judged)} left out: a judge call failed):",
        "",
        "| both | A only | B only | neither | exact McNemar p (two-sided) |",
        "|---|---|---|---|---|",
        f"| {both} | {a_only} | {b_only} | {neither} | {p:.3g} |",
        "",
        "| id | arm | A label | B label | A first non-filler ms | B first non-filler ms "
        "| A tools | B tools |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for k, ra, rb in zip(keys, paired["A"], paired["B"], strict=True):
        lines.append(
            f"| {k[0]} | {k[1]} | {label(ra)} | {label(rb)} | {ra.get('first_content_ms')} "
            f"| {rb.get('first_content_ms')} | {';'.join(c['name'] for c in ra['tool_calls'])} "
            f"| {';'.join(c['name'] for c in rb['tool_calls'])} |"
        )
    data = {
        "runs": {k: str(v) for k, v in runs.items()},
        "arm": arm,
        "paired": len(keys),
        "paired_judged": len(judged),
        "columns": cols,
        "correct_supported": {"both": both, "a_only": a_only, "b_only": b_only, "neither": neither},
        "mcnemar_exact_p": p,
        "same_search_cache": same_cache,
        "judges": judges,
    }
    return "\n".join(lines) + "\n", data


def _ms_pair(xs: list[Any]) -> str:
    med, p90 = pct(xs, 0.5), pct(xs, 0.9)
    return "-" if med is None else f"{med} / {p90}"


def cmd_compare(args: argparse.Namespace) -> None:
    md, data = compare_runs(Path(args.a), Path(args.b), args.arm)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md)
        out.with_suffix(".json").write_text(json.dumps(data, indent=1) + "\n")
    print(md)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m eval.voice_eval.t3", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("extract", help="build the question items from Kate's session exports")
    e.add_argument("--out", default=str(ITEMS))
    e.add_argument("--contexts", default=str(CONTEXTS))
    r = sub.add_parser("run", help="run both arms on the items (live model and search)")
    r.add_argument("--items", default=str(ITEMS))
    r.add_argument("--contexts", default=str(CONTEXTS))
    r.add_argument("--out", required=True)
    r.add_argument("--arms", default=",".join(ARMS))
    r.add_argument("--ids", default="")
    r.add_argument("--limit", type=int, default=0)
    r.add_argument("--concurrency", type=int, default=2)
    r.add_argument("--spend-cap", type=float, default=3.0, help="stop when voice spend reaches this (USD)")
    r.add_argument(
        "--search-cache", default="", help="reuse a search cache (default: <out>/search_cache.jsonl)"
    )
    r.add_argument("--search-timeout", type=float, default=0.0, help="override quick_search_timeout_s")
    r.add_argument(
        "--voice-architecture",
        choices=("single", "planner_speaker"),
        default="",
        help="set voice.architecture for the run (default: $VOICE_EVAL_ARCHITECTURE, else the config's)",
    )
    g = sub.add_parser("grade", help="code checks + qa judge on a run")
    g.add_argument("--run", required=True)
    g.add_argument("--items", default=str(ITEMS))
    g.add_argument("--contexts", default=str(CONTEXTS))
    g.add_argument("--judge-model", default="", help=f"default: the {JUDGE_ROLE} role in config/models.yaml")
    g.add_argument("--evidence", choices=("compact", "full"), default="compact")
    g.add_argument("--no-judge", action="store_true")
    c = sub.add_parser("compare", help="A vs B table for two graded runs (same questions, same search cache)")
    c.add_argument("--a", required=True, help="graded run of architecture A (single)")
    c.add_argument("--b", required=True, help="graded run of architecture B (planner_speaker)")
    c.add_argument("--arm", default="voice_full", choices=(*ARMS, "all"))
    c.add_argument("--out", default="", help="write the table here (and the numbers to .json)")
    args = ap.parse_args(argv)
    if args.cmd == "extract":
        cmd_extract(args)
    elif args.cmd == "run":
        asyncio.run(run_items(args))
    elif args.cmd == "compare":
        cmd_compare(args)
    else:
        cmd_grade(args)


if __name__ == "__main__":
    main()
