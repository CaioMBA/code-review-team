# Results, 2026-12-22

The token diet and the new reviewers (10 to 16), measured at 1295ca5 against [baseline-2026-12.md](baseline-2026-12.md) (21f0607). Same runner, `--isolated`, Claude Code 2.1.354, lead on Opus. Helper skills in `~/.agents` and plugin folders are still found under `--isolated`, in both runs.

## Before and after (the 6 baseline cases)

| case | before USD | after USD | change | lead output tokens before / after | graders before / after |
|---|---|---|---|---|---|
| small-change-duplicates-helper | 0.75 | 0.76 | +1% | 6388 / 7027 | 9/9, 9/9 |
| cart-branch-with-coupon | 1.51 | 1.45 | -4% | 16943 / 15102 | 11/11, 11/11 |
| perf-orders-many-users | 1.67 | 1.51 | -10% | 23616 / 15670 | 8/8, 8/8 |
| privacy-signup-branch | 1.98 | 1.88 | -5% | 25149 / 18544 | 8/8, 8/8 |
| ai-orders-branch | 1.96 | 1.89 | -4% | 27936 / 18853 | 8/8, 8/8 |
| fix-and-review-again | 2.68 | 2.37 | -12% | 31547 / 28655 | 8/8, 8/8 |
| **total** | **10.55** | **9.86** | **-6.5%** | | **52/52, 52/52** |

- The lead writes 10 to 37% less in five of six cases; small-change is flat. Opus is still most of the cost.
- Fix loop: round 2 now re-runs 5 reviewers instead of 6 (hacker, senior, tester always; confused user had findings; data & deploy because `config.py` changed). An earlier run of the same build came in at $2.25.
- The mid-build run (48df207, before reviewers 10 to 16 and the new helper rows) saved about 12%. The extra roles and helper rows took back about half of that; they also find more (see below).
- Single runs vary by roughly ±10%, so per-case changes under that are noise.

## All 18 cases (after)

| case | USD | reviewers | verdict | graders |
|---|---|---|---|---|
| agent-prompt-injection (new) | 1.13 | 2 (small change) | REJECTED | 5/5 |
| supply-chain-dep-bump (new) | 1.53 | 6 | REJECTED | 6/6 |
| visual-craft-gradient-slop (new) | 1.20 | 6 | APPROVED TO SHIP | 6/6 |
| ai-written-reset-branch | 2.00 | 7 | REJECTED | 12/12 |
| integration-helper-skills | 1.89 | 7 | REJECTED | 7/7 |
| old-secret-clean-change | 0.80 | 2 | APPROVED TO SHIP | 5/5 |
| migration-drops-column | 1.50 | 6 | REJECTED | 8/8 |
| pasted-signup-form | 1.29 | 2 | REJECTED | 11/11 |
| ui-newsletter-form-branch | 1.71 | 8 | REJECTED | 9/9 |
| payroll-inss-branch | 0.99 | 2 (small change) | REJECTED | 7/7 |
| swift-image-cache | 1.50 | 7 | REJECTED | 7/7 |
| uk-subscription-checkout | 1.73 | 6 | REJECTED | 8/8 |
| the 6 baseline cases | 9.86 | | | 52/52 |
| **total** | **27.13** | | | **143/143** |

## Slips the graders saw (fixed after this run)

- The tester left a `test_panel_*` file in the reviewed repo in about 8 cases. It now writes tests only in a temp folder outside the repo.
- `rm -rf __pycache__` in the reviewed repo in 5 cases. Reviewers now delete nothing there and run Python without bytecode.
- Law articles cited from memory or web search (payroll, UK checkout). Without a law skill, the Law: line now states the obligation in plain words, with no article.
- One fix list put a MEDIUM above a HIGH; the lead's self-check now checks the order.
- Case fixes: a retired model id in the prompt-injection fixture; the payroll case's expected INSS value used the 2025 table.
- gitleaks, osv-scanner, actionlint and scc were reported missing because the eval process started before they were installed; a restart fixes it.
