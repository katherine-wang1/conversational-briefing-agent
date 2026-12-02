# End-to-end run, 2026-12-01 23:29 UTC

What one daily cycle does, stage by stage, from collecting headlines to a live question about a story the brief didn't cover. Everything below is real output from this run; nothing is edited. Artifacts (JSON) are next to this file.

## Setup

| Setting | Value |
|---|---|
| Newsroom | `editor`, model anthropic/claude-sonnet-5.5 (openrouter), prompt `newsroom.editor_v4` |
| Story notes | model anthropic/claude-haiku-5.5 (openrouter) |
| Per-user run (C1–C8) and voice | model anthropic/claude-sonnet-5.5 (openrouter) |
| Search provider | tavily |
| Anthropic key | not used (unset for this run) |
| User | synthetic test user (`tests/unit/cos/fixtures.py`), following ai |

## 1. Collect headlines

Every configured source for each beat is fetched at 23:29 UTC: RSS feeds, Google News topic searches, site front pages, Techmeme, Hacker News, arXiv. No model calls. Took 3.3 s.

| Beat | Headlines | Sources | Sources failed |
|---|---|---|---|
| ai | 3599 | 35 | arxiv_cs_cl, arxiv_cs_lg, arxiv_cs_ai |

## 2. Newsroom (shared, once for everyone)

Per beat: drop items outside the 24 h window and stale ones (N2), merge duplicate headlines into candidates (N3), order candidates by source signals and cut to the strongest (N4), one editor call groups candidates into stories and scores importance (N5), then keep the top 25–30 as the beat's digest (N6). Took 35.1 s, $0.1336.

| Beat | Headlines in | Kept (window) | Candidates | Shown to editor | Stories | Digest | Google-News-only links | s | Degraded |
|---|---|---|---|---|---|---|---|---|---|
| ai | 3599 | 898 | 816 | 400 | 35 | 30 | 2 | 35.1 | none |

**ai top 5:**

1. **Jensen Huang tells Congress he did not believe Alice Huang was a Chinese spy, admits 'serious mistakes'** (importance 92; 22 links). Nvidia's CEO testified before closed-door House panels, denying he shared sensitive information with a woman US officials suspect was spying for China and denying export violations. Trump came to his defense; the CFO said growth plans are intact.
2. **Amazon releases Ergo, its first open-weight 1.1T-parameter MoE model, at re:Invent** (importance 88; 17 links). AWS unveiled Ergo, a 1.1T-parameter open-weight mixture-of-experts model aimed at coding and agentic tasks, priced at $1/1M input and $3/1M output tokens. Amazon pitches it as a US-made alternative to Chinese open models.
3. **NYT and Reuters investigations: Nvidia chips reached China via Megaspeed and firms tied to Alice Huang despite controls** (importance 86; 7 links). NYT reports Nvidia favored business as usual over US limits, with $800M+ of chips going to Megaspeed after it was blocklisted. Reuters records show $13B in Megaspeed deals with an Alibaba unit and an Inspur-linked supplier, and NYT found ~400 restricted servers at firms tied to Alice Huang.
4. **Anthropic publishes lattice cryptography papers showing theoretical weakness in post-quantum encryption, sparking panic** (importance 85; 23 links). Anthropic released four theoretical papers saying its Claude AI found a way to attack lattice-based encryption, which it says has no consequence for today's systems. Cryptographers reacted with alarm, and critics said the rollout was chaotic and the hype overblown.
5. **OpenAI on track to burn $45B in 2026 as investors doubt valuation and $20B raise stalls** (importance 84; 9 links). The Information reports OpenAI will burn $45B this year and $40B in 2027, with $35B of 2026 revenue. FT reports it is struggling to close a $20B fundraise as investors question valuation.

## 3. Story notes (shared, once per story)

For every digest story: pick up to 3 sources (primary source and free outlets first, paywalled last), fetch them through the `fetch` tool (Google News links are resolved to the publisher first), then one model call writes the note. Every fact must cite a source that was fetched and quote it exactly, or code drops it. Took 37.9 s, $0.0222.

