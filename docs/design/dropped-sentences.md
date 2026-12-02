# Stop losing sentences after they're written (ARCH-1)

Status: **built 2026-12-01** on `claude/practical-cannon-tedurt` (see "Built" at the end for what
differs from the design). Plan entry: `docs/plan.md` ARCH-1. Owner: Claude, with Kate's sign-off.

## Why

Kate can hear sentences missing: a brief sentence said "she" after the sentence that introduced her
(Alice Huang) had been removed; voice answers sometimes feel cut. Sentences are removed in three
places after they're generated, and each place patches the damage instead of preventing it. Found
in the live runs of 2026-11-28 to 2026-12-01 (`docs/smoke/2026-11-28/brief_v4/results.md`,
`docs/smoke/2026-12-01/live/results.md`, Kate's session `docs/feedback/2026-12-01/`).

Constraints: OpenRouter only (Kate, 2026-12-01: no OpenAI key; dedicated TTS stays out); every news
claim in the brief stays grounded in a cited source; the evaluated setup stays replayable; voice
answers start within ~3 s; cost stays modest (a per-user brief is ~$0.10 today).

The design below came from two independent reviews (Claude in this session, and a sub-agent with
fresh context that read the code without seeing the first proposal); the sub-agent's version was
simpler and is the one adopted.

## The three places, root causes, and the fix

### 1. The brief: the claim check (C8) removes single sentences

**Today.** The writer (Sonnet, `app/agents/prompts/cos.write_brief.md` v4) writes one connected
paragraph per story with `[p:ID]` markers; code splits it into sentences (`to_sentences` in
`app/agents/cos/write.py`). C8 (`app/agents/cos/claim_check.py`, Haiku) judges **each sentence
alone** against only its cited passages, may rewrite it, re-checks the rewrite, and drops what fails.
`app/agents/cos/spoken.py` then patches the result: rebuilds a story's opening from its teaser,
keeps a story whose opening failed if two sentences survive (`KEEP_WITHOUT_LEAD`), drops near
duplicates (often created by C8 rewrites folding in the next sentence's fact). Added 2026-11-28 as
stopgaps: `restates_passage` and `_minor_edit` shortcuts, `_same` (unchanged rewrite kept).

**Root cause.** A connected paragraph is checked as isolated sentences: "she", "the deal", "the
company" can't be verified without the sentence before; when an opening sentence is cut, the
sentences that depend on it remain and dangle. Haiku's per-sentence verdicts were also erratic
(near-verbatim copies called "partial", rewrites rejected by its own second check).

**Fix: check per story with context, repair per story, never drop a lone sentence.**
1. C8 gets each story's whole paragraph plus its passages (and the story's teaser in the same call). It
   still returns a verdict per sentence id (so pronouns resolve), with a short reason instead of a
   rewrite.
2. Only for stories with a non-supported sentence: one repair call to the writer (Sonnet) with that
   story's passages, its paragraph and the flagged claims + reasons: "rewrite this paragraph without
   these claims, keeping it whole". Then one Haiku re-check of that story.
3. Still failing: drop the **whole story** and swap in a reserve (the reserve and story-count logic
   exists: `swap_thin_stories`, `selection.reserves`). Never drop a single sentence.
4. Merge the existing "under 85 % of the word budget → rewrite at full length" pass
   (`write_brief` in `write.py`) into the same repair call: one rewrite mechanism, not two.

**Remove:** C8's rewrite + second check, `_minor_edit`, `_same`, teaser-built leads in
`ensure_leads`, `KEEP_WITHOUT_LEAD`, and `drop_near_duplicates` (keep it a few runs as a logged
assertion only). Keep `restates_passage` only as a shortcut to skip the model call when every
sentence of a story restates a passage. `spoken.py` keeps the rundown, transitions and outro.

**Files:** `app/agents/cos/claim_check.py`, `app/agents/cos/pipeline.py` (C7/C8 loop),
`app/agents/cos/write.py`, `app/agents/cos/spoken.py`, prompts `cos.claim_check.md` (v4, no rewrite
section) and a repair section in `cos.write_brief.md` (or `cos.repair_story.md`), tests in
`tests/unit/cos/`.

**Trade-offs.** Check cost about the same; repair ~$0.01–0.03 per flagged story (most briefs 0–1);
latency irrelevant (offline). Grounding stronger: every final sentence is checked in its final
wording with its context, and no Haiku-written rewrite enters unchecked.

### 2. Voice answers: narration filter removes sentences

**Today.** The voice agent (Haiku, reasoning off; `app/agents/voice/session.py`, prompt
`voice.turn.md` v9) streams sentences to TTS. `is_meta_sentence` (`app/agents/voice/context.py`,
`_META` at ~line 218) drops sentences matching ~20 patterns ("I'll search for…", "The listener
said…"); the list grows with each live run.

**Root cause.** With reasoning off, the model has nowhere to put its plan, so it says it, mostly right
before a tool call. Some `_META` patterns are unanchored (e.g. `\bso you're asking (whether|if|about)`,
`plausibly refers to`) and can delete a sentence that also carried the answer: fits "answers feel cut".

**Second, separate loss.** In `speak()` (`session.py` ~line 489) a `SpeechMismatch` (TTS refused to
read) is caught as `tts_failed` and the sentence is skipped: shown on screen, never spoken.

**Fix: decide by structure, not wording.** Hold each finished sentence until the model's next
streamed event: if it's a tool call, the held sentence was preamble → discard it (code already says
"Let me check."); otherwise speak it. Cost: tens of ms. Then cut `_META` down to a few patterns
anchored at the sentence start ("The listener…", "I should answer…"). Remove dropped text from
`round_text` so the history matches what was said. Use the audio retry below in `speak()`.

(Rejected alternative: a structured `{say, plan}` output; it complicates streaming for the same gain.)

### 3. Audio: the TTS chat model refuses a sentence

**Today.** TTS is OpenRouter `openai/gpt-audio-mini`, a chat model told to read verbatim
(`app/speech/openrouter_audio.py`), one sentence per call. On 2026-12-01 it answered "Newer reports
suggest she is an asset of China's Ministry of State Security." with "I'm here to help you with
reliable information…" every time. The transcript check catches it (wrong words are never played);
since f70f1fa, `render.py` leaves up to 2 such sentences out (`MAX_SKIPPED_SENTENCES`) with only a
log warning.

**Root cause.** A chat model used as TTS, fed an isolated sentence: out of context it reads like a
claim to respond to. (A dedicated TTS endpoint can't refuse, but Kate keeps OpenRouter only.)

**Fix: retry with context, never skip silently.** On `SpeechMismatch`, retry once with the previous
sentence in a `<context>` block marked "for understanding only, do not read" and the failing sentence
in `<script>`; the existing transcript check confirms only the script was read. If that fails, fold the
sentence into the previous sentence's audio segment (manifest change: one segment may cover two
sids) rather than dropping it. Keep `MAX_SKIPPED_SENTENCES` only as a last resort and report any skip
in the brief's status / live log, not just a log line. Change: `synthesize(text, context=None)` in
`openrouter_audio.py`; `render.py` passes the previous sentence; `session.py` passes the previously
spoken one. Also: make `tts_render` retries reuse already-stored segments (today a retry re-renders
every sentence).

## Visibility

Every remaining removal (a whole story swapped, a narration sentence discarded, an audio fallback) is
recorded in the brief trace and shown in the live log with the reason.

## Test plan

- Unit tests per piece (story-level check payload, repair loop, whole-story fallback; held-sentence
  logic with a fake stream; TTS retry with a fake provider that refuses once/always).
- Live run against the real backend (reuse `docs/smoke/2026-12-01/live/driver/live.mjs`), replaying:
  a story whose "she" sentence depends on an earlier one; the espionage sentence for TTS; an answer
  that searches (no "I'll search…" spoken, nothing cut). Spend ≤ ~$0.50.

## Noticed alongside (not part of this change)

- `docs/smoke/2026-11-28/brief_v4/cos_trace.json` records s013 as `partial` with no rewrite and
  `dropped: false`, which current code would drop: check trace recording before relying on traces.
- Deferred by Kate (2026-12-01): a code check that the agent never claims an action (saved, added,
  bookmarked) without the tool call; bookmarks stay automatic without asking (Kate: "it should just do
  it"), but the agent always says what it saved; background search mid-conversation; a live voice
  regression suite; a dedicated TTS fallback (declined: OpenRouter only).

## Built (2026-12-01)

**Brief (part 1).** `app/agents/cos/story_check.py`; prompts `cos.check_story` v1 (verdict and reason
per sentence, no rewrites) and `cos.write_story` v1 (repair one story, or write a reserve); model role
`cos.write_story` (same model as the writer). The whole-brief "too short" pass is gone from
`write_brief`: a story under 85 % of its word budget goes through the same repair call. A rewrite that
fails its re-check drops the story only if the original had unsupported claims; a story that was only
short keeps its checked original. Up to two reserves are tried per dropped story, under the same
per-company cap as C6. `spoken.py` keeps the rundown and outro; near-duplicates are reported in the trace
(`C8 spoken`), never removed. Trace: one `C8` code event with `stories` (status, flagged claims with
reasons, teaser verdict), `repaired`, `lengthened`, `dropped_stories`, `replaced`, `unchecked`, `notes`,
`dropped_text`. **Not changed:** follow-up research still uses the per-sentence `check_claims`
(`cos.claim_check` v3).

**Voice (part 2).** `app/agents/voice/session.py`: each finished sentence is held until the next
streamed event; it is dropped only when that event is a **lookup** call (`quick_search`, `get_story`).
A sentence before a record call (`update_interests`, `bookmark_question`, …) is said: it is usually the
acknowledgement. The model's history for the next round holds only what was said. `_META` keeps only
start-anchored patterns and two internal tokens.

**Audio (part 3).** `synthesize(text, voice=None, context=None)` on every provider. OpenRouter audio:
the first try reads the sentence alone, the retry adds the previous sentence as `<context>` ("never read
the context aloud"). `render.py`: a sentence refused even then is read together with the previous one
(next one if it is first) as one segment (`AudioSegment.covers`); only if that fails is it left out,
listed in `AudioManifest.skipped` and shown in the live log. A failed `tts_render` keeps its segments on
the brief (not served while `rendering`) and the retry reuses them. Voice answers pass the previous
spoken sentence as context.

**Live checks (2026-12-01).** TTS, `openai/gpt-audio-mini`: "Newer reports suggest she is an asset of
China's Ministry of State Security." refused 3 of 3 times read alone, read correctly 3 of 3 times with the
previous sentence as context ($0.008). Brief and voice runs: `docs/e2e/2026-12-01-arch1/` (ai beat only).

- **First run** (`run_log.md`, `brief_script.txt`): 3 of 6 stories. Three stories failed their re-check
  after one repair and were dropped whole; the one reserve tried failed too. Causes: the checker gave
  "partial" verdicts whose own reasons ended "marking as supported on reread" (verdict written before the
  reasoning), and a rewrite that fixed the flagged claims sometimes added a new loose one.
- **Fixes:** `cos.check_story` v2 writes `reason` before `verdict` and says faithful paraphrase and rounded
  figures are supported; up to two repairs per story (`MAX_REPAIRS`) before it is dropped.
- **Re-run** of the per-user brief on the same digest and notes (`rerun/`, $0.14): 6 of 6 stories, none
  dropped. One story repaired in two rounds: a real error (a quote attributed to the NCSC instead of the
  AI Security Institute) was fixed.
- **Voice** (`rerun/voice_check.txt`, $0.007): the plan before a search ("let me check what other outlets
  have reported…") was not said; the session's "Let me check." filler was. An answer ending with a
  question held the brief; "Okay, go on." resumed at the interrupted sentence with no model call. Found and
  fixed: a question followed by one more sentence ("Which one would you like? You offered both, and…")
  did not hold the brief; now a question in either of the last two sentences does.
- Total live spend for these checks: about $0.48.
