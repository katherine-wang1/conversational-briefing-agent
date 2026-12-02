"""Brief pre-render (job `tts_render`): one short audio file per brief sentence → AudioManifest.

`AudioSegment.url` holds the storage path (`{user_id}/{brief_id}/{sid}.{mp3|wav}`, by the provider's
output format); the API resolves it to a playable URL (signed in prod) when serving the brief.

A sentence the TTS model won't read as written (2026-12-01 live run: gpt-audio answered "Newer reports
suggest she is an asset of China's Ministry of State Security." with "I'm here to help you with reliable
information…" on every attempt) is never skipped silently (ARCH-1, `docs/design/dropped-sentences.md`):

1. the provider's retry already sends the sentence before it as context ("do not read");
2. if that fails too, the sentence is **folded** into its neighbour's audio: the previous sentence and it
   are read as one script, stored as the previous sentence's segment, which then `covers` its sid (the
   next sentence when it is the first one);
3. only if folding fails is it left out, listed in `AudioManifest.skipped` (and the live log); more than
   `MAX_SKIPPED_SENTENCES` such sentences fail the render as before.

`done`: segments already rendered by an earlier attempt of the same job; they are reused, not rendered
again (a retry used to re-render every sentence).
"""

from __future__ import annotations

import asyncio
import io
import logging
import wave

from app.contracts.brief import AudioManifest, AudioSegment, BriefScript, BriefSentence
from app.speech.base import SpeechMismatch, SpeechUnavailable, TTSProvider
from app.speech.sentence_splitter import strip_citations
from app.speech.storage import AudioStorage

log = logging.getLogger(__name__)

MAX_SKIPPED_SENTENCES = 2

CONTENT_TYPES = {"mp3": "audio/mpeg", "wav": "audio/wav", "ogg": "audio/ogg", "opus": "audio/ogg"}


STORY_PAUSE_MS = 700  # silence before each new story (Kate, 2026-11-28: not enough pause between stories)


class PartialRender(SpeechUnavailable):
    """The render failed (provider error, or too many sentences refused); `segments` holds what was
    rendered, so the job's retry reuses it."""

    def __init__(self, msg: str, segments: list[AudioSegment]):
        super().__init__(msg)
        self.segments = segments


def story_starts(script: BriefScript) -> set[str]:
    """Sids of the first sentence of each story (its bridge, or its first story sentence)."""
    out, prev = set(), None
    for s in script.sentences:
        if s.story_ref and s.kind in ("transition", "story") and s.story_ref != prev:
            out.add(s.sid)
        if s.story_ref:
            prev = s.story_ref
    return out


def pad_wav(data: bytes, ms: int) -> bytes:
    """Prepend `ms` of silence to a PCM WAV file; other data is returned unchanged."""
    try:
        with wave.open(io.BytesIO(data)) as w:
            params, frames = w.getparams(), w.readframes(w.getnframes())
    except (wave.Error, EOFError):
        return data
    silence = b"\x00" * (int(params.framerate * ms / 1000) * params.sampwidth * params.nchannels)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setparams(params)
        out.writeframes(silence + frames)
    return buf.getvalue()


def audio_path(user_id: str, brief_id: str, sid: str, ext: str = "mp3") -> str:
    return f"{user_id}/{brief_id}/{sid}.{ext}"


def _text(s: BriefSentence) -> str:
    return strip_citations(s.text)[0].strip()


BRIDGE_PAUSE_MS = 1200  # per-story audio: the break before each story's signpost (Kate, 2026-12-02)
AFTER_BRIDGE_MS = 400  # between the signpost and the story
OUTRO_PAUSE_MS = 800


def story_blocks(script: BriefScript) -> list[tuple[list[int], int]]:
    """Per-story audio (narrative brief): (sentence indexes, pause before ms) per recording. The intro and
    rundown are one recording; each story is its signpost, then its paragraph (with any closing lines);
    the outro is one. Reading a paragraph in one TTS call keeps the intonation flowing across sentences
    (per-sentence calls reset it every sentence)."""
    sents = script.sentences
    out: list[tuple[list[int], int]] = []
    i = 0
    while i < len(sents):
        s = sents[i]
        if s.story_ref is None:
            j = i
            while j < len(sents) and sents[j].story_ref is None and sents[j].kind == s.kind:
                j += 1
            out.append((list(range(i, j)), OUTRO_PAUSE_MS if s.kind == "outro" else 0))
            i = j
            continue
        ref = s.story_ref
        j = i
        while j < len(sents) and sents[j].story_ref == ref:
            j += 1
        idx = list(range(i, j))
        bridge = []
        while idx and sents[idx[0]].kind == "transition":
            bridge.append(idx.pop(0))
        if bridge:
            out.append((bridge, BRIDGE_PAUSE_MS))
        if idx:
            out.append((idx, AFTER_BRIDGE_MS if bridge else BRIDGE_PAUSE_MS))
        i = j
    return out


def _starts(sents: list[BriefSentence], pause_ms: int, audio_ms: int) -> list[int]:
    """Estimated start of each sentence in a recording, by word count (for interrupts and resume)."""
    words = [max(1, len(_text(s).split())) for s in sents]
    total, acc, out = sum(words), 0, []
    for w in words:
        out.append(pause_ms + round(audio_ms * acc / total))
        acc += w
    return out


