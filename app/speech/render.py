"""Brief pre-render (job `tts_render`): one short audio file per brief sentence → AudioManifest.

`AudioSegment.url` holds the storage path (`{user_id}/{brief_id}/{sid}.{mp3|wav}`, by the provider's
output format); the API resolves it
to a playable URL (signed in prod) when serving the brief.
"""

from __future__ import annotations

import asyncio
import io
import logging
import wave

from app.contracts.brief import AudioManifest, AudioSegment, BriefScript
from app.speech.base import SpeechMismatch, TTSProvider
from app.speech.sentence_splitter import strip_citations
from app.speech.storage import AudioStorage

log = logging.getLogger(__name__)

# A sentence the TTS model won't read as written (2026-12-01 live run: gpt-audio answered "Newer
# reports suggest she is an asset of China's Ministry of State Security." with "I'm here to help you
# with reliable information…" on every attempt) is left out of the audio rather than failing the
# whole brief (and its job retries re-rendering every sentence). More than this many and the
# render fails as before.
MAX_SKIPPED_SENTENCES = 2

CONTENT_TYPES = {"mp3": "audio/mpeg", "wav": "audio/wav", "ogg": "audio/ogg", "opus": "audio/ogg"}


STORY_PAUSE_MS = 700  # silence before each new story (Kate, 2026-11-28: not enough pause between stories)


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


async def render_brief_audio(
    script: BriefScript,
    tts: TTSProvider,
    storage: AudioStorage,
    *,
    concurrency: int = 4,
    voice: str | None = None,
    max_skipped: int = MAX_SKIPPED_SENTENCES,
) -> AudioManifest:
    sem = asyncio.Semaphore(concurrency)
    starts = story_starts(script)

    skipped: list[tuple[str, SpeechMismatch]] = []

    async def one(sentence) -> AudioSegment | None:  # noqa: ANN001
        text, _ = strip_citations(sentence.text)
        async with sem:
            try:
                audio = await tts.synthesize(text, voice=voice)
            except SpeechMismatch as e:
                skipped.append((sentence.sid, e))
                return None
        ext = audio.format if audio.format in CONTENT_TYPES else "mp3"
        data, dur = audio.data, audio.duration_ms
        if sentence.sid in starts and ext == "wav":
            padded = pad_wav(data, STORY_PAUSE_MS)
            if padded is not data:
                data, dur = padded, dur + STORY_PAUSE_MS
        path = audio_path(script.user_id, script.brief_id, sentence.sid, ext)
        await storage.put(path, data, CONTENT_TYPES[ext])
        return AudioSegment(sid=sentence.sid, url=path, duration_ms=dur, story_ref=sentence.story_ref)

    segments = await asyncio.gather(*(one(s) for s in script.sentences))
    if len(skipped) > max_skipped:
        raise skipped[0][1]
    for sid, e in skipped:
        log.warning("tts_render %s: %s left out of the audio (%s)", script.brief_id, sid, e)
    return AudioManifest(brief_id=script.brief_id, segments=[s for s in segments if s is not None])
