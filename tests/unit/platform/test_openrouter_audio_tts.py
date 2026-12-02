"""OpenRouterAudioTTS against a fake HTTP transport (no live calls)."""

from __future__ import annotations

import base64
import io
import json
import wave
from datetime import date
from uuid import uuid4

import httpx
import pytest

from app.config.settings import Settings
from app.contracts.brief import BriefScript, BriefSentence
from app.llm.ledger import Ledger, MemoryLedgerSink
from app.speech import OpenRouterAudioTTS, SpeechUnavailable, build_tts
from app.speech.openrouter_audio import SAMPLE_RATE, transcript_gap
from app.speech.render import PartialRender, render_brief_audio
from app.speech.storage import LocalDiskStorage

PCM = b"\x01\x00" * SAMPLE_RATE  # 1 s of near-silence


def sse(transcript: str, pcm: bytes = PCM, cost: float = 0.0004) -> bytes:
    half = len(pcm) // 2
    events = [
        {"choices": [{"delta": {"role": "assistant", "audio": {"transcript": transcript[:5]}}}]},
        {"choices": [{"delta": {"audio": {"data": base64.b64encode(pcm[:half]).decode()}}}]},
        {
            "choices": [
                {
                    "delta": {
                        "audio": {"transcript": transcript[5:], "data": base64.b64encode(pcm[half:]).decode()}
                    }
                }
            ]
        },
        {
            "choices": [{"delta": {}, "finish_reason": "stop"}],
            "usage": {
                "prompt_tokens": 90,
                "completion_tokens": 120,
                "cost": cost,
                "completion_tokens_details": {"audio_tokens": 100},
            },
        },
    ]
    return ("".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n").encode()


def script_of(body: dict) -> str:
    content = body["messages"][-1]["content"]
    return content.split("<script>", 1)[1].removesuffix("</script>")


class FakeOpenRouter:
    def __init__(self, transcripts: list[str] | None = None, status: int = 200):
        self.transcripts = transcripts
        self.status = status
        self.bodies: list[dict] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        self.bodies.append(body)
        assert req.headers["authorization"] == "Bearer test-key"
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "nope"}})
        script = script_of(body)
        t = self.transcripts.pop(0) if self.transcripts else script
        return httpx.Response(200, content=sse(t), headers={"content-type": "text/event-stream"})


def make(fake: FakeOpenRouter, **kw) -> tuple[OpenRouterAudioTTS, MemoryLedgerSink]:
    sink = MemoryLedgerSink()
    tts = OpenRouterAudioTTS(
        "test-key", client=httpx.AsyncClient(transport=httpx.MockTransport(fake)), ledger=Ledger([sink]), **kw
    )
    return tts, sink


async def test_synthesize_returns_wav_and_records_spend():
    fake = FakeOpenRouter()
    tts, sink = make(fake, voice="nova")
    audio = await tts.synthesize("It has a 1-million-token context window.")
    assert audio.format == "wav"
    assert audio.duration_ms == 1000
    with wave.open(io.BytesIO(audio.data)) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, SAMPLE_RATE)
        assert w.readframes(w.getnframes()) == PCM
    body = fake.bodies[0]
    assert body["model"] == "openai/gpt-audio-mini"
    assert body["modalities"] == ["text", "audio"]
    assert body["audio"] == {"voice": "nova", "format": "pcm16"}
    assert body["stream"] is True
    assert "temperature" not in body  # temperature 0 makes the audio run on (spike, 2026-11-06)
    assert body["max_tokens"] == 100 + 20 * 6
    assert body["messages"][-1]["content"] == "<script>It has a 1-million-token context window.</script>"
    [rec] = sink.records
    assert (rec.role, rec.provider, rec.tokens_in, rec.tokens_out) == ("tts", "openrouter", 90, 120)
    assert rec.ok
    assert rec.cost_usd == pytest.approx(0.0004) and rec.stream and rec.ttft_ms is not None


