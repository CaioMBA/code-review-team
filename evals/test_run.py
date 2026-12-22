import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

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
        # the stream's output counts are only starting values: unknown without the subagent transcript
        self.assertEqual(s["subagents"][0], {
            "description": "Hacker review", "model": "claude-sonnet-4", "input_tokens": 250,
            "output_tokens": None, "cache_read_tokens": 2200, "cache_creation_tokens": 300})
        # m1 arrives twice (one event per content block) and counts once
        self.assertEqual((s["lead_input_tokens"], s["lead_output_tokens"]), (130, 900))
        self.assertEqual(s["model_usage"], {"claude-sonnet-4": {"outputTokens": 1500}})

    def test_subagent_usage_from_transcripts(self):
        on_disk = run.read_subagent_usage(HERE / "fixtures", "s1")
        lines = (HERE / "fixtures" / "stream-sample.jsonl").read_text(encoding="utf-8").splitlines()
        agent = run.parse_stream(lines, on_disk)["subagents"][0]
        self.assertEqual((agent["input_tokens"], agent["output_tokens"], agent["cache_read_tokens"]),
                         (250, 1100, 2200))
        self.assertEqual(run.read_subagent_usage(HERE / "fixtures", None), {})

    def test_turns_and_duration_sum_over_results(self):
        results = [{"type": "result", "num_turns": n, "duration_ms": 1000, "total_cost_usd": n,
                    "usage": {"output_tokens": 10}} for n in (2, 3)]
        s = run.parse_stream([json.dumps(r) for r in results])
        self.assertEqual((s["turns"], s["duration_s"], s["cost_usd"], s["lead_output_tokens"]), (5, 2, 3, 20))

    def test_prompt_frontmatter_is_dropped(self):
        self.assertEqual(run.strip_frontmatter("---\ntags: [x]\n---\n\nready to push?"), "ready to push?")
        self.assertEqual(run.strip_frontmatter("ready to push?"), "ready to push?")


class CredentialsTest(unittest.TestCase):
    def refresh(self, new, current):
        with tempfile.TemporaryDirectory() as root:
            config, user = Path(root, "config"), Path(root, "user.json")
            config.mkdir()
            (config / ".credentials.json").write_text(new)
            user.write_text(current)
            with mock.patch.object(run, "user_credentials", lambda: user), mock.patch("sys.stderr") as err:
                run.remove_config(config, b"copied")
            self.assertFalse(config.exists())
            self.assertEqual(sorted(p.name for p in Path(root).iterdir()), ["user.json"])
            return user.read_text(), err.write.called

    def test_only_a_newer_valid_login_is_copied_back(self):
        def login(expires, token="r"):
            return json.dumps({"claudeAiOauth": {"refreshToken": token, "expiresAt": expires}})

        self.assertEqual(self.refresh(login(2), login(1)), (login(2), False))
        self.assertEqual(self.refresh(login(2), login(3)), (login(3), False))
        for broken in (login(2, ""), "{"):
            self.assertEqual(self.refresh(broken, login(1)), (login(1), True))


class AllCasesTest(unittest.TestCase):
    def test_all_runs_every_case_folder(self):
        ran = []
        with mock.patch.object(run, "run_case", lambda case, *_: ran.append(case)), \
                mock.patch.object(run, "report", lambda *_: False), \
                mock.patch.object(sys, "argv", ["run.py", "--all"]), mock.patch("sys.stdout"):
            self.assertEqual(run.main(), 0)
        folders = [p.name for p in HERE.iterdir() if (p / "case.yaml").is_file()]
        self.assertEqual(sorted(ran), sorted(folders))
        self.assertIn("supply-chain-dep-bump", ran)


class InterruptTest(unittest.TestCase):
    def test_ctrl_c_cancels_queued_cases(self):
        started, release = [], threading.Event()

        def run_case(case, *_):
            started.append(case)
            release.wait(5)

        def interrupt(_):
            if started:
                raise KeyboardInterrupt

        with mock.patch.object(run, "run_case", run_case), mock.patch.object(run.time, "sleep", interrupt), \
                mock.patch.object(sys, "argv", ["run.py", "--all"]), mock.patch("sys.stdout"):
            # release the running case only after the queue has been cancelled
            shutdown = run.ThreadPoolExecutor.shutdown

            def cancel_then_release(pool, *args, **kwargs):
                shutdown(pool, *args, **kwargs)
                threading.Event.set(release)

            with mock.patch.object(run.ThreadPoolExecutor, "shutdown", cancel_then_release):
                self.assertRaises(KeyboardInterrupt, run.main)
        self.assertEqual(len(started), 1)


if __name__ == "__main__":
    unittest.main()
