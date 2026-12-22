import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
STATE = Path(__file__).resolve().parent / "state.py"
sys.path.insert(0, str(STATE.parent))
import state  # noqa: E402


class StateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.dir = self.root / "cache"

    def save(self, text, round_=1):
        prep_json = self.root / "prep.json"
        prep_json.write_text(json.dumps({"round": round_, "state_dir": str(self.dir), "root": str(self.repo)}),
                             encoding="utf-8")
        findings = self.root / "findings.txt"
        findings.write_text(text, encoding="utf-8")
        return subprocess.run([sys.executable, str(STATE), "save", str(prep_json), str(findings)],
                              capture_output=True, encoding="utf-8")

    def test_round_trip(self):
        state.save_findings(self.dir, 1, "ui", ["LOW | new | a.css:1 | p | c | f"])
        state.save_findings(self.dir, 1, "hacker", [])
        self.assertEqual(state.load_findings(self.dir, 1),
                         {"ui": ["LOW | new | a.css:1 | p | c | f"], "hacker": []})
        self.assertIsNone(state.load_findings(self.dir, 2))

    def test_secrets_are_masked(self):
        secrets = ["sk_live_abcdef123456", "ghp_" + "a1" * 18, "AKIA" + "A" * 16, "hunter2hunter2", "MIIEowIBAAK"]
        lines = ["CRITICAL | new | c.py:1 | key %s in code | c | f" % secret for secret in secrets[:3]]
        lines.append('HIGH | new | c.py:2 | password = "%s" | c | f' % secrets[3])
        lines.append("HIGH | new | c.py:3 | -----BEGIN RSA PRIVATE KEY----- %s | c | f" % secrets[4])
        more = [("key %s", "sk-proj-" + "Ab1_" * 8), ("key %s", "ghs_" + "b2" * 18),
                ("key %s", "github_pat_" + "c3" * 20), ("key %s", "AIza" + "d4" * 17),
                ("url postgres://app:%s@db/x", "s3cretpass"), ("password=%s set", "hunter3hunter3"),
                ("password: `%s` set", "tr0ub4dor&3")]
        lines += ["HIGH | new | c.py:4 | %s | c | f" % (text % secret) for text, secret in more]
        secrets += [secret for _, secret in more]
        more = [("password `%s` set", "hunter4hunter4"), ('SECRET_KEY = "%s"', "django-insecure-abc123"),
                ("AWS_SECRET_ACCESS_KEY=%s", "wJalrXUtnFEMIabc")]
        lines += ["HIGH | new | c.py:5 | %s | c | f" % (text % secret) for text, secret in more]
        secrets += [secret for _, secret in more]
        state.save_findings(self.dir, 1, "hacker", lines)
        stored = state.round_file(self.dir, 1).read_text(encoding="utf-8")
        for secret in secrets:
            self.assertNotIn(secret, stored)
        self.assertIn("***", stored)

    def test_prose_is_not_masked(self):
        line = "LOW | new | a.py:1 | the password field is required | the token's age isn't checked | f"
        state.save_findings(self.dir, 1, "ui", [line])
        self.assertEqual(state.load_findings(self.dir, 1), {"ui": [line]})

    def test_fingerprint_stable(self):
        problem = "average divides by zero on an empty list"
        first = state.fingerprint("a.py", problem, "return sum(x) / len(x)")
        self.assertEqual(state.fingerprint("a.py", problem, "\t\treturn  sum(x)/len(x)  "), first)
        self.assertEqual(state.fingerprint("a.py", problem.upper() + " again", "return sum(x) / len(x)"), first)
        self.assertNotEqual(state.fingerprint("b.py", problem, "return sum(x) / len(x)"), first)

    def test_known_existing_finding_is_reported_when_the_line_moved(self):
        source = self.repo / "a.py"
        source.write_text("x = 1\ny = x / 0\n", encoding="utf-8")
        line = "senior | HIGH | %s | a.py:%d | divides by zero | case | fix\n"
        self.assertEqual(self.save(line % ("existing", 2)).stdout, "")
        source.write_text("\n\n\nx = 1\n    y = x/0\n", encoding="utf-8")
        done = self.save(line % ("existing", 5) + line % ("new", 5))
        self.assertIn("a.py:5 | divides by zero | still present (first seen ", done.stdout)
        self.assertEqual(done.stdout.count("still present"), 1)
        self.assertEqual(len(state.load_findings(self.dir, 1)["senior"]), 2)  # nothing is suppressed

    def test_values_prep_flagged_are_masked_wherever_they_are_quoted(self):
        run = self.root / "run"
        run.mkdir()
        (self.repo / "config.py").write_text('DB_PASSWORD = "admin123"\n', encoding="utf-8")
        (self.repo / "keys.txt").write_text('signing = "Zq81xx"\n', encoding="utf-8")
        # removed by a fix: only the diff still has it
        (run / "diff-fix.patch").write_text("-API_TOKEN=t0ps3cret\n+password = input()\n", encoding="utf-8")
        state.write_json(state.snapshot_file(self.dir, 1), {"text": {"db.py": ["pwd_secret: 'hunt'"]}})
        (run / "prep.json").write_text(json.dumps({
            "round": 2, "state_dir": str(self.dir), "root": str(self.repo),
            "suspects": [{"rule": "secret", "file": "config.py", "line": 1}],
            "tools": [{"name": "gitleaks", "status": "fail", "tail": "File:        keys.txt\nLine:        1\n"}]}),
            encoding="utf-8")
        findings = self.root / "findings.txt"
        findings.write_text("hacker | HIGH | existing | app.py:3 | prints admin:admin123 and t0ps3cret | "
                            "Zq81xx, hunt | stop printing the input\n", encoding="utf-8")
        done = subprocess.run([sys.executable, str(STATE), "save", str(run / "prep.json"), str(findings)],
                              capture_output=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        stored = state.round_file(self.dir, 2).read_text(encoding="utf-8")
        for value in ("admin123", "t0ps3cret", "Zq81xx", "hunt"):
            self.assertNotIn(value, stored)
        self.assertIn("prints admin:*** and ***", stored)
        self.assertIn("stop printing the input", stored)

    def test_value_masking_leaves_location_severity_and_longer_words_alone(self):
        (self.repo / "c.py").write_text('password = "test"\nmax_tokens = 1000\nsecret_level = "HIGH"\n'
                                        'stop_tokens = "halt"\npassword2 = "admin123"\n', encoding="utf-8")
        prep_json = self.root / "prep.json"
        prep_json.write_text(json.dumps({"round": 1, "state_dir": str(self.dir), "root": str(self.repo),
                                         "suspects": [{"rule": "secret", "file": "c.py", "line": n}
                                                      for n in range(1, 6)]}), encoding="utf-8")
        findings = self.root / "findings.txt"
        findings.write_text("tester | HIGH | new | tests/test_users.py:1000 | test_users halts at 1000: halt | "
                            "a test logs admin:admin123 | f\n", encoding="utf-8")
        done = subprocess.run([sys.executable, str(STATE), "save", str(prep_json), str(findings)],
                              capture_output=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(state.load_findings(self.dir, 1)["tester"], [
            "HIGH | new | tests/test_users.py:1000 | test_users halts at 1000: halt | a *** logs admin:*** | f"])

    def test_saved_findings_file_is_deleted(self):
        self.assertEqual(self.save("ui | LOW | new | a.py:1 | p | c | f\n").returncode, 0)
        self.assertFalse((self.root / "findings.txt").exists())

    def test_no_findings_still_writes_the_round(self):
        self.assertEqual(self.save("").returncode, 0)
        self.assertEqual(state.load_findings(self.dir, 1), {})

    def test_bad_line_saves_nothing(self):
        for text in ("ux | LOW | new | a.py:1 | p | c | f\n", "def secret(): pass\n"):
            done = self.save(text)
            self.assertNotEqual(done.returncode, 0)
            self.assertIsNone(state.load_findings(self.dir, 1))


if __name__ == "__main__":
    unittest.main()