async def test_voice_override_per_call():
    fake = FakeOpenRouter()
    tts, _ = make(fake)
    await tts.synthesize("Hello there.", voice="shimmer")
    assert fake.bodies[0]["audio"]["voice"] == "shimmer"


async def test_dropped_words_trigger_one_retry_then_pass():
    text = "Here is the short answer: it has a 1-million-token context window."
    fake = FakeOpenRouter(["It has a 1-million-token context window.", text])
    tts, sink = make(fake)
    audio = await tts.synthesize(text)
    assert audio.format == "wav" and len(fake.bodies) == 2
    assert [r.kind for r in sink.records] == ["call", "repair"]


async def test_persistent_mismatch_raises():
    text = "Here is the short answer: it has a 1-million-token context window."
    fake = FakeOpenRouter(["It has a 1-million-token context window."] * 2)
    tts, _ = make(fake)
    with pytest.raises(SpeechUnavailable, match="did not match"):
        await tts.synthesize(text)
    assert len(fake.bodies) == 2


async def test_runaway_audio_is_rejected():
    class Runaway(FakeOpenRouter):
        def __call__(self, req: httpx.Request) -> httpx.Response:
            self.bodies.append(json.loads(req.content))
            return httpx.Response(200, content=sse("Hello.", pcm=PCM * 30))  # 30 s for one word

    fake = Runaway()
    tts, sink = make(fake)
    with pytest.raises(SpeechUnavailable, match="audio 30000 ms"):
        await tts.synthesize("Hello.")
    assert len(fake.bodies) == 2 and len(sink.records) == 2


async def test_http_error_raises_and_is_recorded():
    tts, sink = make(FakeOpenRouter(status=400))
    with pytest.raises(SpeechUnavailable, match="HTTP 400"):
        await tts.synthesize("Hello.")
    assert sink.records[0].ok is False


async def test_spend_cap_blocks_call():
    fake = FakeOpenRouter()
    sink = MemoryLedgerSink()
    ledger = Ledger([sink], spend_cap_usd=0.0)
    tts = OpenRouterAudioTTS(
        "test-key", client=httpx.AsyncClient(transport=httpx.MockTransport(fake)), ledger=ledger
    )
    with pytest.raises(SpeechUnavailable, match="spend cap"):
        await tts.synthesize("Hello.")
    assert fake.bodies == []


def test_transcript_gap_ignores_punctuation_and_homophone_spelling():
    exp = "Ricursive estimates development cost was 32 million dollars, about one-tenth of the leader."
    assert transcript_gap(exp, exp.replace("Ricursive", "Recursive").replace(",", "")) == 0
    assert transcript_gap("You can adjust a GIF's speed.", "You can adjust a GIF’s speed") == 0
    assert transcript_gap("Here is the short answer: it is big.", "It is big.") == 5


