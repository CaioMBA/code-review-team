# Evals

    py evals/run.py <case>... [--all] [--isolated] [--extra-skill NAME] [--parallel N] [--out DIR] [--dry-run]

Each case is scaffolded into a new temp dir (kept, so it can be graded) and run with `claude -p` (40 min limit).
Output: `<out>/<case>/{transcript.jsonl,summary.json,stderr.log}` (default `evals/results/`) and one table row per case.
`--isolated` uses a temporary config with only this repo's skill, plus each `--extra-skill`, and a copy of your Claude credentials that is deleted afterwards (a refreshed login is copied back first; avoid `--parallel` here).
`--dry-run` scaffolds and prints the command without calling claude. Grade a result with the case's `graders/*.md`.
Reviewer tokens come from Claude Code's subagent transcripts (`null` if not found); per-model totals are in `model_usage`.
Self-check: `py -m unittest evals/test_run.py`
