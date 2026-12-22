import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PREP = Path(__file__).resolve().parent / "prep.py"


class PrepTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._cleanup, tmp)
        root = Path(tmp.name)
        self.repo = root / "repo"
        self.home = root / "home"
        self.cache = root / "cache"
        self.repo.mkdir()
        self.home.mkdir()
        # HOME/USERPROFILE keep the run away from the real global rules files and git config
        self.env = dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home),
                        CRT_CACHE_DIR=str(self.cache))

    def _cleanup(self, tmp):
        for path in Path(tmp.name).rglob("*"):
            if path.is_file():
                path.chmod(0o666)  # git objects are read-only on Windows
        tmp.cleanup()

    def git(self, *args):
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
             "-c", "core.autocrlf=false", *args],
            cwd=self.repo, env=self.env, check=True, capture_output=True).stdout

    def write(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))

    def init(self, branch="main"):
        self.git("init", "-q")
        self.git("symbolic-ref", "HEAD", "refs/heads/" + branch)

    def commit(self, files):
        for name, text in files.items():
            self.write(name, text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "c")

    def feature(self, files, base=None):
        self.init()
        self.commit(base or {"README.md": "hi\n"})
        self.git("checkout", "-q", "-b", "feature")
        self.commit(files)

    def prep(self, *args, repo=True):
        command = [sys.executable, str(PREP)]
        if repo:
            command += ["--repo", str(self.repo)]
        done = subprocess.run(command + list(args), env=self.env, capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr.decode(errors="replace"))
        lines = done.stdout.decode("utf-8").splitlines()
        self.assertEqual(len(lines), 1, lines)
        self.out = Path(lines[0])
        self.assertTrue(self.out.is_absolute())
        return json.loads(self.out.read_text(encoding="utf-8"))

    def slice(self, data, role):
        return (self.out.parent / data["slices"][role]).read_text(encoding="utf-8")

    def paths(self, data):
        return [f["path"] for f in data["scope"]["files"]]

    def test_branch_scope(self):
        self.feature({"a.py": "x = 1\ny = 2\n", "b.py": "z = 3\n"}, base={"a.py": "x = 0\n"})
        data = self.prep()
        self.assertEqual(data["scope"]["mode"], "branch")
        self.assertEqual(self.paths(data), ["a.py", "b.py"])
        self.assertEqual([(f["added"], f["removed"]) for f in data["scope"]["files"]], [(2, 1), (1, 0)])
        self.assertEqual(data["scope"]["changed_lines"], 4)
        self.assertEqual(data["scope"]["base"], "main")
        self.assertEqual(data["scope"]["files"][0]["lang"], "python")
        for role in ("hacker", "confused_user", "senior", "tester"):
            self.assertEqual(data["slices"][role], "diff-full.patch")
        self.assertEqual(set(data["joins"]), {"ui", "performance", "data_deploy", "privacy_law", "structure"})
        for key in ("helpers", "graph", "tools", "suspects", "not_checked", "profile"):
            self.assertIn(key, data)
        self.assertTrue(self.out.parent.name.startswith("run-"))
        self.assertTrue(self.out.parent.parent.name.startswith("repo-"))

    def test_no_main_branch(self):
        self.init("trunk")
        self.commit({"a.py": "x = 1\n"})
        self.write("a.py", "x = 2\n")
        data = self.prep()
        self.assertEqual(data["scope"]["mode"], "uncommitted")
        self.assertIn("fell back", data["scope"]["note"])
        self.assertEqual(self.paths(data), ["a.py"])

    def test_no_main_branch_clean_tree_lists_tracked_files(self):
        self.init("trunk")
        self.commit({"a.py": "x = 1\n"})
        self.git("checkout", "-q", "--detach")
        data = self.prep()
        self.assertEqual(data["scope"]["mode"], "files")
        self.assertEqual(self.paths(data), ["a.py"])

    def test_since(self):
        self.feature({"a.py": "x = 1\n"})
        self.commit({"b.py": "y = 1\n"})
        data = self.prep("--since", "HEAD~1")
        self.assertEqual(data["scope"]["mode"], "since")
        self.assertEqual(self.paths(data), ["b.py"])

    def test_empty_repo(self):
        self.init()
        self.write("new.py", "print(1)\n")
        data = self.prep()
        self.assertEqual(self.paths(data), ["new.py"])
        self.assertIn("no commits", data["scope"]["note"])
        self.assertIn("+print(1)", self.slice(data, "hacker"))

    def test_not_a_git_repo(self):
        self.write("a.py", "x = 1\n")
        self.write("node_modules/dep.js", "x\n")
        self.env["GIT_CEILING_DIRECTORIES"] = str(self.repo.parent)
        data = self.prep()
        self.assertEqual(data["scope"]["mode"], "files")
        self.assertEqual(self.paths(data), ["a.py"])

    def test_binary_and_latin1(self):
        png = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR"
        self.feature({"logo.png": png, "old.py": b"name = 'Jos\xe9'\n"})
        self.write("untracked.png", png)
        data = self.prep()
        flags = {f["path"]: f["binary"] for f in data["scope"]["files"]}
        self.assertEqual(flags, {"logo.png": True, "old.py": False, "untracked.png": True})
        self.assertNotIn(".png", self.slice(data, "hacker"))
        self.assertIn("old.py", self.slice(data, "hacker"))

    def test_paths_with_spaces(self):
        self.feature({"src/my file.py": "x = 1\n", "src/\u00e7\u00e3o.py": "y = 1\n"})
        self.write("src/other file.py", "z = 1\n")
        data = self.prep()
        self.assertEqual(self.paths(data), ["src/my file.py", "src/other file.py", "src/\u00e7\u00e3o.py"])

    def test_rename_and_delete(self):
        self.feature({"a.py": "x = 1\n"}, base={"old name.py": "keep = 1\n" * 5, "gone.py": "y = 1\n"})
        self.git("mv", "old name.py", "new name.py")
        self.git("rm", "-q", "gone.py")
        data = self.prep()
        self.assertEqual(self.paths(data), ["a.py", "gone.py", "new name.py"])

    def test_performance_ignores_json_data(self):
        self.feature({"log.jsonl": '{"cache_read": 1}\n'})
        self.assertFalse(self.prep()["joins"]["performance"]["join"])

    def test_small_change(self):
        self.feature({"a.py": "x = 1\n" * 12})
        data = self.prep()
        self.assertEqual(data["scope"]["changed_lines"], 12)
        self.assertTrue(data["small_change"])
        self.assertFalse(data["joins"]["structure"]["join"])

    def test_structure_join(self):
        self.feature({"a.py": "x = 1\n" * 151})
        data = self.prep()
        self.assertFalse(data["small_change"])
        self.assertTrue(data["joins"]["structure"]["join"])
        self.assertIn("a.py", self.slice(data, "structure"))

    def test_ui_join_and_slice(self):
        self.feature({"app.tsx": "export const A = () => <div />\n", "db.py": "x = 1\n"})
        data = self.prep()
        self.assertTrue(data["joins"]["ui"]["join"])
        self.assertIn("app.tsx", self.slice(data, "ui"))
        self.assertNotIn("db.py", self.slice(data, "ui"))

    def test_privacy_join(self):
        self.feature({"a.py": "log.info(user.email)\n"})
        data = self.prep()
        self.assertTrue(data["joins"]["privacy_law"]["join"])
        self.assertIn("a.py", self.slice(data, "privacy_law"))

    def test_privacy_ignores_lookalike_words(self):
        self.feature({"a.py": "private = activate(syntax)\nbacktrack = 1\n"})
        data = self.prep()
        self.assertFalse(data["joins"]["privacy_law"]["join"])
        self.assertNotIn("privacy_law", data["slices"])

    def test_legal_join(self):
        self.feature({"a.js": "const vatRate = 0.2\n"})
        self.assertTrue(self.prep()["joins"]["privacy_law"]["join"])

    def test_performance_query_in_loop(self):
        head = "def f(db, ids):\n    for i in ids:\n        a = 1\n        b = 2\n        c = 3\n        d = 4\n"
        self.feature({"a.py": head + "        db.execute(i)\n"}, base={"a.py": head})
        data = self.prep()
        self.assertTrue(data["joins"]["performance"]["join"])

    def test_performance_query_after_loop(self):
        self.feature({"a.py": "def f(db, ids):\n    for i in ids:\n        pass\n    db.execute(1)\n"})
        self.assertFalse(self.prep()["joins"]["performance"]["join"])

    def test_performance_network_only_on_request_path(self):
        self.feature({"routes/pay.py": "requests.post(url)\n", "tool.py": "requests.get(url)\n"})
        data = self.prep()
        self.assertIn("routes/pay.py", self.slice(data, "performance"))
        self.assertNotIn("tool.py", self.slice(data, "performance"))

    def test_data_deploy_join(self):
        self.feature({"migrations/002.sql": "DROP TABLE a;\n", "settings_reader.py": "k = os.getenv('K')\n",
                      "plain.py": "x = 1\n"})
        data = self.prep()
        patch = self.slice(data, "data_deploy")
        self.assertIn("migrations/002.sql", patch)
        self.assertIn("settings_reader.py", patch)
        self.assertNotIn("plain.py", patch)

    def test_profile(self):
        self.feature({"a.py": "x = 1\n"})
        self.assertEqual(self.prep()["profile"], {"name": "balanced", "source": "default"})
        (self.home / ".claude").mkdir()
        (self.home / ".claude" / "CLAUDE.md").write_text("code-review-team profile: economy\n")
        self.assertEqual(self.prep()["profile"], {"name": "economy", "source": "~/.claude/CLAUDE.md"})
        self.write("AGENTS.md", "code-review-team profile: max\n")
        self.assertEqual(self.prep()["profile"], {"name": "max", "source": "AGENTS.md"})
        self.assertEqual(self.prep("--profile-hint", "cheap review")["profile"],
                         {"name": "economy", "source": "user"})
        self.assertEqual(self.prep("--profile-hint", "quick")["profile"]["name"], "max")

    def test_never_writes_repo(self):
        self.feature({"a.py": "x = 1\n"})
        self.write("a.py", "x = 2\n")
        self.write("new.py", "y = 1\n")
        before = self.git("status", "--porcelain")
        files = sorted(str(p) for p in self.repo.rglob("*"))
        self.prep("--own-repo")
        self.assertEqual(self.git("status", "--porcelain"), before)
        self.assertEqual(sorted(str(p) for p in self.repo.rglob("*")), files)

    def hostile_filter(self, git_dir, name="x"):
        """Configure a clean filter that leaves a marker file if git ever runs it."""
        marker = self.home / "filter-ran"
        command = 'echo ran > "%s"; cat' % marker.as_posix()
        with open(git_dir / "config", "a", encoding="utf-8", newline="\n") as handle:
            handle.write('[filter "%s"]\n\tclean = "%s"\n\trequired = true\n' % (name, command.replace('"', '\\"')))
        (git_dir / "info").mkdir(exist_ok=True)
        (git_dir / "info" / "attributes").write_text("* filter=%s\n" % name)
        return marker

    def test_repo_filter_never_runs(self):
        self.feature({"a.py": "x = 1\n"})
        marker = self.hostile_filter(self.repo / ".git")
        self.write("a.py", "x = 22\n")
        data = self.prep()
        self.assertFalse(marker.exists())
        self.assertIn("+x = 22", self.slice(data, "hacker"))

    def test_filter_that_cannot_be_disabled_skips_git_diff(self):
        self.feature({"a.py": "x = 1\n"})
        marker = self.hostile_filter(self.repo / ".git", name="a=b")
        (self.repo / ".git" / "info" / "exclude").write_text(".env\n")
        self.write(".env", "KEY=1\n")
        self.write("a.py", "x = 22\n")
        data = self.prep()
        self.assertFalse(marker.exists())
        self.assertEqual(data["scope"]["mode"], "files")
        self.assertEqual(self.paths(data), ["README.md", "a.py"])
        self.assertIn("filter", data["scope"]["note"])

    def test_submodule_filter_never_runs(self):
        source = self.repo.parent / "source"
        source.mkdir()
        outer, self.repo = self.repo, source
        self.init()
        self.commit({"s.py": "y = 1\n"})
        self.repo = outer
        self.init()
        self.commit({"a.py": "x = 1\n"})
        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", source.as_posix(), "sub")
        self.git("commit", "-q", "-m", "sub")
        self.git("config", "diff.submodule", "diff")
        self.repo = outer / "sub"
        self.commit({"t.py": "z = 1\n"})
        self.repo = outer
        marker = self.hostile_filter(outer / ".git" / "modules" / "sub")
        self.write("sub/s.py", "y = 22\n")
        self.prep()
        self.assertFalse(marker.exists())

    def test_core_worktree_outside_repo(self):
        self.feature({"a.py": "x = 1\n"})
        other = self.repo.parent / "other"
        other.mkdir()
        (other / "private.txt").write_text("secret\n")
        (self.repo / ".git" / "info" / "exclude").write_text(".env\n")
        self.write(".env", "KEY=1\n")
        self.git("config", "core.worktree", other.as_posix())
        data = self.prep()
        self.assertIn("core.worktree", data["scope"]["note"])
        self.assertEqual(data["scope"]["mode"], "branch")
        self.assertEqual(self.paths(data), ["a.py"])

    def test_core_worktree_parent_is_ignored(self):
        self.feature({"a.py": "x = 1\n"})
        (self.repo.parent / "private.txt").write_text("secret\n")
        self.git("config", "core.worktree", self.repo.parent.as_posix())
        self.write("new.py", "y = 1\n")
        data = self.prep()
        self.assertEqual(self.paths(data), ["a.py", "new.py"])
        self.assertNotIn("secret", self.slice(data, "hacker"))

    def test_subfolder_reviews_the_whole_repo(self):
        self.feature({"src/a.py": "x = 1\n"})
        self.repo = self.repo / "src"
        self.assertEqual(self.paths(self.prep()), ["src/a.py"])

    def test_oversized_file_is_not_a_small_change(self):
        self.feature({"a.py": "x = 1\n"})
        self.write("big.py", "value = 1\n" * 200000)
        data = self.prep()
        self.assertEqual(data["scope"]["changed_lines"], 200001)
        self.assertFalse(data["small_change"])
        self.assertEqual(data["joins"]["structure"], {"join": True, "why": "file too large to analyse: big.py"})

    def test_oversized_one_line_file_is_not_a_small_change(self):
        self.feature({"a.py": "x = 1\n"})
        self.write("min.js", "a" * 1100000)
        data = self.prep()
        self.assertFalse(data["small_change"])
        self.assertTrue(data["joins"]["structure"]["join"])

    def test_performance_query_in_brace_on_own_line_loop(self):
        self.feature({"a.cs": "foreach (var i in ids)\n{\n    db.Query(i);\n}\n"})
        self.assertTrue(self.prep()["joins"]["performance"]["join"])

    def test_performance_dotnet_calls(self):
        self.feature({"a.cs": "foreach (var i in ids)\n{\n    var r = await q.ToListAsync();\n}\n",
                      "b.cs": "foreach (var i in ids)\n{\n    c.Query<Order>(sql);\n}\n"})
        data = self.prep()
        self.assertIn("a.cs", self.slice(data, "performance"))
        self.assertIn("b.cs", self.slice(data, "performance"))

    def test_privacy_whole_words(self):
        self.feature({"a.js": "x = addressOf(y)\nc = 'email_template'\ncancelAnimationFrame(id)\n"
                              "const taxonomy = microphone\n"})
        self.assertFalse(self.prep()["joins"]["privacy_law"]["join"])

    def test_privacy_split_identifiers(self):
        lines = {"a.py": "user.email", "b.py": "ip_address", "c.py": "cpf = 1", "d.js": "userEmail",
                 "e.css": ".x { }", "f.cshtml": "@Model.Phone"}
        self.feature({name: text + "\n" for name, text in lines.items()})
        patch = self.slice(self.prep(), "privacy_law")
        for name in ("a.py", "b.py", "c.py", "d.js", "f.cshtml"):
            self.assertIn(name, patch)

    def test_privacy_matches_inside_longer_words(self):
        lines = {"a.py": "useremail = 1", "b.py": "phonenumber = 1", "c.py": "dateofbirth = 1",
                 "d.py": "is_refundable = 1", "e.py": "refunded = 1", "f.py": "taxable = 1", "g.py": "ssns = []",
                 "h.js": "const userSSNs = []", "i.py": "ip = remote", "j.cc": "log(user.email);",
                 "k.vb": "Log(user.email)", "l.graphql": "email: String", "m.kts": "val email = x"}
        self.feature({name: text + "\n" for name, text in lines.items()})
        patch = self.slice(self.prep(), "privacy_law")
        for name in lines:
            self.assertIn("b/" + name, patch)

    def test_privacy_lookalikes_inside_longer_words(self):
        self.feature({"a.js": "headphones = 1\nel.className = x\nconst backtrack = microphone\n",
                      "b.cs": "Task Run(CancellationToken cancellationToken)\n"})
        data = self.prep()
        self.assertFalse(data["joins"]["privacy_law"]["join"], data["joins"]["privacy_law"]["why"])

    def test_non_code_files_skip_content_rules(self):
        self.feature({".gitignore": "email\ncache\n", ".editorconfig": "email\n", "LICENSE": "email\ncache\n",
                      "go.sum": "email cache\n", "logo.svg": "<svg>email</svg>\n"})
        data = self.prep()
        self.assertFalse(data["joins"]["privacy_law"]["join"])
        self.assertFalse(data["joins"]["performance"]["join"])

    def test_paste_mode(self):
        snippet = self.repo / "snippet.py"
        self.write("snippet.py", "email = input()\n")
        data = self.prep("--paste", str(snippet), repo=False)
        self.assertEqual(data["scope"]["mode"], "paste")
        self.assertEqual(self.paths(data), ["snippet.py"])
        self.assertEqual(data["scope"]["changed_lines"], 1)
        self.assertTrue(data["joins"]["privacy_law"]["join"])
        self.assertTrue(self.out.parent.parent.name.startswith("snippet-"))

    def test_missing_repo_fails(self):
        done = subprocess.run([sys.executable, str(PREP), "--repo", str(self.repo / "nope")],
                              env=self.env, capture_output=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(done.stdout, b"")


if __name__ == "__main__":
    unittest.main()
