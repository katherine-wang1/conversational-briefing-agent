"""Re-write a saved run's brief with the current writer, on the same stories and source packs.

    PYTHONPATH=. .venv/bin/python scripts/rewrite_saved.py <run dir> [<run dir> ...] --out <dir>

A run dir holds `brief.json` (a BriefScript, or an export with it under "script"), `source_packs.json` and,
optionally, `cos_trace.json` (its C5 scores give the listener's matched interests). Only C7 (write) and C8
(per-story check, repair; no reserves, since saved runs keep packs for brief stories only) run again, so a
writer change is compared on identical material. The brief is then recorded with the real renderer
(`writer.audio`, per story by default) and joined into one MP3 at the app's 1.2x.

Writes per run: `<out>/<run name>/` with `script.txt`, `brief.json`, `trace.json`, `brief.mp3`, and a
`summary.md` across runs (stories kept, repaired, dropped; recordings split; words; cost).
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import subprocess
import wave
from pathlib import Path

from app.agents.cos.config import cos_config
from app.agents.cos.llm import CallCtx
from app.agents.cos.pipeline import _renumber, writer_rundown
from app.agents.cos.spoken import finish_script
from app.agents.cos.story_check import StoryContext, rebuild, settle_stories, split_units
from app.agents.cos.trace import RunTrace
from app.agents.cos.write import (
    assemble,
    est_duration_s,
    listener_interests,
    story_block,
    teasers,
    word_budget,
    write_brief,
)
from app.config.env_file import load_env_file
from app.contracts.brief import BriefScript, CandidateScores, SelectedStory, SourcePack
from app.contracts.common import TokenBudget
from app.llm.factory import get_client
from app.llm.ledger import JsonlLedgerSink, Ledger
from app.speech import OpenRouterAudioTTS
from app.speech.render import render_brief_audio
from app.speech.storage import LocalDiskStorage
from tests.unit.cos.fixtures import memory

LENGTH_S = 270
RATE = 1.2


def load_run(d: Path) -> tuple[BriefScript, dict[str, SourcePack], dict[str, CandidateScores]]:
    raw = json.loads((d / "brief.json").read_text())
    script = BriefScript.model_validate(raw.get("script", raw) if "sentences" not in raw else raw)
    packs_raw = json.loads((d / "source_packs.json").read_text())
    packs = {p["story_ref"]: SourcePack.model_validate(p) for p in packs_raw}
    scores: dict[str, CandidateScores] = {}
    if (d / "cos_trace.json").exists():
        t = json.loads((d / "cos_trace.json").read_text())
        for e in t.get("events", []):
            sc = (e.get("detail") or {}).get("scores") if e.get("step") == "C5" else None
            if sc:
                scores = {r: CandidateScores.model_validate(v) for r, v in sc.items() if r in packs}
    return script, packs, scores


async def rewrite(d: Path, out: Path, client, tts) -> dict:  # noqa: ANN001
    old, packs, scores = load_run(d)
    stories = [st for st in old.stories if st.story_ref in packs]
    selected = [
        SelectedStory(story_ref=st.story_ref, slot=st.slot, rank=i + 1, why_tag=st.why_tag, mmr_score=0.0)
        for i, st in enumerate(stories)
    ]
    headlines = {st.story_ref: st.headline for st in stories}
    listener = listener_interests(scores, memory().interests)
    cfg = cos_config()
    trace = RunTrace(run_id=f"rewrite-{d.name}", job="rewrite")
    cc = CallCtx(client=client, budget=TokenBudget(input_tokens=250_000), trace=trace, run_id=trace.run_id)
    draft = await write_brief(
        cc,
        selected,
        headlines,
        packs,
        memory().delivery,
        [],
        LENGTH_S,
        listener=listener,
        style=cfg.writer_style,
    )
    sentences, brief_stories, _ = assemble(draft, selected, headlines, packs, [], {})
    rundown = teasers(draft, selected, packs)
    passages = {p.passage_id: p for pk in packs.values() for p in pk.passages}
    note_ids = {
        r: [p.passage_id for p in pk.passages if p.kind in ("note_fact", "note_context")]
        for r, pk in packs.items()
    }
    _, per = word_budget(LENGTH_S, len(selected))
    by_sel = {s.story_ref: s for s in selected}
    ctx = StoryContext(
        block=lambda ref: story_block(ref, by_sel[ref].why_tag, headlines, packs, listener, {}),
        words_per_story=per,
        packs=packs,
        passages=passages,
        note_ids=note_ids,
        check=True,
        length_check=bool(draft.stories),
        style=cfg.writer_style,
    )
    order = [s.story_ref for s in selected]
    settled = await settle_stories(cc, order, split_units(sentences, order, rundown), [], ctx)
    sentences = rebuild(sentences, settled.slots)
    line = await writer_rundown(cc, draft, order, settled, passages)
    fin = finish_script(sentences, brief_stories, settled.teasers, line)
    sents = _renumber(fin.sentences)
    new = old.model_copy(
        update={
            "brief_id": f"rw-{d.name}",
            "stories": fin.stories,
            "sentences": sents,
            "est_duration_s": est_duration_s(sents),
        }
    )
    od = out / d.name
    od.mkdir(parents=True, exist_ok=True)
    (od / "brief.json").write_text(new.model_dump_json(indent=1))
    (od / "trace.json").write_text(trace.model_dump_json(indent=1))
    (od / "script.txt").write_text("\n".join(f"[{s.kind}] {s.text}" for s in sents) + "\n")
    rec = next(
        e.detail for e in trace.events if e.step == "C8" and e.kind == "code" and "stories" in e.detail
    )

    split = 0
    if tts is not None:
        storage = LocalDiskStorage(str(od / "audio"))
        manifest = await render_brief_audio(new, tts, storage, by_story=True)
        heads = {seg.sid: seg for seg in manifest.segments}
        # story paragraphs that had to be read sentence by sentence (one segment per sentence)
        for st in new.stories:
            body = [s.sid for s in new.sentences if s.story_ref == st.story_ref and s.kind == "story"]
            if len(body) > 1 and body[0] in heads and not heads[body[0]].covers:
                split += 1
        pcm = b""
        for seg in manifest.segments:
            with wave.open(str(od / "audio" / seg.url)) as w:
                pcm += w.readframes(w.getnframes())
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24_000)
            w.writeframes(pcm)
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-i",
                "pipe:0",
                "-filter:a",
                f"atempo={RATE}",
                "-b:a",
                "96k",
                str(od / "brief.mp3"),
            ],
            input=buf.getvalue(),
            check=True,
        )
    words = sum(len(s.text.split()) for s in sents)
    return {
        "run": d.name,
        "stories_in": len(selected),
        "stories_out": len(fin.stories),
        "repaired": rec["repaired"],
        "lengthened": rec["lengthened"],
        "dropped": rec["dropped_stories"],
        "unchecked": rec["unchecked"],
        "split_recordings": split,
        "writer_rundown": line is not None,
        "words": words,
        "est_s": new.est_duration_s,
    }


async def main(dirs: list[Path], out: Path, audio: bool) -> None:
    load_env_file()
    out.mkdir(parents=True, exist_ok=True)
    client = get_client(ledger_path=str(out / "llm_ledger.jsonl"))
    tts = None
    if audio:
        tts = OpenRouterAudioTTS(
            os.environ["OPENROUTER_API_KEY"], ledger=Ledger([JsonlLedgerSink(str(out / "tts_ledger.jsonl"))])
        )
    rows = []
    for d in dirs:
        try:
            rows.append(await rewrite(d, out, client, tts))
        except Exception as e:  # noqa: BLE001 - one bad run shouldn't stop the batch
            rows.append({"run": d.name, "error": f"{type(e).__name__}: {e}"[:300]})
        print(json.dumps(rows[-1]))
    cost = 0.0
    for f in ("llm_ledger.jsonl", "tts_ledger.jsonl"):
        p = out / f
        if p.exists():
            cost += sum(json.loads(x)["cost_usd"] for x in p.read_text().splitlines() if x)
    lines = [
        "# Saved runs re-written with the current writer",
        "",
        f"Writer style `{cos_config().writer_style}`, {LENGTH_S} s target, audio per story at {RATE}x. "
        f"Cost ${cost:.2f}.",
        "",
        "| Run | Stories | Repaired | Lengthened | Dropped | Unchecked | Split recordings | Writer rundown "
        "| Words | Est. s |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        if "error" in r:
            lines.append(f"| {r['run']} | error: {r['error']} |||||||||")
            continue
        lines.append(
            f"| {r['run']} | {r['stories_out']}/{r['stories_in']} | {len(r['repaired'])} "
            f"| {len(r['lengthened'])} | {len(r['dropped'])} | {len(r['unchecked'])} "
            f"| {r['split_recordings']} | "
            f"{'yes' if r['writer_rundown'] else 'no'} | {r['words']} | {r['est_s']} |"
        )
    (out / "summary.md").write_text("\n".join(lines) + "\n")
    (out / "summary.json").write_text(json.dumps(rows, indent=1))
    print("\n".join(lines))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dirs", nargs="+", type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--no-audio", action="store_true")
    a = ap.parse_args()
    asyncio.run(main(a.dirs, a.out, not a.no_audio))
