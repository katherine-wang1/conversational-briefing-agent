"""Voice evaluation (docs/eval-plan.md): T3 spoken answers (`python -m eval.voice_eval.t3`) and
T4 conversation control (`python -m eval.voice_eval.t4`).

Both drive the app's own `VoiceSession` in text mode, in process, with a `MemorySessionStore` (no
Postgres, no WebSocket). Shared pieces live in `harness.py`; the fixed contexts (briefs, packs, stored
sets, story notes, memory) taken from Kate's session exports live in `data/contexts/`.
"""
