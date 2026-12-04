"""Read Kate's session exports (`docs/feedback/<run>/`) and turn them into T3 question items.

An export folder holds `brief.json` (the brief row; `script` is the BriefScript), `source_packs.json`,
`stored_set.json`, `story_notes.json`, `memory.json` (DB rows: interests, delivery, open_questions)
and `conversation.json` (turn rows: session, role, text, at). Exports are read from the working tree
or from a git ref (`git show <ref>:<path>`), so runs still on a branch can be used.

Exports of the same day overlap (a later export of the same session repeats the earlier turns), so
turns are deduplicated by (session, timestamp) and each question is taken from the first export that
has it.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.agents.voice.context import is_bare_reply, is_resume_command
from app.contracts.brief import BriefScript
from app.speech.sentence_splitter import split_sentences

REPO = Path(__file__).resolve().parents[2]

# The Dec 1-3 conversation exports (docs/eval-plan.md § T3). `2026-12-02-ab` and
# `2026-12-02-narrative-days` are brief experiments, not conversations, and are never read.
# Dec 2-3 are on Kate's branch until she merges it (planned Sat Dec 5); after that, `main` works too.
KATE_BRANCH = "origin/claude/friendly-bardeen-go9x26"
DEFAULT_EXPORTS: list[tuple[str | None, str]] = [
    (None, "docs/feedback/2026-12-01/export"),
    (None, "docs/feedback/2026-12-01-run2"),
    (KATE_BRANCH, "docs/feedback/2026-12-02-run1"),
    (KATE_BRANCH, "docs/feedback/2026-12-02-run2"),
    (KATE_BRANCH, "docs/feedback/2026-12-03-run1"),
    (KATE_BRANCH, "docs/feedback/2026-12-03-run2"),
    (KATE_BRANCH, "docs/feedback/2026-12-03-run3"),
    (KATE_BRANCH, "docs/feedback/2026-12-03-run4"),
    (KATE_BRANCH, "docs/feedback/2026-12-03-run5"),
]
SKIP_EXPORTS = ("2026-12-02-ab", "2026-12-02-narrative-days")
FILES = ("brief.json", "source_packs.json", "stored_set.json", "story_notes.json", "memory.json")


@dataclass
class Export:
    name: str  # e.g. "2026-12-03-run4"
    path: str  # repo-relative folder
    ref: str | None  # git ref it was read from (None: working tree)
    commit: str | None  # last commit touching the folder (provenance)
    files: dict[str, Any] = field(default_factory=dict)

    @property
    def brief_id(self) -> str:
        return self.files["brief.json"]["id"]

    @property
    def brief(self) -> BriefScript:
        return BriefScript.model_validate(self.files["brief.json"]["script"])

    @property
    def conversation(self) -> list[dict[str, Any]]:
        return self.files.get("conversation.json") or []


def _git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), *args], check=True, capture_output=True, text=True).stdout


def read_export(ref: str | None, path: str) -> Export:
    name = path.rstrip("/").split("/")[-1]
    if name == "export":
        name = path.rstrip("/").split("/")[-2]
    if any(s in path for s in SKIP_EXPORTS):
        raise ValueError(f"{path} is a brief experiment, not a conversation export")
    files: dict[str, Any] = {}
    for f in (*FILES, "conversation.json"):
        local = REPO / path / f
        if ref and not local.exists():  # once Kate's branch is merged, the working tree has it
            raw = _git("show", f"{ref}:{path}/{f}")
        else:
            ref = None
            raw = local.read_text()
        files[f] = json.loads(raw)
    commit = None
    try:
        commit = _git("log", "-1", "--format=%H", *([ref] if ref else []), "--", path).strip() or None
    except subprocess.CalledProcessError:
        pass
    return Export(name=name, path=path, ref=ref, commit=commit, files=files)


# ---- which turns are questions ---------------------------------------------------------------------

_INTEREST_EDIT = re.compile(
    r"\b(interests?|memory|saved memory)\b|^(?:so |can you |could you )?(?:also )?add\b"
    r"|\bget rid of\b|\btake it off\b",
    re.I,
)
_YES_NO = re.compile(r"^(?:sure|yes|yeah|no|nope|ok|okay)\b[^?]{0,30}$", re.I)
_DONE = re.compile(r"\b(done for the day|we're done|i'm done|that's all)\b", re.I)
_BACK_TO_BRIEF = re.compile(
    r"\b(continue|resume|carry on|go on|keep going)\b.*\b(brief|now)\b|\byou can resume\b"
    r"|^sorry,? continue\b",
    re.I,
)
# Asks the agent to do something (search, bookmark), rather than asking about the news.
_REQUEST = re.compile(
    r"\b(save the question|bookmark|stick that|background item|run it now|run that|are you running)\b", re.I
)


def skip_reason(text: str) -> str | None:
    """Why a listener turn is not a T3 question (None: keep it)."""
    t = " ".join(text.split())
    if not t:
        return "empty"
    if is_bare_reply(t) or _YES_NO.match(t):
        return "bare reply"
    if is_resume_command(t) or _BACK_TO_BRIEF.search(t):
        return "go on / back to the brief"
    if _DONE.search(t):
        return "ending the session"
    if _INTEREST_EDIT.search(t) and not _REQUEST.search(t):
        return "interest or memory edit"
    if len(t.split()) < 2 or (len(t.split()) <= 4 and not t.endswith("?") and t.lower().startswith("um")):
        return "fragment"
    return None


def kind_of(text: str) -> str:
    return "request" if _REQUEST.search(text) else "question"


# ---- where the brief was ---------------------------------------------------------------------------

_STOP = frozenset(
    """about after again also and any anything are because been being brief can could does doing done
    each from have here into just know like little more most other over said says should some story
    tell than that their them then there these they thing this those want were what when where which
    while will with would your you'd you're don't it's that's""".split()
)


