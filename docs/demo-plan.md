# Demo plan, Wed Dec 9, 3:30–6:30 pm (DL-2)

Draft by Claude, 2026-12-01; Kate to edit after the voice-forward UI (APP-1) lands. Tracked in
`docs/eval-plan.md` (DL-2, DL-K1).

## The story to tell (about 3 minutes, then questions)

What a visitor should leave with: *it briefs you by voice on what matters, you can cut in and talk
to it, it remembers what you care about, and we measured whether it does those things.*

| Time | Show | Say (short) | Feature behind it |
|---|---|---|---|
| 0:00 | Phone or laptop, today's brief ready | "Each morning it reads the news across a few beats and builds a 4-minute brief just for me." | Newsroom + per-user run (C1–C8) |
| 0:20 | Press play; let one story run | "Every sentence is tied to a source passage; anything it can't support gets cut before it speaks." | Citations + claim check |
| 0:50 | Interrupt by voice: "wait, who's behind that?" | "I can cut in anywhere." | Interrupt, voice turn, pre-fetched packs |
| 1:10 | Answer comes back in ~2–3 s, then the brief resumes | "It answered from what it had already gathered, then picked up where it left off." | Pre-fetch (RQ4) |
| 1:30 | "What else happened today?" → a story outside the brief | "It keeps about 20 stories ready, not just the six it read." | Stored set + `get_story` |
| 1:50 | "Less about chip stocks, more about agent research" → "what are my interests?" | "It updates what it knows about me from conversation." | Interest edits by voice, memory |
| 2:20 | Live log (Settings → Show what's happening) | "Here's what happened underneath: what it heard, each model call, time and cost." | Debug stream |
| 2:40 | One slide or printed sheet: the evaluation table | "We replayed real news days with simulated users and compared it with importance-only and single-call baselines." | Results (RQ1–RQ3) |

## Setup

- **Device:** the deployed app on Kate's phone (DEMO-1), headphones in, plus the laptop as a mirror or
  backup. Charge both; bring a charger.
- **Account:** Kate's own account with a week of history (memory has something to show), or a demo
  account seeded the day before. Build the day's brief before 3 pm; don't wait on it live (first brief
  takes ~4 minutes).
- **Network:** the venue wifi may be poor. Have a phone hotspot ready. Speech-to-text runs in the
  browser and needs the network.
- **Noise:** a demo room is loud. Headphones with a mic, or switch to **Type instead** for questions.

## Fallbacks, in order

1. Network flaky → hotspot.
2. Voice misheard → type the question (the answer path is the same).
3. Backend down → local laptop (`./scripts/dev.sh`, brief built that morning).
4. Everything down → the recorded backup video (record it at the Dec 8 dry run), plus the evaluation
   sheet.

## Before Dec 9

- [ ] DEMO-1 deploy works on the phone (Safari / home-screen app checklist, `docs/iphone-checklist.md`)
- [ ] APP-1 voice-forward UI merged; script above updated to match the screens
- [ ] Dec 8: full dry run with a timer; record the backup video from it
- [ ] Print or prepare one sheet: architecture figure + the main results table
- [ ] Decide which three questions to ask live (pick stories from that day's brief)
- [ ] Spend cap on the deployed app checked (the demo day's spend is small, ~$1)
