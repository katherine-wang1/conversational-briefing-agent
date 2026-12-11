Voice architecture: single
Models: voice.turn = anthropic/claude-haiku-5.5

| id | behaviour | status | failed assertions |
|---|---|---|---|
| T4-01 | interrupt -> answer -> resume at the start of the interrupted sentence (story 3) | pass |  |
| T4-02 | interrupt -> answer -> resume at the start of the interrupted sentence (story 1) | pass |  |
| T4-03 | hold while the agent's question is open | pass |  |
| T4-04 | bare "sure" answers the open question (search), not an interruption | pass |  |
| T4-05 | bare "no thanks" declines the offer; brief resumes where it stopped | pass |  |
| T4-06 | "go on" resumes while a question is open (no model call) | pass |  |
| T4-07 | "back to the brief" resumes (no model call) | pass |  |
| T4-08 | a longer remark ending in 'continue with the brief' resumes, without retelling | pass |  |
| T4-09 | quiet after a closed answer resumes (story 2) | pass |  |
| T4-10 | "keep going" right after a closed answer resumes at once | pass |  |
| T4-11 | interest edit by voice: more of an existing interest | pass |  |
| T4-12 | interest edit by voice: drop an interest | pass |  |
| T4-13 | interest edit by voice: add a new interest | pass |  |
| T4-14 | stop, stay stopped, resume from the same sentence | pass |  |
| T4-15 | navigation by voice: "skip this one" | pass |  |
| T4-16 | navigation by control: skip | pass |  |
| T4-17 | navigation by voice: "start this story again" (repeat; there is no "previous story") | pass |  |
| T4-18 | an offer phrased as a statement holds the brief (state, not punctuation) | fail | an offer was opened as state (offer tool) (lion valuation, with Avenir, Founders Fund, General Catalyst, Khosla Ventures and Lightspeed leading it. I haven't pulled any reaction or commentary from elsewhere. I could look that up if you'd li |
| T4-19 | a question followed by more sentences holds the brief | pass |  |
| T4-20 | "yes" runs exactly the offered search, in code, before the model speaks | fail | the brief resumed afterwards at s023 ([]) |
| T4-21 | a closed answer with a rhetorical question inside resumes | pass |  |
| T4-22 | "stop" while THINKING: no tool side effects, nothing added to history | pass |  |
| T4-23 | "say that again" mid-story replays the interrupted sentence | pass |  |
| T4-24 | "from the top" restarts the story (repeat), no retelling | pass |  |
| T4-25 | interest edit, more of an existing interest (phrasing 1); one tool | pass |  |
| T4-26 | interest edit, more of an existing interest (phrasing 2); one tool | pass |  |
| T4-27 | interest edit, more of an existing interest (phrasing 3); one tool | pass |  |
| T4-28 | "yes" to an offered bookmark runs it in code and confirms from the result | pass |  |

| architecture | scenarios | pass | fail | precondition not met | error | pass rate (of pass+fail) | first sentence ms, median (p90; n turns) | first non-filler ms, median (p90; n turns) |
|---|---|---|---|---|---|---|---|---|
| single | 28 | 26 | 2 | 0 | 0 | 0.93 | 1478 (1954; 25) | 1478 (1954; 25) |
