"""Build the human-labelling batches L-story and L-answer from Kate's session exports.

    python -m eval.labels.final.build_items [--ref origin/claude/friendly-bardeen-go9x26]

Reads `docs/feedback/<run>/...` with `git show <ref>:<path>` (the run folders live on that branch) and
writes `items_story.jsonl` and `items_answer.jsonl` next to this file. No model calls.

Story items mirror the T2 judge input exactly: `story_faithfulness_inputs(brief, packs)` from
`eval/graders/judges/specs.py` (that story's spoken `story` sentences + that story's pack passages,
which already include the note facts and note background as `note_fact` / `note_context` passages).
"""

from __future__ import annotations

import argparse
import json
import random
import subprocess
from pathlib import Path
from typing import Any

from app.contracts.brief import BriefScript, SourcePack
from eval.graders.judges.specs import story_faithfulness_inputs

OUT = Path(__file__).resolve().parent
FB = "docs/feedback"
SEED = 20261204

# The five distinct narrative briefs (cos.write_brief_narrative) of Dec 2-3. 2026-12-03-run2/-run3 hold
# the same brief as -run4 (one session exported three times), so only -run4 is used.
STORY_RUNS = ["2026-12-02-run1", "2026-12-02-run2", "2026-12-03-run1", "2026-12-03-run4", "2026-12-03-run5"]

# (run, conversation index of the agent answer, story_ref the answer is about). Hand-picked: substantive
# questions only, spread over runs, no duplicates across the cumulative exports (01-run2 contains the
# 2026-12-01 session; 03-run4 contains 03-run2/-run3), no answers built mainly on live search results
# (the export doesn't record them).
ANSWERS = [
    ("2026-12-01-run2", 2, "ai-85afdf18eab1"),
    ("2026-12-01-run2", 14, "ai-b23b185c29c1"),
    ("2026-12-01-run2", 61, "ai-85afdf18eab1"),
    ("2026-12-02-run1", 5, "ai-00611754d9ba"),
    ("2026-12-02-run1", 18, "ai-0db774d479ca"),
    ("2026-12-02-run2", 2, "ai-3c4954e1b676"),
    ("2026-12-02-run2", 8, "ai-ce8bbd3ba31b"),
    ("2026-12-02-run2", 11, "ai-ce8bbd3ba31b"),
    ("2026-12-03-run1", 2, "u:3e434e6c717c"),
    ("2026-12-03-run4", 5, "ai-d1a0ebb81dc9"),
    ("2026-12-03-run4", 10, "ai-3970de638ce6"),
    ("2026-12-03-run4", 13, "ai-3970de638ce6"),
    ("2026-12-03-run4", 23, "ai-d1a0ebb81dc9"),
    ("2026-12-03-run4", 37, "ai-ff842852b034"),
    ("2026-12-03-run4", 40, "ai-ff842852b034"),
]


def show(ref: str, run: str, name: str) -> Any:
    txt = subprocess.run(
        ["git", "show", f"{ref}:{FB}/{run}/{name}"], check=True, capture_output=True, text=True
    ).stdout
    return json.loads(txt)


def claim_check(trace: dict[str, Any]) -> dict[str, Any]:
    for e in trace["events"]:
        if e.get("step") == "C8" and e.get("kind") == "code" and "stories" in e.get("detail", {}):
            return e["detail"]["stories"]
    return {}


def p_dict(p: Any, **extra: Any) -> dict[str, Any]:
    return {
        "passage_id": p.passage_id,
        "source": p.source or "",
        "kind": p.kind or "",
        "text": p.text,
        **extra,
    }


def build_stories(ref: str) -> list[dict[str, Any]]:
    items = []
    for run in STORY_RUNS:
        brief_json = show(ref, run, "brief.json")
        brief = BriefScript.model_validate(brief_json["script"])
        packs = [SourcePack.model_validate(p) for p in show(ref, run, "source_packs.json")]
        cc = claim_check(show(ref, run, "cos_trace.json"))
        heads = {s.story_ref: s.headline for s in brief.stories}
        order = [s.story_ref for s in brief.stories]
        for item_id, x in story_faithfulness_inputs(brief, packs):
            story_ref = item_id.split(":", 1)[1]
            c = cc.get(story_ref, {})
            items.append(
                {
                    "item_id": f"story:{run}:{story_ref}",
                    "judge_item_id": item_id,
                    "run": run,
                    "brief_id": brief.brief_id,
                    "local_date": str(brief.local_date),
                    "story_ref": story_ref,
                    "story_position": order.index(story_ref) + 1 if story_ref in order else None,
                    "headline": heads.get(story_ref, ""),
                    "sentences": [{"sid": sid, "text": t} for sid, t in x.sentences],
                    "passages": [p_dict(p) for p in x.passages],
                    # hidden from the labeller (blind); for analysis only. Flags are on the pre-repair
                    # draft, so a "repaired" story is only *likely* to still have an imperfect sentence.
                    "_hidden": {
                        "claim_check_status": c.get("status"),
                        "claim_check_flagged": c.get("flagged", []),
                    },
                }
            )
    return items


