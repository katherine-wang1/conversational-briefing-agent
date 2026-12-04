"""T3 Spoken answers (docs/eval-plan.md § T3, tracker F-6).

    python -m eval.voice_eval.t3 extract                 # exports -> data/t3_questions.jsonl + data/contexts/
    python -m eval.voice_eval.t3 run --out DIR [--limit N] [--ids t3-001,...] [--spend-cap 2]
                                     [--voice-architecture single|planner_speaker]
    python -m eval.voice_eval.t3 grade --run DIR [--judge-model M (default: judge.qa role)] [--no-judge]

Arms (both run now, on the same fixed context per question):
- `voice_full`: the voice session as built: brief, source packs (CORPUS), stored set, story notes via
  `get_story`, quick search, the record tools.
- `voice_baseline`: the same `VoiceSession` class, voice model, prompt and tools, with no source packs,
  no stored set and no story notes, and `get_story` hidden from the model. It has the brief's text,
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
tool time only, no TTS), so tables for A and B can be put side by side.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import statistics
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
    first_spoken_ms,
    interrupt,
    live_client,
    live_search,
    load_context,
    make_session,
    open_text_session,
    play,
    say,
    select_architecture,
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
    await session.end("natural")
    return {
        "id": item["id"],
        "arm": arm,
        "question": item["question"],
        "kind": item.get("kind", "question"),
        "answer": answer,
        "sentences": [{"text": m["text"], "citations": m.get("citations", [])} for m in lines],
        "tool_calls": session.tool_log,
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
        "architecture": config_architecture(cfg),
        "first_sentence_ms": first_spoken_ms(recorder, since, session._sids),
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
    cache = SearchCache(Path(args.search_cache) if args.search_cache else out / "search_cache.jsonl")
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
        "agent_features": agent_features(),
        "search_live_calls": cache.live_calls,
        "cost_usd_voice": round(spend.spent, 4),
        "cost_by_arm": {k: round(v, 4) for k, v in spend.parts.items()},
        "wall_s": round(time.time() - t_start, 1),
        "stopped": stopped[0] if stopped else None,
    }
    (out / "run_meta.json").write_text(json.dumps(meta, indent=1) + "\n")
    print(json.dumps(meta, indent=1))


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


def _median(xs: list[Any]) -> int | None:
    vals = [x for x in xs if x is not None]
    return int(statistics.median(vals)) if vals else None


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
            "voice_cost_usd": round(sum(r.get("cost_usd", 0) for r in rs), 4),
            "mean_wall_s": round(sum(r.get("wall_ms", 0) for r in rs) / n / 1000, 2) if n else None,
            "median_first_sentence_ms": _median([r.get("first_sentence_ms") for r in rs]),
            "architecture": "/".join(sorted({r.get("architecture") or "single" for r in rs})) or None,
        }
    return out


SUMMARY_COLS = [
    "architecture",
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
    "voice_cost_usd",
    "mean_wall_s",
    "median_first_sentence_ms",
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
        r["checks"] = check_answer(r["answer"], r["tool_calls"])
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
                "architecture",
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
                    r.get("architecture") or "single",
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
    args = ap.parse_args(argv)
    if args.cmd == "extract":
        cmd_extract(args)
    elif args.cmd == "run":
        asyncio.run(run_items(args))
    else:
        cmd_grade(args)


if __name__ == "__main__":
    main()