async def render_brief_audio(
    script: BriefScript,
    tts: TTSProvider,
    storage: AudioStorage,
    *,
    concurrency: int = 4,
    voice: str | None = None,
    max_skipped: int = MAX_SKIPPED_SENTENCES,
    done: list[AudioSegment] | None = None,
    by_story: bool = False,
) -> AudioManifest:
    sem = asyncio.Semaphore(concurrency)
    starts = story_starts(script)
    sents = script.sentences
    index = {s.sid: i for i, s in enumerate(sents)}
    reuse = {seg.sid: seg for seg in done or [] if seg.sid in index}

    async def store(first: int, parts: list[int], context: str | None, pause_ms: int) -> AudioSegment:
        text = " ".join(_text(sents[k]) for k in parts)
        async with sem:
            audio = await tts.synthesize(text, voice=voice, context=context)
        ext = audio.format if audio.format in CONTENT_TYPES else "mp3"
        data, dur = audio.data, audio.duration_ms
        pad = 0
        if pause_ms and ext == "wav":
            padded = pad_wav(data, pause_ms)
            if padded is not data:
                data, dur, pad = padded, dur + pause_ms, pause_ms
        head = sents[first]
        path = audio_path(script.user_id, script.brief_id, head.sid, ext)
        await storage.put(path, data, CONTENT_TYPES[ext])
        covers = [sents[k].sid for k in parts if k != first]
        return AudioSegment(
            sid=head.sid,
            url=path,
            duration_ms=dur,
            story_ref=head.story_ref,
            covers=covers,
            starts_ms=_starts([sents[k] for k in parts], pad, dur - pad) if covers else [],
        )

    def context_before(i: int) -> str | None:
        return _text(sents[i - 1]) if i > 0 else None

    if by_story:
        blocks = story_blocks(script)
    else:
        blocks = [([i], STORY_PAUSE_MS if s.sid in starts else 0) for i, s in enumerate(sents)]
    pause_of = {b[0]: p for b, p in blocks}
    mismatches: list[str] = []

    async def one(block: list[int], pause_ms: int) -> list[AudioSegment | None]:
        """Segments for the block's sentences, by position: the head carries the recording, the rest None."""
        head = sents[block[0]]
        hit = reuse.get(head.sid)
        if hit is not None and hit.covers == [sents[k].sid for k in block[1:]]:
            return [hit, *[None] * (len(block) - 1)]
        try:
            return [
                await store(block[0], block, context_before(block[0]), pause_ms),
                *[None] * (len(block) - 1),
            ]
        except SpeechMismatch as e:
            if len(block) == 1:
                log.warning(
                    "tts_render %s: %s refused alone (%s); folding it into a neighbour",
                    script.brief_id,
                    head.sid,
                    e,
                )
                mismatches.append(str(e))
                return [None]
        # A paragraph the model won't read in one go: read it sentence by sentence instead.
        log.warning("tts_render %s: %s read sentence by sentence", script.brief_id, head.sid)
        parts = [await one([k], pause_ms if n == 0 else 0) for n, k in enumerate(block)]
        return [p[0] for p in parts]

    got = await asyncio.gather(*(one(b, p) for b, p in blocks), return_exceptions=True)
    errors = [g for g in got if isinstance(g, BaseException)]
    segs: list[AudioSegment | None] = [None] * len(sents)
    for (block, _), g in zip(blocks, got, strict=True):
        if not isinstance(g, BaseException):
            for k, seg in zip(block, g, strict=True):
                segs[k] = seg
    if errors:
        raise PartialRender(str(errors[0]), [x for x in segs if x is not None]) from errors[0]

    def covered_now() -> set[str]:
        return {c for x in segs if x for c in x.covers}

    # Fold each refused sentence into its neighbour's audio, in order.
    skipped: list[str] = []
    for i in range(len(sents)):
        if segs[i] is not None or sents[i].sid in covered_now():
            continue
        j = i - 1
        while j >= 0 and segs[j] is None:
            j -= 1
        if j >= 0:
            host = segs[j]
            assert host is not None
            parts = [j, *[index[c] for c in host.covers], i]
            first = j
        elif i + 1 < len(sents):
            first, parts = i, [i, i + 1]
        else:
            skipped.append(sents[i].sid)
            continue
        try:
            pause = pause_of.get(first, STORY_PAUSE_MS if sents[first].sid in starts else 0)
            merged = await store(first, parts, context_before(first), pause)
        except SpeechMismatch as e:
            log.warning("tts_render %s: %s left out of the audio (%s)", script.brief_id, sents[i].sid, e)
            skipped.append(sents[i].sid)
            continue
        segs[first] = merged
        if j < 0:  # folded forward: the next sentence's own segment is replaced
            segs[i + 1] = None
        log.info("tts_render %s: %s folded into %s's audio", script.brief_id, sents[i].sid, sents[first].sid)

    covered = covered_now()
    out = [x for k, x in enumerate(segs) if x is not None and sents[k].sid not in covered]
    if len(skipped) > max_skipped:
        raise PartialRender(
            f"{len(skipped)} sentences could not be read aloud {skipped}: "
            + (mismatches[0] if mismatches else ""),
            out,
        )
    return AudioManifest(brief_id=script.brief_id, segments=out, skipped=skipped)
