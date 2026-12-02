# Narrative brief (A/B, 2026-12-02)

Kate, 2026-12-01 (test run): the brief "doesn't feel like I'm being read a story… a string of sentences
and facts all back to back… sentences written in isolation" (the protagonist named again and again).
Wanted: narrated-journalism feel, still six stories (breadth), 4 to 5 minutes, a short break and a
signpost between stories.

## Causes found

1. `cos.write_brief` v4 requires a `[p:ID]` marker after every fact sentence: one citable fact per
   sentence, a new outlet named almost every sentence, the same subject restated.
2. A fixed five-step story formula ending in "why it matters to you": stock closers ("If you're following
   physical AI, that cost gap is the number to watch").
3. Audio rendered one sentence per TTS call: intonation resets every sentence.
4. ~100 words per story at six stories in four minutes (unchanged: Kate keeps six).

## What B changes

- `writer.style: narrative` (`config/agent.yaml`, default still `facts`): prompts
  `cos.write_brief_narrative` and `cos.write_story_narrative`. Read everything, then tell the story as
  one connected paragraph; refer to people and companies naturally after the first mention; one outlet
  named at most; one or two numbers; no stock closers; short signposts after a pause. No citation markers:
  every sentence is cited to its story's passages, and C8 checks the paragraph whole (as in ARCH-1).
  Repairs edit only the flagged phrases.
- Audio (A/B only so far): one TTS call per story paragraph, 1.2 s pause, then the signpost, 0.4 s, then
  the story.

## The comparison

`docs/feedback/2026-12-02-ab/`: the same six stories and source packs (Dec 1, ai beat, from
`docs/e2e/2026-12-01-arch1/rerun`), A = the brief the current pipeline wrote with per-sentence audio,
B = narrative writer with per-story audio. Both at 1.2x (the app default). Scripts side by side in
`A_current_script.txt` and `B_narrative_script.txt`. B passed the story check with no repairs; its
NCSC quote is right (the Guardian passage says "It said…" after naming the NCSC); A's repair had moved
it to "the institute" because the per-sentence-era check missed that context. Cost $0.11.

## Kate picked B (2026-12-02): what was built

- **Default writer** `writer.style: narrative` (`config/agent.yaml`); prompt `cos.write_brief_narrative`
  v2 also writes `rundown_line`, the writer's own opening sentence, used only when all stories survive C8
  in place and it passes the claim check (`pipeline.writer_rundown`); otherwise code builds "Six stories
  this morning, starting with X, then Y and Z."
- **Brief audio per story** (`writer.audio: story`, `render.story_blocks`): intro + rundown in one
  recording; per story a 1.2 s pause, the signpost, 0.4 s, then the paragraph in one TTS call; the outro.
  Segments carry `covers` and `starts_ms` (estimated by word count). A paragraph the TTS refuses whole is
  read sentence by sentence. The web player maps a position inside a recording to the sentence playing
  (`BriefPlayer.sentenceAt`), so interrupts, "go on" and the voice agent's position stay per sentence, and
  resume starts at that sentence's offset inside the recording (`locate`).
- **Voice answers** (`voice.turn` v11): the same writing rules ("tell it, don't list it"; attribute
  sparingly). Audio: the first sentence of a turn (and the first after a tool call) alone for latency,
  then groups of up to 3 sentences or 45 words per TTS call (`VoiceConfig.tts_group_*`); a refused group
  falls back to one sentence at a time. To check live: a gap after the first sentence if the model is slow.
- **Evaluation**: a story-level faithfulness judge (`faithfulness_story`, role `judge.faithfulness_story`)
  reads each story's paragraph whole against all of its passages, reason before label;
  `grade_faithfulness(..., level="story")`. The sentence-level judge stays the default. Open: a labelling
  adapter for story-level claim rows (`eval/labeling/store.py`).
- **Robustness**: `scripts/rewrite_saved.py` re-writes saved runs with the current writer on identical
  stories and packs; results in `docs/feedback/2026-12-02-narrative-days/summary.md`.
- Still to do: remove the `facts` prompts after a few days of real narrative briefs.