_ANY_STORY = re.compile(r"\bother (?:top )?stories\b|\bstories (?:are|do you)\b|\bany other\b", re.I)


def _words(text: str) -> set[str]:
    t = re.sub(r"['’]s\b", "", text.lower()).replace("-", "")
    return {w for w in re.findall(r"[a-z0-9][a-z0-9.]+", t) if len(w) > 3 and w not in _STOP}


def _story_vocab(brief: BriefScript) -> dict[str, set[str]]:
    """Each story's distinctive words: from its headline, aliases and sentences, minus words that
    also occur in another story (company names like OpenAI recur across stories)."""
    vocab = {
        st.story_ref: _words(
            " ".join([st.headline, *(st.aliases or [])])
            + " "
            + " ".join(s.text for s in brief.sentences if s.story_ref == st.story_ref)
        )
        for st in brief.stories
    }
    return {
        ref: {w for w in ws if not any(w in other for r, other in vocab.items() if r != ref)}
        for ref, ws in vocab.items()
    }


def _best_story(brief: BriefScript, probe: set[str], threshold: int) -> str | None:
    best, best_score = None, 0
    for ref, ws in _story_vocab(brief).items():
        score = len(probe & ws)
        if score > best_score:
            best, best_score = ref, score
    return best if best_score >= threshold else None


def infer_position(brief: BriefScript, question: str, logged_answer: str) -> str | None:
    """The brief story the question is about (by word overlap with its headline, aliases and
    sentences), as the segment id of that story's last sentence: the listener had heard it. None when
    no brief story matches (the question is then replayed as if the brief had finished).

    The exports don't record where the brief was when Kate spoke, so this is an approximation; it is
    the same for both T3 arms."""
    if _ANY_STORY.search(question):
        return None
    best = _best_story(brief, _words(question), 2)
    if best is None:  # "On the Amazon Ergo story: ..." names the story the answer took it to be about
        best = _best_story(brief, _words(" ".join(logged_answer.split()[:12])), 2)
    if best is None:
        return None
    sids = [s.sid for s in brief.sentences if s.story_ref == best]
    return sids[-1] if sids else None


