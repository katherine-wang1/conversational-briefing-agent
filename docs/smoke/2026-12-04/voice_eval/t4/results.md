| id | behaviour | status | failed assertions |
|---|---|---|---|
| T4-01 | interrupt -> answer -> resume at the start of the interrupted sentence (story 3) | pass |  |
| T4-02 | interrupt -> answer -> resume at the start of the interrupted sentence (story 1) | pass |  |
| T4-03 | hold while the agent's question is open | pass |  |
| T4-04 | bare "sure" answers the open question (search), not an interruption | pass |  |
| T4-05 | bare "no thanks" declines the offer; brief resumes where it stopped | fail | the brief resumed after the no ([]); resumed at the interrupted sentence s023 ([]) |
| T4-06 | "go on" resumes while a question is open (no model call) | pass |  |
| T4-07 | "back to the brief" resumes (no model call) | pass |  |
| T4-08 | a longer remark ending in 'continue with the brief' resumes, without retelling | fail | said nothing before resuming (no retelling) (No problem. Picking up where we left off, the Cognition story is the one about the AI coding startup raising more than three billion dollars at a seventy-eight billion dollar valuation, according |
| T4-09 | quiet after a closed answer resumes (story 2) | pass |  |
| T4-10 | "keep going" right after a closed answer resumes at once | pass |  |
| T4-11 | interest edit by voice: more of an existing interest | fail | update_interests was called (['note_preference']); memory changed (more 'agent memory') (0.2904 -> 0.2904) |
| T4-12 | interest edit by voice: drop an interest | pass |  |
| T4-13 | interest edit by voice: add a new interest | pass |  |
| T4-14 | stop, stay stopped, resume from the same sentence | pass |  |
| T4-15 | navigation by voice: "skip this one" | pass |  |
| T4-16 | navigation by control: skip | pass |  |
| T4-17 | navigation by voice: "start this story again" (repeat; there is no "previous story") | fail | navigate(repeat) was called ([]); the story restarted at its first sentence (s017) ([]) |

| scenarios | pass | fail | precondition not met | error | pass rate (of pass+fail) |
|---|---|---|---|---|---|
| 17 | 13 | 4 | 0 | 0 | 0.76 |
