# Search benchmark data

Source: `bench/search_eval/` of avenoxbeyin, https://github.com/avenoxai/avenoxbeyin, copyright (c) 2026 Avenox, MIT licence (see `LICENSE` here). Everything in the notes and questions is invented. Shortened for lore: only the questions that need a note, and only the fields that `bench/search_eval.py` reads.

Run `python bench/search_eval.py reworded questions sealed`. Results on 30 December 2026, "old" being the word count that ranked notes before passages (commit 345b8a1):

| set | n | hit@1 old | hit@1 | hit@5 old | hit@5 | answer shown old | answer shown |
|---|---|---|---|---|---|---|---|
| reworded | 298 | 0.473 | 0.604 | 0.735 | 0.822 | 0.470 | 0.654 |
| questions | 238 | 0.185 | 0.441 | 0.324 | 0.597 | 0.139 | 0.454 |
| sealed | 160 | 0.237 | 0.544 | 0.456 | 0.762 | 0.237 | 0.588 |

The weights in `lorelib/search.py` were chosen on `reworded`; `sealed` was only looked at after that. Now that its numbers are known it is worth less as a final test, so do not tune on it.
