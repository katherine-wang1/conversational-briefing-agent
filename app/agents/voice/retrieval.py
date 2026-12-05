"""Option B v3: code selects a turn's candidate evidence (docs/design/planner-speaker.md, "v3").

At the start of a turn, before any model call, `EvidenceRetriever.retrieve` ranks everything an answer
can rest on against the listener's words and the recent conversation:

- CORPUS facts and reactions (from the source packs), and their passages;
- the stored set's one-line summaries (`stored:<story>`);
- story notes (`note:<story>:<n>`), once loaded or returned by get_story;
- search results from earlier turns (their doc ids).

Ranking is BM25 (lexical, no dependency, about a millisecond for a few hundred items), plus a bonus for
the story in focus (the one playing when they interrupted, or the last one discussed). The speaker
starts on this set at once, so it knows its evidence from its first token; the planner judges whether
the same set answers the question (`coverage`), and code decides what to do about it
(`dialogue.coverage_step`).

A local embedding model (fastembed, `newsroom` extra) was measured for this: about 4 ms a query, but
0.7 s to embed 300 items and 1–5 s to load, which would have to happen at session start in the web
process (and its memory). BM25 is used; see the design doc.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

from app.agents.voice.context import PASSAGE_CHARS, note_cite_id, stored_cite_id
from app.contracts.brief import SourcePack
from app.contracts.notes import StoredStory, StoryNote
from app.tools.untrusted import wrap_untrusted

# At most this many items of each kind go to the speaker and the planner (about 1.5k tokens in all).
CAPS = {"fact": 8, "passage": 3, "stored": 2, "web": 4}
MIN_RELATIVE = 0.2  # an item scoring under this share of the best item's score is noise
FOCUS_BONUS = 0.35  # share of the best score added to items of the story in focus
CONTEXT_WEIGHT = 0.4  # weight of the recent conversation's words against the utterance's
CONTEXT_WEIGHT_SPECIFIC = 0.1  # ... when the utterance has two or more content words of its own
K1, B = 1.2, 0.75

_TOKEN = re.compile(r"[a-z0-9]+(?:[.\-][a-z0-9]+)*")
_STOP = frozenset(
    """a about above after again against all also am an and any are as at be because been before being
    below between both but by can could did do does doing down during each few for from further had has
    have having he her here hers him his how i if in into is it its itself just me more most my no nor
    not now of off on once only or other our out over own same she should so some such than that the
    their them then there these they this those through to too under until up very was we were what
    when where which while who whom why will with would you your yours tell know like want hear thing
    things anything something really actually right okay ok um uh mean say says said""".split()
)
_ITEM = re.compile(r"<untrusted_source\b([^>]*)>\n?(.*?)\n?</untrusted_source>", re.DOTALL)
_ATTR_ID = re.compile(r'\bid="([^"]+)"')
_CITED = re.compile(r"\[p:([^\]]+)\]")


def tokens(text: str) -> list[str]:
    """Lower-cased word tokens without stop words, suffixes folded (`_stem`)."""
    out = []
    for t in _TOKEN.findall(text.lower().replace("’", "'").replace("'s", "")):
        if t in _STOP or len(t) < 2:
            continue
        out.append(_stem(t))
    return out


def _stem(t: str) -> str:
    """A light suffix fold, the same on both sides ("raised", "raises", "raise" -> "rais")."""
    if len(t) <= 3 or not t.isalpha():
        return t
    if t.endswith("ies") and len(t) > 4:
        return t[:-3] + "y"
    for suf in ("ing", "ed", "es", "s"):
        if t.endswith(suf) and len(t) - len(suf) >= 3 and not t.endswith("ss"):
            t = t[: -len(suf)]
            break
    return t[:-1] if t.endswith("e") and len(t) > 3 else t


@dataclass
class EvidenceItem:
    """One citable item: `line` is what the models are shown (with its [p:...] markers, or wrapped with
    its id attribute), `text` what is matched."""

    id: str
    kind: str  # fact | passage | stored | web (a note fact is a "fact")
    line: str
    text: str
    story_ref: str | None = None
    score: float = 0.0
    _tf: Counter[str] = field(default_factory=Counter, repr=False)
    _len: int = 0


class EvidenceRetriever:
    def __init__(self, packs: Iterable[SourcePack] = (), stored: Iterable[StoredStory] = ()):
        self.items: list[EvidenceItem] = []
        self._ids: set[str] = set()
        self._df: Counter[str] = Counter()
        self._total_len = 0
        for p in packs:
            for f in p.facts:
                cites = " ".join(f"[p:{x}]" for x in f.passage_ids)
                self.add(
                    EvidenceItem(
                        id=f"fact:{p.story_ref}:{f.text[:60]}",
                        kind="fact",
                        line=f"- fact: {f.text} {cites}".rstrip(),
                        text=f"{p.headline}. {f.text}",
                        story_ref=p.story_ref,
                    )
                )
            if p.reaction:
                cites = " ".join(f"[p:{x}]" for x in p.reaction_passage_ids)
                self.add(
                    EvidenceItem(
                        id=f"reaction:{p.story_ref}",
                        kind="fact",
                        line=f"- reaction: {p.reaction} {cites}".rstrip(),
                        text=f"{p.headline}. {p.reaction}",
                        story_ref=p.story_ref,
                    )
                )
            for ps in p.passages:
                body = ps.text[:PASSAGE_CHARS]
                self.add(
                    EvidenceItem(
                        id=ps.passage_id,
                        kind="passage",
                        line=wrap_untrusted(body, tool="source_pack", id=ps.passage_id, source=ps.source),
                        text=f"{p.headline}. {body}",
                        story_ref=p.story_ref,
                    )
                )
        for s in stored:
            sid = stored_cite_id(s.story_ref)
            self.add(
                EvidenceItem(
                    id=sid,
                    kind="stored",
                    line=f"- stored story {s.story_ref}: {s.headline} — {s.summary or '(none)'} [p:{sid}]",
                    text=f"{s.headline}. {s.summary or ''}",
                    story_ref=s.story_ref,
                )
            )

    def __len__(self) -> int:
        return len(self.items)

    def add(self, item: EvidenceItem) -> bool:
        if item.id in self._ids:
            return False
        toks = tokens(item.text)
        item._tf = Counter(toks)
        item._len = len(toks)
        self._df.update(item._tf.keys())
        self._total_len += item._len
        self._ids.add(item.id)
        self.items.append(item)
        return True

    def add_note(self, note: StoryNote) -> None:
        """A story note's facts, each citable as note:<story>:<n>."""
        for i, f in enumerate(note.facts):
            cid = note_cite_id(note.story_id, i)
            self.add(
                EvidenceItem(
                    id=cid,
                    kind="fact",
                    line=f"- fact: {f.text} [p:{cid}]",
                    text=f"{note.headline}. {f.text}",
                    story_ref=note.story_id,
                )
            )

    def add_result(self, text: str, story_ref: str | None = None) -> None:
        """A tool result's citable parts: wrapped items with an id and no markers of their own (search
        hits) and lines carrying [p:id] markers (note facts, a stored summary from get_story)."""
        for m in _ITEM.finditer(text):
            attrs, body = m.group(1), m.group(2)
            ident = _ATTR_ID.search(attrs)
            if ident and not _CITED.search(body):
                self.add(
                    EvidenceItem(
                        id=ident.group(1),
                        kind="web",
                        line=wrap_untrusted(body, tool="quick_search", id=ident.group(1)),
                        text=body,
                        story_ref=story_ref,
                    )
                )
                continue
            for line in body.splitlines():
                cids = _CITED.findall(line)
                if cids and line.strip().startswith("- fact"):
                    self.add(
                        EvidenceItem(
                            id=cids[0], kind="fact", line=line.strip(), text=line, story_ref=story_ref
                        )
                    )

    def _bm25(self, item: EvidenceItem, query: dict[str, float]) -> float:
        n = len(self.items)
        avg = self._total_len / n if n else 1.0
        s = 0.0
        for t, w in query.items():
            tf = item._tf.get(t, 0)
            if not tf:
                continue
            df = self._df.get(t, 0)
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
            s += w * idf * tf * (K1 + 1) / (tf + K1 * (1 - B + B * item._len / (avg or 1.0)))
        return s

    def retrieve(
        self, utterance: str, context: Iterable[str] = (), focus: str | None = None
    ) -> list[EvidenceItem]:
        """The turn's candidate evidence, best first within each kind, at most CAPS per kind: items
        matching the utterance (and, more weakly, the recent conversation), plus a bonus for the story
        in focus. With no matching words at all ("tell me more about that"), the focus story's items."""
        own = tokens(utterance)
        # the conversation resolves "it", "that one": it counts for more when the utterance says little
        weight = CONTEXT_WEIGHT if len(set(own)) < 2 else CONTEXT_WEIGHT_SPECIFIC
        query: dict[str, float] = {}
        for t in tokens(" ".join(context)):
            query[t] = max(query.get(t, 0.0), weight)
        for t in own:
            query[t] = 1.0
        scored = [(self._bm25(it, query), it) for it in self.items]
        top = max((s for s, _ in scored), default=0.0)
        bonus = FOCUS_BONUS * top if top > 0 else 1.0
        out: list[EvidenceItem] = []
        for s, it in scored:
            if focus and it.story_ref == focus:
                s += bonus
            if s <= 0 or (top > 0 and s < MIN_RELATIVE * top):
                continue
            it.score = s
            out.append(it)
        out.sort(key=lambda it: -it.score)
        picked: list[EvidenceItem] = []
        used: Counter[str] = Counter()
        for it in out:
            if used[it.kind] < CAPS.get(it.kind, 2):
                used[it.kind] += 1
                picked.append(it)
        return picked


__all__ = ["CAPS", "EvidenceItem", "EvidenceRetriever", "tokens"]
