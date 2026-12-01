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


async def render_brief_audio(
    script: BriefScript,
    tts: TTSProvider,
    storage: AudioStorage,
    *,
    concurrency: int = 4,
    voice: str | None = None,
    max_skipped: int = MAX_SKIPPED_SENTENCES,
    done: list[AudioSegment] | None = None,
) -> AudioManifest:
    sem = asyncio.Semaphore(concurrency)
    starts = story_starts(script)
    sents = script.sentences
    index = {s.sid: i for i, s in enumerate(sents)}
    reuse = {seg.sid: seg for seg in done or [] if seg.sid in index and not seg.covers}

    async def store(first: BriefSentence, text: str, context: str | None, covers: list[str]) -> AudioSegment:
        async with sem:
            audio = await tts.synthesize(text, voice=voice, context=context)
        ext = audio.format if audio.format in CONTENT_TYPES else "mp3"
        data, dur = audio.data, audio.duration_ms
        if first.sid in starts and ext == "wav":
            padded = pad_wav(data, STORY_PAUSE_MS)
            if padded is not data:
                data, dur = padded, dur + STORY_PAUSE_MS
        path = audio_path(script.user_id, script.brief_id, first.sid, ext)
        await storage.put(path, data, CONTENT_TYPES[ext])
        return AudioSegment(
            sid=first.sid, url=path, duration_ms=dur, story_ref=first.story_ref, covers=covers
        )

    def context_before(i: int) -> str | None:
        return _text(sents[i - 1]) if i > 0 else None

    async def one(i: int) -> AudioSegment | None:
        s = sents[i]
        if s.sid in reuse:
            return reuse[s.sid]
        try:
            return await store(s, _text(s), context_before(i), [])
        except SpeechMismatch as e:
            log.warning(
                "tts_render %s: %s refused alone (%s); folding it into a neighbour", script.brief_id, s.sid, e
            )
            mismatches.append(str(e))
            return None

    mismatches: list[str] = []
    got = await asyncio.gather(*(one(i) for i in range(len(sents))), return_exceptions=True)
    errors = [g for g in got if isinstance(g, BaseException)]
    segs: list[AudioSegment | None] = [g if isinstance(g, AudioSegment) else None for g in got]
    if errors:
        raise PartialRender(str(errors[0]), [x for x in segs if x is not None]) from errors[0]

    # Fold each refused sentence into its neighbour's audio, in order.
    skipped: list[str] = []
    for i, seg in enumerate(segs):
        if seg is not None or any(sents[i].sid in (x.covers if x else []) for x in segs):
            continue
        j = i - 1
        while j >= 0 and segs[j] is None:
            j -= 1
        if j >= 0:
            host = segs[j]
            assert host is not None
            first = sents[j]
            parts = [first, *[sents[index[c]] for c in host.covers], sents[i]]
            covers = [*host.covers, sents[i].sid]
        elif i + 1 < len(sents):
            first, parts, covers = sents[i], [sents[i], sents[i + 1]], [sents[i + 1].sid]
        else:
            skipped.append(sents[i].sid)
            continue
        try:
            merged = await store(
                first, " ".join(_text(p) for p in parts), context_before(index[first.sid]), covers
            )
        except SpeechMismatch as e:
            log.warning("tts_render %s: %s left out of the audio (%s)", script.brief_id, sents[i].sid, e)
            skipped.append(sents[i].sid)
            continue
        segs[index[first.sid]] = merged
        if j < 0:  # folded forward: the next sentence's own segment is replaced
            segs[i + 1] = None
        log.info("tts_render %s: %s folded into %s's audio", script.brief_id, sents[i].sid, first.sid)

    covered = {c for x in segs if x for c in x.covers}
    out = [x for k, x in enumerate(segs) if x is not None and sents[k].sid not in covered]
    if len(skipped) > max_skipped:
        raise PartialRender(
            f"{len(skipped)} sentences could not be read aloud {skipped}: "
            + (mismatches[0] if mismatches else ""),
            out,
        )
    return AudioManifest(brief_id=script.brief_id, segments=out, skipped=skipped)
