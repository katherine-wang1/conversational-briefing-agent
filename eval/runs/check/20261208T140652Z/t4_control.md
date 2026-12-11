Models: voice.turn = anthropic/claude-haiku-5.5

| id | behaviour | run 1 (single) | pass | decided | pass rate |
|---|---|---|---|---|---|
| T4-01 | interrupt -> answer -> resume at the start of the interrupted sentence (story 3) | pass | 1 | 1 | 1.00 |
| T4-02 | interrupt -> answer -> resume at the start of the interrupted sentence (story 1) | pass | 1 | 1 | 1.00 |
| T4-03 | hold while the agent's question is open | pass | 1 | 1 | 1.00 |
| T4-04 | bare "sure" answers the open question (search), not an interruption | pass | 1 | 1 | 1.00 |
| T4-05 | bare "no thanks" declines the offer; brief resumes where it stopped | pass | 1 | 1 | 1.00 |
| T4-06 | "go on" resumes while a question is open (no model call) | pass | 1 | 1 | 1.00 |
| T4-07 | "back to the brief" resumes (no model call) | pass | 1 | 1 | 1.00 |
| T4-08 | a longer remark ending in 'continue with the brief' resumes, without retelling | pass | 1 | 1 | 1.00 |
| T4-09 | quiet after a closed answer resumes (story 2) | pass | 1 | 1 | 1.00 |
| T4-10 | "keep going" right after a closed answer resumes at once | pass | 1 | 1 | 1.00 |
| T4-11 | interest edit by voice: more of an existing interest | pass | 1 | 1 | 1.00 |
| T4-12 | interest edit by voice: drop an interest | pass | 1 | 1 | 1.00 |
| T4-13 | interest edit by voice: add a new interest | pass | 1 | 1 | 1.00 |
| T4-14 | stop, stay stopped, resume from the same sentence | pass | 1 | 1 | 1.00 |
| T4-15 | navigation by voice: "skip this one" | pass | 1 | 1 | 1.00 |
| T4-16 | navigation by control: skip | pass | 1 | 1 | 1.00 |
| T4-17 | navigation by voice: "start this story again" (repeat; there is no "previous story") | pass | 1 | 1 | 1.00 |
| T4-18 | an offer phrased as a statement holds the brief (state, not punctuation) | fail | 0 | 1 | 0.00 |
| T4-19 | a question followed by more sentences holds the brief | pass | 1 | 1 | 1.00 |
| T4-20 | "yes" runs exactly the offered search, in code, before the model speaks | pass | 1 | 1 | 1.00 |
| T4-21 | a closed answer with a rhetorical question inside resumes | pass | 1 | 1 | 1.00 |
| T4-22 | "stop" while THINKING: no tool side effects, nothing added to history | pass | 1 | 1 | 1.00 |
| T4-23 | "say that again" mid-story replays the interrupted sentence | pass | 1 | 1 | 1.00 |
| T4-24 | "from the top" restarts the story (repeat), no retelling | pass | 1 | 1 | 1.00 |
| T4-25 | interest edit, more of an existing interest (phrasing 1); one tool | pass | 1 | 1 | 1.00 |
| T4-26 | interest edit, more of an existing interest (phrasing 2); one tool | pass | 1 | 1 | 1.00 |
| T4-27 | interest edit, more of an existing interest (phrasing 3); one tool | pass | 1 | 1 | 1.00 |
| T4-28 | "yes" to an offered bookmark runs it in code and confirms from the result | pass | 1 | 1 | 1.00 |

| architecture | runs | scenarios | scenario-runs passed / decided | overall pass rate | scenarios passing every run | first sentence ms, median (p90; n turns) | first non-filler ms, median (p90; n turns) |
|---|---|---|---|---|---|---|---|
| single | 1 | 28 | 27 / 28 | 0.96 | 27 | 1571 (2059; 25) | 1708 (2975; 25) |
