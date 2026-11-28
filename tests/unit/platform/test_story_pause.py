import io
import wave

from app.speech.render import pad_wav


def test_pad_wav_prepends_silence():
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(b"\x01\x00" * 2400)  # 100 ms
    out = pad_wav(buf.getvalue(), 700)
    with wave.open(io.BytesIO(out)) as w:
        assert w.getnframes() == 2400 + 16800
    assert pad_wav(b"not a wav", 700) == b"not a wav"
