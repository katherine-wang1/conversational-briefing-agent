Models: voice.turn = anthropic/claude-haiku-5.5

| id | behaviour | run 1 (single) | run 2 (single) | run 3 (single) | pass | decided | pass rate |
|---|---|---|---|---|---|---|---|
| T4-01 | interrupt -> answer -> resume at the start of the interrupted sentence (story 3) | pass | pass | pass | 3 | 3 | 1.00 |
| T4-02 | interrupt -> answer -> resume at the start of the interrupted sentence (story 1) | pass | pass | pass | 3 | 3 | 1.00 |
| T4-03 | hold while the agent's question is open | pass | pass | pass | 3 | 3 | 1.00 |
| T4-04 | bare "sure" answers the open question (search), not an interruption | pass | pass | pass | 3 | 3 | 1.00 |
| T4-05 | bare "no thanks" declines the offer; brief resumes where it stopped | pass | pass | pass | 3 | 3 | 1.00 |
| T4-06 | "go on" resumes while a question is open (no model call) | pass | pass | pass | 3 | 3 | 1.00 |
| T4-07 | "back to the brief" resumes (no model call) | pass | pass | pass | 3 | 3 | 1.00 |
| T4-08 | a longer remark ending in 'continue with the brief' resumes, without retelling | pass | pass | pass | 3 | 3 | 1.00 |
| T4-09 | quiet after a closed answer resumes (story 2) | pass | pass | pass | 3 | 3 | 1.00 |
| T4-10 | "keep going" right after a closed answer resumes at once | pass | pass | pass | 3 | 3 | 1.00 |
| T4-11 | interest edit by voice: more of an existing interest | pass | pass | pass | 3 | 3 | 1.00 |
| T4-12 | interest edit by voice: drop an interest | pass | pass | pass | 3 | 3 | 1.00 |
| T4-13 | interest edit by voice: add a new interest | pass | pass | pass | 3 | 3 | 1.00 |
| T4-14 | stop, stay stopped, resume from the same sentence | pass | pass | pass | 3 | 3 | 1.00 |
| T4-15 | navigation by voice: "skip this one" | pass | pass | pass | 3 | 3 | 1.00 |
| T4-16 | navigation by control: skip | pass | pass | pass | 3 | 3 | 1.00 |
| T4-17 | navigation by voice: "start this story again" (repeat; there is no "previous story") | pass | pass | pass | 3 | 3 | 1.00 |
| T4-18 | an offer phrased as a statement holds the brief (state, not punctuation) | fail | fail | fail | 0 | 3 | 0.00 |
| T4-19 | a question followed by more sentences holds the brief | pass | pass | pass | 3 | 3 | 1.00 |
| T4-20 | "yes" runs exactly the offered search, in code, before the model speaks | pass | pass | pass | 3 | 3 | 1.00 |
| T4-21 | a closed answer with a rhetorical question inside resumes | pass | pass | pass | 3 | 3 | 1.00 |
| T4-22 | "stop" while THINKING: no tool side effects, nothing added to history | pass | pass | pass | 3 | 3 | 1.00 |
| T4-23 | "say that again" mid-story replays the interrupted sentence | pass | pass | pass | 3 | 3 | 1.00 |
| T4-24 | "from the top" restarts the story (repeat), no retelling | pass | pass | pass | 3 | 3 | 1.00 |
| T4-25 | interest edit, more of an existing interest (phrasing 1); one tool | pass | pass | pass | 3 | 3 | 1.00 |
| T4-26 | interest edit, more of an existing interest (phrasing 2); one tool | pass | pass | pass | 3 | 3 | 1.00 |
| T4-27 | interest edit, more of an existing interest (phrasing 3); one tool | pass | pass | pass | 3 | 3 | 1.00 |
| T4-28 | "yes" to an offered bookmark runs it in code and confirms from the result | pass | pass | pass | 3 | 3 | 1.00 |

| architecture | runs | scenarios | scenario-runs passed / decided | overall pass rate | scenarios passing every run | first sentence ms, median (p90; n turns) | first non-filler ms, median (p90; n turns) |
|---|---|---|---|---|---|---|---|
| single | 3 | 28 | 81 / 84 | 0.96 | 27 | 1500 (1904; 75) | 1551 (2042; 75) |