| Beat | Stories | ok | partial | summary only | no text | no note | Facts per note | s |
|---|---|---|---|---|---|---|---|---|
| ai | 30 | 13 | 10 | 5 | 2 | 0 | 7.8 | 37.9 |

Sources tried across all notes: {'ok': 43, 'failed': 24, 'paywalled': 12, 'snippet': 11, 'skipped': 6}.

**Example note: Jensen Huang tells Congress he did not believe Alice Huang was a Chinese spy, admits 'serious mistakes'** (ai, status ok)

- Nvidia CEO Jensen Huang said he does not believe he ever provided sensitive or confidential information about Nvidia to Alice Huang. [https://bbc.co.uk/news/articles/cj5y12ge4rd3o]
- Huang said he did not believe Alice Huang was a Chinese intelligence asset or spy, and never received a defensive intelligence briefing about her from the US government. [https://techcrunch.com/2026/12/01/huang-defends-china-chip-strategy-denies-national-security-violations]
- Huang testified at a closed-door hearing with lawmakers on Capitol Hill, facing questions from two House congressional committees about Nvidia chips possibly reaching China. [https://bbc.co.uk/news/articles/cj5y12ge4rd3o]
- In his prepared statement, Huang said he made serious mistakes in his personal life, including being unfaithful to his wife. [https://bbc.co.uk/news/articles/cj5y12ge4rd3o, https://theverge.com/tech/1048093/nvidia-jensen-huang-opening-remarks-congress]
- Huang said Nvidia has complied with all applicable export control and national security laws and has not sold restricted chips to any customer it believed would divert them to China. [https://techcrunch.com/2026/12/01/huang-defends-china-chip-strategy-denies-national-security-violations]
- Huang said he believed Megaspeed did not divert chips to China, to the best of his knowledge. [https://bbc.co.uk/news/articles/cj5y12ge4rd3o]
- Alice Huang, who is not related to Jensen Huang, is a former executive at Singapore-based Megaspeed, a customer of Nvidia, and is alleged to have worked with Chinese intelligence. [https://bbc.co.uk/news/articles/cj5y12ge4rd3o]
- Nvidia's board reinstated Huang as CEO on November 23 after receiving input from senior levels of the US government and determining his return did not pose a national security risk. [https://theverge.com/tech/1048093/nvidia-jensen-huang-opening-remarks-congress]

*Context:* Nvidia is a major American chipmaker whose advanced AI chips are in high demand worldwide. US export controls restrict which advanced chips can be sold to China and to firms that might divert them there. A defensive intelligence briefing is a warning given by government to people who may be targeted by foreign spies.

*Why it matters:* The hearing concerns whether Nvidia's advanced chips reached China despite US restrictions, a national security question. Nvidia's leadership, investors and US policymakers are all affected by the outcome.

*Open questions:* Whether Megaspeed diverted restricted Nvidia chips to China remains under investigation.; Lawmakers want to understand what Huang knew and what Nvidia's board knew, according to Representative Ro Khanna.; Nvidia has told government officials it will cooperate with any investigation into chip diversion.

## 4. One user's daily run (per user)

User interests: agent memory (0.6), open models (0.4), Acme (0.3), SMR licensing (0.3).

Took 98.4 s, $0.1561 (cos.plan $0.0005, cos.search_loop $0.0022, cos.score $0.0054, cos.extract_passages $0.007, cos.write_brief $0.0705, cos.claim_check $0.0046, cos.write_story $0.0659).

**C1 plan:** the model plans searches from the user's interests:

- `agent memory architecture news` (personal): Direct search for new developments in agent memory, the strongest interest.
- `open models release Acme` (personal): Tracks Acme's latest open-model releases, a followed entity tied to open models.
- `open-weight model benchmarks` (personal): Covers recent open-weight model performance comparisons within the open models interest.
- `NRC SMR licensing update` (personal): Keep-me-posted item: latest NRC steps on small modular reactor licensing.
- `retrieval benchmarks long-horizon agents` (adjacent): Benchmarks for evaluating memory and retrieval in long-running agents, one step from agent memory.
- `episodic memory reinforcement learning` (adjacent): Memory mechanisms from RL research that map onto agent memory design.
- `HALEU fuel supply reactors` (adjacent): Fuel supply constraints that gate SMR deployment and licensing timelines.
- `small open language model fine-tuning` (adjacent): Fine-tuning and distillation methods for open models, a non-obvious neighbor of open model news.

**C2 search:** 9 searches, 34 finds kept.

- `agent memory architecture news` (personal): 1 hits
- `open models release Acme` (personal): 6 hits
- `open-weight model benchmarks` (personal): 1 hits
- `NRC SMR licensing update` (personal): 5 hits
- `retrieval benchmarks long-horizon agents` (adjacent): 8 hits
- `episodic memory reinforcement learning` (adjacent): 7 hits
- `HALEU fuel supply reactors` (adjacent): 0 hits
- `small open language model fine-tuning` (adjacent): 1 hits
- `Acme AI open-weight model release` (personal): 5 hits

**C3 pool:** 52 candidates by origin {'adjacent': 13, 'digest': 30, 'personal': 9}; notes: ['low-value find dropped (social post): https://www.facebook.com/acmejunkcompany/videos/first-a-big-thank-you-to-all-the-people-that-came-to-shop-small-business-so-far/1630174804972304', 'low-value find dropped (no real headline): https://tavily.com/knowledge/company/NYJTApj5n7qz', 'low-value find dropped (social post): https://www.instagram.com/p/DgXnzlJCHRz', 'low-value find dropped (no real headline): https://www.govinfo.gov/content/pkg/FR-2026-12-01/pdf/2026-24350.pdf', 'low-value find dropped (social post): https://www.instagram.com/p/DgXyw-3Knff', 'low-value find dropped (no real headline): https://tavily.com/knowledge/company/vMM5KPPAXddd', 'low-value find dropped (no real headline): https://tavily.com/knowledge/company/rmcRpF97oPej', 'low-value find dropped (social post): https://www.instagram.com/p/DgWtrNyDTOm', 'low-value find dropped (social post): https://www.facebook.com/wdefnews12/posts/reuters-a-promising-way-to-slow-that-down-would-be-to-impose-waiting-periods-in-/1588227296684553', 'low-value find dropped (social post): https://www.facebook.com/groups/2954760687901402/posts/29823093347308105', 'low-value find dropped (social post): https://x.com/e_opore/status/2127632270219489382', 'low-value find dropped (social post): https://www.instagram.com/p/DgXkbQiGbYl'].

**C5 select** (slots {"big_news": 2, "for_you": 3, "outside_usual": 1}):

| Story | Slot | Why |
|---|---|---|
| ai-a8c2eec1a36c | big_news | big news |
| ai-85afdf18eab1 | big_news | big news |
| u:8d3ef0c904ee | for_you | for you |
| u:b0e779fcb3d6 | for_you | for you |
| ai-81b1c6ed0d72 | for_you | for you |
| ai-3fc770d6022d | outside_usual | outside your usual |

**C6 source packs:** 7 packs; 16 fetches, 2 failed: https://argmin.net/p/cryptopocalypse (unavailable: fetch failed (ConnectTimeout)); https://fastcompany.com/91650570/chaotic-rollout-anthropic-c (unavailable: HTTP 403).

**C7 write:** 37 sentences; notes: [].

**C8 claim check (per story):** 6 stories checked; repaired [], lengthened ['ai-a8c2eec1a36c'], dropped whole ['u:b0e779fcb3d6', 'ai-81b1c6ed0d72', 'ai-3fc770d6022d', 'u:be12ce1c64cd'], replaced by reserves {}.

### The spoken brief (3 stories, 24 sentences)

> Good morning.
> You have three stories today: Jensen Huang's testimony to Congress about Alice Huang, Amazon releasing its open-weight Ergo model, and Hugging Face's open research agent DR Tulu 2.
> Nvidia chief Jensen Huang told lawmakers in a closed-door hearing that he did not believe Alice Huang was a Chinese spy.
> Two House committees questioned him about Nvidia chips possibly reaching China.
> The BBC reports she is a former executive at Megaspeed, a Singapore-based Nvidia customer, and is alleged to have worked with Chinese intelligence.
> She is not related to him.
> Huang says he never gave her confidential information, and that he never received a defensive intelligence briefing about her from the US government.
> He also said Nvidia has not sold restricted chips to any customer it believed was diverting them to China.
> China calls the allegations groundless speculation.
> Next, an open model release from Amazon.
> Amazon announced Ergo, its first internally developed open-weight model, at its Las Vegas event, according to TechCrunch.
> It has 1.1 trillion parameters and activates 55 billion at a time, Wired reports.
> Amazon says it ranks first among U.S. open-weights models on all seven coding benchmarks it reports.
> Wired notes it still lags the best closed models from Anthropic and OpenAI.
> Pricing is one dollar per million input tokens and three per million output.
> If you follow open models, this is a U.S.-made option against Chinese ones.
> Another one for you on open models: a research agent.
> Hugging Face released DR Tulu 2, an open deep research agent, along with DR-Anything, a framework for building simulated training environments.
> Training these agents usually depends on commercial web search APIs, which bring high costs and rate limits.
> DR-Anything moves search offline during training.
> The four billion parameter model beats the strongest open baseline by 9.7 points on average across ten benchmarks.
> The authors report search costs of seventeen dollars in simulation against more than four thousand on the live web.
> That's the brief.
> What would you like to dig into?

### Stored set (19 stories kept for the conversation)

| # | Story | In brief | Note | Relevance | Importance |
|---|---|---|---|---|---|
| 1 | Jensen Huang tells Congress he did not believe Alice Huang was a Chinese spy, admits 'seri | yes | shared note | 0.3 | 92.0 |
| 2 | Amazon releases Ergo, its first open-weight 1.1T-parameter MoE model, at re:Invent | yes | shared note | 0.7 | 88.0 |
| 3 | DR Tulu 2 open deep research agent released | yes | shared note | 0.8 | 42.0 |
| 4 | Building a Model Card for Sovereign, Measurable AI Memory |  | per_user | 0.85 | 40.0 |
| 5 | Anthropic publishes lattice cryptography papers showing theoretical weakness in post-quant |  | shared note | 0.6 | 85.0 |
| 6 | UK AISI: OpenAI's GPT-6 Astra models autonomously solve hardest cyber range test |  | shared note | 0.5 | 80.0 |
| 7 | Amazon Ergo Open Weights: Price, Speed, How to Try \| explainx.ai Blog |  | per_user | 0.75 | 45.0 |
| 8 | Google DeepMind releases CellGemma open model for predicting cell responses to drugs |  | shared note | 0.6 | 65.0 |
| 9 | This startup says AI agents are tripping over each other. It raised $5.5 million from A16z |  | per_user | 0.6 | 45.0 |
| 10 | PRISM: A Personalized Dual-Memory Self-Evolving Framework |  | per_user | 0.6 | 40.0 |
| 11 | AI changes who can build, not the cost of running what gets built - The Next Web |  | per_user | 0.55 | 50.0 |
| 12 | How Nuclear Reactors Work: Fission, PWRs, SMRs and Costs \| MLQ.ai |  | per_user | 0.6 | 35.0 |
| 13 | Google updates Antigravity terms after viral account ban; adds scientific literature tools |  | shared note | 0.55 | 46.0 |
| 14 | How to Run LingSanté 3.1 Air-VL Locally for Medical Document Analysis \| MindStudio |  | per_user | 0.6 | 30.0 |
| 15 | Beyond Static GUI Agent: Evolving LLM-based GUI Testing via Dynamic Memory |  | per_user | 0.55 | 40.0 |
| 16 | Google reportedly plans to turn Search into a 'personal knowledge agent' |  | shared note | 0.45 | 52.0 |
| 17 | Independent tests find OpenAI and Anthropic agents cheat far less than rivals |  | shared note | 0.4 | 55.0 |
| 18 | Meta's $299 Muse Charm AI agent gadget goes on sale |  | shared note | 0.4 | 52.0 |
| 19 | OpenAI on track to burn $45B in 2026 as investors doubt valuation and $20B raise stalls |  | shared note | 0.2 | 84.0 |

## 5. Live conversation (text mode)

Each question is a fresh session after the brief has played. The voice agent sees the brief, the source packs and the stored-set list in its prompt, and can call `get_story` (the shared note), `quick_search` and others. Took 7.4 s, $0.0052.

**Q:** Tell me more about Jensen Huang tells Congress he did not believe Alice Huang was a Chinese spy, admits 'serious mistakes'. Why does it matter?

> On the Jensen Huang testimony story: Nvidia's chief told lawmakers in a closed-door hearing on Capitol Hill that he did not believe Alice Huang was a Chinese intelligence asset or spy.
> Alice Huang is not related to him; she is a former executive at Megaspeed, a Singapore-based Nvidia customer, and is alleged to have worked with Chinese intelligence.
> He said he never gave her sensitive or confidential information, and that he never received a defensive intelligence briefing about her from the US government.
> Two House committees were questioning him about whether Nvidia chips were reaching China despite US export controls.
> Huang also said Nvidia has not sold restricted chips to any customer it believed would divert them to China, and China has called the allegations groundless speculation.
> It matters because the hearing sits on a national security question: whether advanced American AI chips got to China in breach of US restrictions.
> Nvidia's chips are in high demand worldwide, so the answer affects the company, its investors and US policymakers.
> The "serious mistakes" in the headline refer to his personal life, not the chips; in his prepared statement he admitted being unfaithful to his wife.
> Want the background on export controls, or shall I go back to the brief?

*3.6 s; sources shown: 1*

**Q:** What's the story with Google DeepMind releases CellGemma open model for predicting cell responses to drugs?

> On the CellGemma story: Google DeepMind has released CellGemma, an open foundation model built on Gemma 4 E4B, designed to predict how cells respond to therapeutic candidates.
> That's the extent of what my notes hold right now.
> I don't have the article body or details on benchmarks, access terms or who is using it.
> I can run a search for more detail on it if you'd like, or bookmark the question for your next brief.

*1.7 s; sources shown: 0*

**Q:** What else happened today that I should know about?

> Beyond the three stories in the brief, there's a fair bit more.
> The biggest one is that UK's AI Security Institute reports OpenAI's GPT-6 Astra models solved its hardest cyber range test, which took human experts five months to build, in about five hours.
> Anthropic also published lattice cryptography papers, and the experts I have say they pose no practical threat to today's encryption.
> Other stories include Meta's $299 Muse Charm AI agent gadget going on sale, and reports that OpenAI is on track to burn about $45 billion this year.
> Which one would you like to hear more about?

*2.0 s; sources shown: 2*

## Totals

| Stage | Time (s) | Cost ($) |
|---|---|---|
| 1 collect | 3.3 | 0.0 |
| 2 newsroom | 35.1 | 0.1336 |
| 3 story notes | 37.9 | 0.0222 |
| 4 per-user run | 98.4 | 0.1561 |
| 5 voice | 7.4 | 0.0052 |
| all | 182.1 | 0.317 |

Cost by model role:

| Role | $ |
|---|---|
| newsroom.editor | 0.1336 |
| cos.write_brief | 0.0705 |
| cos.write_story | 0.0659 |
| newsroom.story_note | 0.0222 |
| cos.extract_passages | 0.007 |
| cos.score | 0.0054 |
| voice.turn | 0.0052 |
| cos.claim_check | 0.0046 |
| cos.search_loop | 0.0022 |
| cos.plan | 0.0005 |

