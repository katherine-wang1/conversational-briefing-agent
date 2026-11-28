# Brief v4: told as whole stories, length and story count held: 2026-11-28

Kate's feedback on v3 (2026-11-28): bridges felt forced and too close together; each line felt
generated on its own; background too basic ("what Nvidia does"); a "4 minute" brief came out at 2.5
minutes with 4 stories. Length and story count are requirements.

Same stored news as `docs/smoke/2026-11-27/podcast_brief/` (Nov 27 digests and notes), rebuilt on Nov 28
with `scripts/rebrief.py` for the test user (interests: AI agents and agent memory, open-weight models,
SMR licensing; ~4 min).

## Changes

- **Prompt v4** (`app/agents/prompts/cos.write_brief.md`): each story is one spoken paragraph
  (`stories[].text`) with `[p:ID]` markers after its sentences; code splits it into checked sentences.
  Plain handoffs ("Next, …", "Also today, …", "And finally, …"), no invented links. Background only for
  what an informed listener might not know. A word budget per story and for the brief.
- **Length:** if the stories come in under 85 % of their word budget, one rewrite at full length.
- **Story count:** two reserve stories get packs; a brief story with fewer than two usable passages is
  swapped for one. A story whose lead fails the claim check is kept when two checked sentences remain.
- **At most two stories per company or person** (`selection.max_per_entity`), also when swapping.
- **Claim check:** keeps a sentence whose "rewrite" is unchanged, and takes a light rewrite (same words,
  numbers in the cited passages) without the erratic second check.
- **Audio:** 0.7 s of silence before each new story.
- Outlet names for hosts ("finance.yahoo.com" → "Yahoo Finance").

## Runs (each a full per-user run, ~$0.10–0.15)

| Run | Stories | Speech | Notes |
|---|---|---|---|
| v4, before the cap | 6 | ~222 s | Four of six stories about Nvidia |
| + cap, claim-check fixes | 5 | ~186 s | A correct Jensen Huang story removed by the claim check |
| + rewrite rules, keep-without-lead | 6 | ~240 s | A reserve swap brought in a third Nvidia story |
| + cap on swaps (`brief_v4_sonnet.txt`) | 6 | ~240 s | On target; two Nvidia stories |

## Still wrong

- Some background is still basic ("Huawei makes telecommunications equipment, smartphones and chips").
- The Blackwell-in-Shanghai story heard on Nov 27 came back on Nov 28 through a different outlet: the
  pool's repeat check matches titles and URLs only (needs the conversation ledger, D19).
- A listener line says "If you follow Nvidia" when Nvidia isn't one of the listener's interests.
