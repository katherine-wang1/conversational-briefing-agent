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

## If Kate picks B

Switch the default to `narrative`; render brief audio per story in `tts_render` (segment = story,
`covers` = its sentences; interrupts resume at the start of the story's paragraph, or map the offset to
a sentence); keep the pause and signpost; remove the `facts` prompts once settled.
