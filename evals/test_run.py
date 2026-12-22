import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import run  # noqa: E402


class ParseStreamTest(unittest.TestCase):
    def test_parse_stream(self):
        lines = (HERE / "fixtures" / "stream-sample.jsonl").read_text(encoding="utf-8").splitlines()
        s = run.parse_stream(lines + ["", "not json"])
        self.assertEqual(s["cost_usd"], 0.42)
        self.assertEqual(s["verdict"], "REJECTED")
        self.assertEqual((s["turns"], s["duration_s"]), (3, 12.5))
        self.assertEqual(len(s["subagents"]), 1)
        self.assertEqual(s["subagents"][0], {
            "description": "Hacker review", "model": "claude-sonnet-4", "input_tokens": 250,
            "output_tokens": 50, "cache_read_tokens": 2200, "cache_creation_tokens": 300})
        # m1 arrives twice (one event per content block) and counts once
        self.assertEqual((s["lead_input_tokens"], s["lead_output_tokens"]), (130, 80))

    def test_prompt_frontmatter_is_dropped(self):
        self.assertEqual(run.strip_frontmatter("---\ntags: [x]\n---\n\nready to push?"), "ready to push?")
        self.assertEqual(run.strip_frontmatter("ready to push?"), "ready to push?")


if __name__ == "__main__":
    unittest.main()
