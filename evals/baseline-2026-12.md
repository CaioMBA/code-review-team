# Baseline, 2026-12-22

The skill at 21f0607 (before the token diet), run with today's `evals/run.py` on Claude Code 2.1.354, `--isolated`. The lead runs on the session's default model, Opus.

| case | cost USD | seconds | turns | lead output tokens | reviewer runs | cost by model | graders |
|---|---|---|---|---|---|---|---|
| small-change-duplicates-helper | 0.75 | 84 | 10 | 6388 | 2 | opus $0.61, sonnet $0.13, haiku $0.01 | 9/9 |
| cart-branch-with-coupon | 1.51 | 161 | 15 | 16943 | 5 | opus $1.27, sonnet $0.22, haiku $0.02 | 11/11 |
| perf-orders-many-users | 1.67 | 175 | 16 | 23616 | 6 | opus $1.19, sonnet $0.46, haiku $0.01 | 8/8 |
| privacy-signup-branch | 1.98 | 240 | 20 | 25149 | 7 | opus $1.50, sonnet $0.46, haiku $0.01 | 8/8 |
| ai-orders-branch | 1.96 | 213 | 16 | 27936 | 7 | opus $1.48, sonnet $0.46, haiku $0.02 | 8/8 |
| fix-and-review-again | 2.68 | 254 | 26 | 31547 | 12 (6 + 6) | opus $2.04, sonnet $0.61, haiku $0.03 | 8/8 |
| **total** | **10.55** | | | | | | **52/52** |

## What the numbers say

- Opus is 75 to 85% of the cost in every case. Most of it is the lead (Step 0, tool pass, merging, writing the report) plus the hacker when it runs on the top tier. Haiku reviewers cost about a cent each.
- So the savings have to come from the lead's tokens: less for it to read (prep does Step 0 and the tool pass) and less for it to write. One-line findings only help if the lead's report doesn't grow to make up for them.
- Round 2 of the fix loop re-ran all 6 reviewers.

## Seen in the baseline

- In cart, small-change, privacy and ai-orders the tester left an untracked `test_panel_*.py` in the reviewed repo. The tester's rules allowed it then; since 1ebddfa the tester writes its tests only in a temp folder outside the repo.

## Task 6 (helper-summary cache)

Skipped. The rule was to build it only if helper reads are over 10% of reviewer input tokens. The runner doesn't split reviewer input by file, so that share wasn't measured. But all reviewers together are 15 to 25% of the cost, mostly cache reads, so even a perfect helper cache would save a few cents per review. Revisit if a later run shows reviewer cost growing.