def last_question(answer: str) -> str | None:
    """The question an agent turn ended with, by the session's own rule (VO-11): a question among its
    last two sentences."""
    sents = split_sentences(answer)
    q = next((x for x in reversed(sents[-2:]) if x.rstrip().endswith("?")), None)
    return q.strip() if q else None


# ---- items -------------------------------------------------------------------------------------------


def build_items(exports: list[Export]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(question items, skipped turns with reasons). Items are in export order."""
    seen: set[tuple[str, str]] = set()
    items: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    last_pos: dict[str, str | None] = {}
    for ex in exports:
        brief = ex.brief
        rows = [r for r in ex.conversation if r.get("role") in ("user", "agent")]
        for i, r in enumerate(rows):
            if r["role"] != "user":
                continue
            key = (r["session"], r["at"])
            if key in seen:
                continue
            seen.add(key)
            why = skip_reason(r["text"])
            if why:
                skipped.append({"export": ex.name, "text": r["text"], "reason": why})
                continue
            nxt = rows[i + 1] if i + 1 < len(rows) and rows[i + 1]["role"] == "agent" else None
            history = [[x["role"], x["text"]] for x in rows[:i] if x["session"] == r["session"] and x["text"]]
            prev_agent = next((h[1] for h in reversed(history) if h[0] == "agent"), None)
            logged = nxt["text"] if nxt else ""
            sid = infer_position(brief, r["text"], logged)
            if sid is None and not _ANY_STORY.search(r["text"]):
                sid = last_pos.get(r["session"])  # a follow-up stays on the story the last one was about
            last_pos[r["session"]] = sid
            items.append(
                {
                    "id": "",
                    "question": r["text"],
                    "kind": kind_of(r["text"]),
                    "history": history,
                    "awaiting_reply": last_question(prev_agent) if prev_agent else None,
                    "position": {"segment_id": sid} if sid else None,
                    "brief_completed": sid is None,
                    "position_basis": "inferred from the question's words (exports have no position)",
                    "context_id": ex.brief_id,
                    "memory_id": ex.name,
                    "provenance": {
                        "export": ex.path,
                        "git_ref": ex.ref or "working tree",
                        "commit": ex.commit,
                        "session": r["session"],
                        "at": r["at"],
                        "local_date": str(brief.local_date),
                    },
                    # For the error analysis only: an older agent version, another brief state and
                    # live search. NOT a comparison arm (docs/eval-plan.md § T3).
                    "logged_answer": logged,
                }
            )
    for n, it in enumerate(items, 1):
        it["id"] = f"t3-{n:03d}"
    return items, skipped


def memory_context(memory: dict[str, Any]) -> dict[str, Any]:
    """The parts of `memory.json` the voice session reads: interests (as `Interest`) and the open
    questions it lists (status open / researching)."""
    from app.db.memory_io import row_to_interest

    return {
        "interests": [row_to_interest(r).model_dump(mode="json") for r in memory.get("interests", [])],
        "open_questions": [
            {"question": q["question"], "status": q["status"]} for q in memory.get("open_questions", [])
        ],
    }


def write_contexts(exports: list[Export], items: list[dict[str, Any]], out: Path) -> None:
    """data/contexts/<brief_id>/{brief,source_packs,stored_set,story_notes}.json and
    memory/<export>.json, for the briefs and memories the items use."""
    used = {(it["context_id"], it["memory_id"]) for it in items}
    for ex in exports:
        if (ex.brief_id, ex.name) not in used:
            continue
        d = out / ex.brief_id
        (d / "memory").mkdir(parents=True, exist_ok=True)
        payload = {
            "brief.json": {"id": ex.brief_id, "script": ex.files["brief.json"]["script"]},
            "source_packs.json": ex.files["source_packs.json"],
            "stored_set.json": ex.files["stored_set.json"],
            "story_notes.json": ex.files["story_notes.json"],
        }
        for f, v in payload.items():
            p = d / f
            if not p.exists():
                p.write_text(json.dumps(v, indent=1, ensure_ascii=False) + "\n")
        (d / "memory" / f"{ex.name}.json").write_text(
            json.dumps(memory_context(ex.files["memory.json"]), indent=1, ensure_ascii=False) + "\n"
        )