def test_build_tts_selects_openrouter_audio(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    ledger = Ledger([MemoryLedgerSink()])
    s = Settings(_env_file=None, tts_provider="openrouter_audio", tts_voice="echo")
    tts = build_tts(s, ledger=ledger)
    assert isinstance(tts, OpenRouterAudioTTS)
    assert (tts.model, tts.voice, tts.ledger) == ("openai/gpt-audio-mini", "echo", ledger)
    monkeypatch.delenv("OPENROUTER_API_KEY")
    assert build_tts(Settings(_env_file=None, tts_provider="openrouter_audio")) is None


async def test_render_brief_audio_writes_wav_segments(tmp_path):
    script = BriefScript(
        brief_id="br_test",
        user_id=str(uuid4()),
        local_date=date(2026, 11, 6),
        stories=[],
        est_duration_s=10,
        sentences=[
            BriefSentence(sid="s000", text="Good morning.", kind="intro"),
            BriefSentence(
                sid="s001",
                text="It has a 1-million-token context window. [p:abc]",
                kind="story",
                story_ref="st1",
            ),
        ],
    )
    fake = FakeOpenRouter()
    tts, _ = make(fake)
    manifest = await render_brief_audio(script, tts, LocalDiskStorage(str(tmp_path)))
    assert [s.url.rsplit("/", 1)[-1] for s in manifest.segments] == ["s000.wav", "s001.wav"]
    # s001 starts a story: 700 ms of silence before it (STORY_PAUSE_MS)
    assert [s.duration_ms for s in manifest.segments] == [1000, 1700]
    assert (tmp_path / manifest.segments[1].url).read_bytes()[:4] == b"RIFF"
    sent = sorted(b["messages"][-1]["content"] for b in fake.bodies)
    assert "<script>It has a 1-million-token context window.</script>" in sent  # citations stripped


def _script(n: int) -> BriefScript:
    return BriefScript(
        brief_id="br_test",
        user_id=str(uuid4()),
        local_date=date(2026, 12, 1),
        stories=[],
        est_duration_s=10,
        sentences=[
            BriefSentence(sid=f"s{i:03d}", text=f"Sentence number {i} is here.", kind="intro")
            for i in range(n)
        ],
    )


class RefusesSome(FakeOpenRouter):
    """Answers the given sentences with a reply instead of reading them (the 2026-12-01 live case)."""

    def __init__(self, refuse: set[str], *, always: bool = False, never: set[str] | None = None):
        super().__init__()
        self.refuse = refuse
        self.always = always  # refused even with context
        self.never = never or set()  # scripts refused whatever they contain (e.g. a folded pair)

    def __call__(self, req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        self.bodies.append(body)
        script = script_of(body)
        # Refused when read alone; with the sentence before it as context it is read (unless `always`).
        alone = "<context>" not in body["messages"][-1]["content"]
        refused = script in self.refuse and (alone or self.always) or script in self.never
        t = "I'm here to help you with reliable information and support." if refused else script
        return httpx.Response(200, content=sse(t), headers={"content-type": "text/event-stream"})


async def test_refused_sentence_is_retried_with_the_previous_sentence_as_context(tmp_path):
    fake = RefusesSome({"Sentence number 2 is here."})
    tts, _ = make(fake)
    manifest = await render_brief_audio(_script(4), tts, LocalDiskStorage(str(tmp_path)))
    assert [s.sid for s in manifest.segments] == ["s000", "s001", "s002", "s003"] and not manifest.skipped
    retry = [b for b in fake.bodies if "<context>" in b["messages"][-1]["content"]]
    assert len(retry) == 1
    assert retry[0]["messages"][-1]["content"].startswith("<context>Sentence number 1 is here.</context>")
    assert "Never read the context" in retry[0]["messages"][0]["content"]


async def test_sentence_refused_even_with_context_is_folded_into_the_previous_one(tmp_path):
    fake = RefusesSome({"Sentence number 2 is here."}, always=True)
    tts, _ = make(fake)
    manifest = await render_brief_audio(_script(4), tts, LocalDiskStorage(str(tmp_path)))
    assert [s.sid for s in manifest.segments] == ["s000", "s001", "s003"]
    assert manifest.segments[1].covers == ["s002"] and not manifest.skipped
    assert "Sentence number 1 is here. Sentence number 2 is here." in [script_of(b) for b in fake.bodies]


async def test_first_sentence_refused_is_folded_forward(tmp_path):
    fake = RefusesSome({"Sentence number 0 is here."}, always=True)
    tts, _ = make(fake)
    manifest = await render_brief_audio(_script(3), tts, LocalDiskStorage(str(tmp_path)))
    assert [(s.sid, s.covers) for s in manifest.segments] == [("s000", ["s001"]), ("s002", [])]


async def test_sentence_that_cannot_be_folded_is_listed_as_skipped(tmp_path):
    pair = "Sentence number 1 is here. Sentence number 2 is here."
    fake = RefusesSome({"Sentence number 2 is here."}, always=True, never={pair})
    tts, _ = make(fake)
    manifest = await render_brief_audio(_script(4), tts, LocalDiskStorage(str(tmp_path)))
    assert [s.sid for s in manifest.segments] == ["s000", "s001", "s003"] and manifest.skipped == ["s002"]


async def test_render_still_fails_when_many_sentences_will_not_read(tmp_path):
    texts = {f"Sentence number {i} is here." for i in range(4)}
    fake = RefusesSome(texts, always=True, never={f"{a} {b}" for a in texts for b in texts})
    tts, _ = make(fake)
    with pytest.raises(PartialRender, match="did not match"):
        await render_brief_audio(_script(4), tts, LocalDiskStorage(str(tmp_path)))


async def test_retry_reuses_segments_already_rendered(tmp_path):
    fake = FakeOpenRouter()
    tts, _ = make(fake)
    first = await render_brief_audio(_script(3), tts, LocalDiskStorage(str(tmp_path)))
    n = len(fake.bodies)
    again = await render_brief_audio(
        _script(3), tts, LocalDiskStorage(str(tmp_path)), done=first.segments[:2]
    )
    assert len(fake.bodies) == n + 1 and [s.sid for s in again.segments] == ["s000", "s001", "s002"]


async def test_render_provider_failure_is_not_skipped(tmp_path):
    tts, _ = make(FakeOpenRouter(status=500))
    with pytest.raises(SpeechUnavailable, match="HTTP 500"):
        await render_brief_audio(_script(2), tts, LocalDiskStorage(str(tmp_path)))


def _story_script() -> BriefScript:
    def S(sid, text, kind, ref=None):  # noqa: ANN001,ANN202
        return BriefSentence(sid=sid, text=text, kind=kind, story_ref=ref)

    return BriefScript(
        brief_id="br_story", user_id=str(uuid4()), local_date=date(2026, 12, 2), stories=[],
        est_duration_s=30,
        sentences=[
            S("s000", "Good morning.", "intro"),
            S("s001", "You have two stories today.", "intro"),
            S("s002", "Acme shipped its battery. [p:a]", "story", "a"),
            S("s003", "It charges in ten minutes and the company plans a second plant.", "story", "a"),
            S("s004", "Next, a story about chips.", "transition", "b"),
            S("s005", "Bolt opened a plant.", "story", "b"),
            S("s006", "That's the brief.", "outro"),
            S("s007", "What would you like to dig into?", "outro"),
        ],
    )


async def test_by_story_reads_each_paragraph_in_one_recording(tmp_path):
    fake = FakeOpenRouter()
    tts, _ = make(fake)
    m = await render_brief_audio(_story_script(), tts, LocalDiskStorage(str(tmp_path)), by_story=True)
    assert [(s.sid, s.covers) for s in m.segments] == [
        ("s000", ["s001"]), ("s002", ["s003"]), ("s004", []), ("s005", []), ("s006", ["s007"]),
    ]
    scripts = [script_of(b) for b in fake.bodies]
    para = "Acme shipped its battery. It charges in ten minutes and the company plans a second plant."
    assert para in scripts
    # 1 s of audio per call (the fake), plus the pause: 1.2 s before the signpost, 0.4 s before its story
    dur = {s.sid: s.duration_ms for s in m.segments}
    assert dur["s002"] == 1000 + 1200 and dur["s004"] == 1000 + 1200 and dur["s005"] == 1000 + 400
    # the second sentence starts after the pause, in proportion to the words before it
    assert m.segments[1].starts_ms[0] == 1200 and 1200 < m.segments[1].starts_ms[1] < 2200


async def test_by_story_paragraph_refused_whole_is_read_sentence_by_sentence(tmp_path):
    para = "Acme shipped its battery. It charges in ten minutes and the company plans a second plant."
    fake = RefusesSome(set(), always=True, never={para})
    tts, _ = make(fake)
    m = await render_brief_audio(_story_script(), tts, LocalDiskStorage(str(tmp_path)), by_story=True)
    assert [s.sid for s in m.segments][:4] == ["s000", "s002", "s003", "s004"] and not m.skipped