def build_answers(ref: str) -> list[dict[str, Any]]:
    items = []
    cache: dict[str, dict[str, Any]] = {}
    for run, idx, story_ref in ANSWERS:
        if run not in cache:
            cache[run] = {
                "conv": show(ref, run, "conversation.json"),
                "packs": [SourcePack.model_validate(p) for p in show(ref, run, "source_packs.json")],
                "notes": show(ref, run, "story_notes.json"),
                "brief": show(ref, run, "brief.json"),
            }
        d = cache[run]
        turns = [m for m in d["conv"]]
        ans = turns[idx]
        assert ans["role"] == "agent", (run, idx)
        q_i = max(i for i in range(idx) if turns[i]["role"] == "user")
        prev = [m for m in turns[:q_i] if m["role"] in ("user", "agent") and m["text"].strip()][-2:]
        cites = list(ans.get("citations") or [])

        all_p = {p.passage_id: p for pk in d["packs"] for p in pk.passages}
        story_packs = [pk for pk in d["packs"] if pk.story_ref == story_ref]
        passages: list[dict[str, Any]] = []
        seen: set[str] = set()

        def add(p: Any, seen: set[str] = seen, cites: list[str] = cites, passages: list = passages) -> None:
            if p.passage_id in seen:
                return
            seen.add(p.passage_id)
            cited = p.passage_id in cites or p.passage_id.split(":")[0] in cites
            passages.append(p_dict(p, cited=cited))

        # 1) passages the answer cited (any pack); a bare doc id cites every passage of that doc
        for c in cites:
            if c in all_p:
                add(all_p[c])
            else:
                for pid, p in all_p.items():
                    if pid.split(":")[0] == c:
                        add(p)
        # 2) the referred story's pack (its note facts/background are already in the pack)
        for pk in story_packs:
            for p in pk.passages:
                add(p)
        note_used = False
        if not story_packs and story_ref in d["notes"]:  # no pack: fall back to the story note
            n = d["notes"][story_ref]
            for i, f in enumerate(n.get("facts", [])):
                passages.append(
                    {
                        "passage_id": f"n:{story_ref}:f{i}",
                        "source": "note",
                        "kind": "note_fact",
                        "text": f["text"],
                        "cited": False,
                    }
                )
            if n.get("context"):
                passages.append(
                    {
                        "passage_id": f"n:{story_ref}:ctx",
                        "source": "background",
                        "kind": "note_context",
                        "text": n["context"],
                        "cited": False,
                    }
                )
            note_used = True
        headline = next(
            (pk.headline for pk in story_packs), d["notes"].get(story_ref, {}).get("headline", "")
        )
        ev_note = (
            "Export records the answer's citations but not its tool calls or search results. Evidence = "
            "passages the answer cited + the full source pack of the story it is about"
            + (" (no pack: the story note's facts and background)" if note_used else "")
            + ". If the answer says it searched, the search results are NOT shown."
        )
        if "let me check" in ans["text"].lower():
            ev_note += " This answer ran a search; its results were not recorded."
        items.append(
            {
                "item_id": f"answer:{run}:t{idx:02d}",
                "run": run,
                "brief_id": d["brief"]["id"],
                "turn_index": idx,
                "question_turn_index": q_i,
                "story_ref": story_ref,
                "headline": headline,
                "context": [{"role": m["role"], "text": m["text"]} for m in prev],
                "question": turns[q_i]["text"],
                "answer": ans["text"],
                "answer_citations": cites,
                "passages": passages,
                "evidence_note": ev_note,
            }
        )
    return items


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", default="origin/claude/friendly-bardeen-go9x26")
    a = ap.parse_args()
    stories, answers = build_stories(a.ref), build_answers(a.ref)
    rng = random.Random(SEED)
    for batch in (stories, answers):
        order = list(range(len(batch)))
        rng.shuffle(order)
        for pos, i in enumerate(order):
            batch[i]["display_order"] = pos + 1
    for name, batch in (("items_story.jsonl", stories), ("items_answer.jsonl", answers)):
        batch.sort(key=lambda x: x["display_order"])
        with open(OUT / name, "w") as f:
            for it in batch:
                f.write(json.dumps(it, ensure_ascii=False) + "\n")
    print(
        len(stories),
        "stories,",
        sum(len(s["sentences"]) for s in stories),
        "sentences;",
        len(answers),
        "answers",
    )


if __name__ == "__main__":
    main()
