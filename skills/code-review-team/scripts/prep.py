#!/usr/bin/env python3
"""Step 0 of the review without a model: scope, size, reviewer joins and diff slices.

Prints the path of prep.json. Never writes to the reviewed repo. The repo's config is
untrusted: git is called with its filters, hooks, fsmonitor, external diff, textconv,
lazy fetch and submodule inspection turned off.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

SMALL_CHANGE_LINES = 30
STRUCTURE_LINES = 150
MAX_FILE_BYTES = 1000000
MAX_WALK_FILES = 2000
ALWAYS = ("hacker", "confused_user", "senior", "tester")
CACHE_ROOT = "~/.cache/code-review-team"
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", "target", ".next"}

LANGS = {
    ".py": "python", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "jsx",
    ".ts": "typescript", ".tsx": "tsx", ".vue": "vue", ".svelte": "svelte", ".astro": "astro",
    ".html": "html", ".htm": "html", ".css": "css", ".scss": "scss", ".less": "less",
    ".java": "java", ".kt": "kotlin", ".swift": "swift", ".dart": "dart", ".cs": "csharp",
    ".go": "go", ".rs": "rust", ".rb": "ruby", ".php": "php", ".c": "c", ".h": "c", ".cpp": "cpp",
    ".sql": "sql", ".prisma": "prisma", ".tf": "terraform", ".sh": "shell", ".ps1": "powershell",
    ".json": "json", ".jsonl": "json", ".yml": "yaml", ".yaml": "yaml", ".toml": "toml", ".xml": "xml",
    ".md": "markdown", ".txt": "text", ".rst": "text",
    ".scala": "scala", ".ex": "elixir", ".exs": "elixir", ".lua": "lua", ".pl": "perl", ".r": "r",
    ".m": "objective-c", ".mm": "objective-c", ".groovy": "groovy", ".xaml": "xaml",
    ".cshtml": "template", ".razor": "template", ".erb": "template", ".ejs": "template", ".hbs": "template",
    ".handlebars": "template", ".twig": "template", ".jinja": "template", ".jinja2": "template",
    ".j2": "template", ".liquid": "template", ".pug": "template", ".mustache": "template", ".njk": "template",
}


# ---------- git ----------

def git(root, *args, config=()):
    """Return (ok, stdout, stderr)."""
    command = ["git", "--no-optional-locks", "-c", "core.quotepath=false", "-c", "core.fsmonitor=false",
               "-c", "core.hooksPath=" + os.devnull, "-c", "protocol.allow=never",
               "-c", "diff.relative=false"] + list(config) + ["-C", str(root), "--work-tree=" + str(root)]
    command += list(args)
    # GIT_ALLOW_PROTOCOL also beats a repo's protocol.<name>.allow, and covers git without GIT_NO_LAZY_FETCH
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="")
    try:
        done = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, timeout=120, env=env)
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, "", str(error)
    return (done.returncode == 0, done.stdout.decode("utf-8", "replace"),
            done.stderr.decode("utf-8", "replace"))


def commit_of(root, ref):
    if not ref or ref.startswith("-"):
        return None
    ok, out, _ = git(root, "rev-parse", "--verify", "--quiet", ref + "^{commit}")
    return out.strip() if ok else None


def filter_overrides(root):
    """-c options that switch off the repo's own filters (global ones such as LFS stay).

    None when that can't be guaranteed, and git diff must not run.
    """
    ok, out, _ = git(root, "config", "--list", "--show-scope", "--name-only", "-z")
    if not ok:
        return None
    parts = out.split("\0")
    names = {key[len("filter."):key.rindex(".")] for scope, key in zip(parts[::2], parts[1::2])
             if scope in ("local", "worktree") and key.startswith("filter.") and key.count(".") > 1}
    if any("=" in name for name in names):  # -c splits at the first "="
        return None
    return [arg for name in sorted(names) for setting in ("clean=", "process=", "smudge=", "required=false")
            for arg in ("-c", "filter.%s.%s" % (name, setting))]


def git_diff(root, ref, overrides, not_checked):
    # "dirty" and "short" stop git from running inside submodules, which have their own config
    ok, out, err = git(root, "diff", "--no-ext-diff", "--no-textconv", "--no-color", "-M",
                       "--ignore-submodules=dirty", "--submodule=short",
                       "--src-prefix=a/", "--dst-prefix=b/", ref, "--", config=overrides)
    if not ok:
        not_checked.append("git diff failed: " + err.strip()[:200])
    return out


def split_z(out):
    return [name for name in out.split("\0") if name]


# ---------- files and patches ----------

def lang_of(path):
    name = path.rsplit("/", 1)[-1]
    if name.startswith("Dockerfile"):
        return "dockerfile"
    return LANGS.get(os.path.splitext(name)[1].lower(), "")


def record(path, patch="", binary=False, added=(), removed=0, content=None):
    return {"path": path, "lang": lang_of(path), "binary": binary, "patch": patch,
            "added_lines": list(added), "removed": removed, "content": content or [],
            "skipped": None, "skipped_lines": 0}


def count_lines(path):
    count, last = 0, b"\n"
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            count += chunk.count(b"\n")
            last = chunk[-1:]
    return count + (last != b"\n")


def read_text(path):
    """Return (lines, binary, too_large). A symlink reads as its target path, as git stores it."""
    if os.path.islink(path):
        return [os.readlink(path)], False, False
    with open(path, "rb") as handle:
        raw = handle.read(MAX_FILE_BYTES + 1)
    if b"\0" in raw[:8000]:
        return [], True, False
    if len(raw) > MAX_FILE_BYTES:
        return [], False, True
    lines = raw.decode("utf-8", "replace").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines, False, False


def new_file_record(full, path, not_checked):
    try:
        lines, binary, too_large = read_text(full)
        skipped_lines = count_lines(full) if too_large else 0
    except OSError as error:
        not_checked.append("could not read %s: %s" % (path, error.strerror))
        item = record(path)
        item["skipped"] = "file could not be read: " + path
        return item
    patch = "diff --git a/%s b/%s\nnew file mode 100644\n--- /dev/null\n+++ b/%s\n" % (path, path, path)
    if lines:
        patch += "@@ -0,0 +1,%d @@\n" % len(lines) + "".join("+" + line + "\n" for line in lines)
    item = record(path, patch, binary, list(enumerate(lines, 1)), content=lines)
    if too_large:
        item["skipped"], item["skipped_lines"] = "file too large to analyse: " + path, skipped_lines
        not_checked.append("too large to include in the diff: " + path)
    return item


def block_path(header):
    for prefix in ("rename to ", "+++ b/", "--- a/"):
        for line in header:
            if line.startswith(prefix):
                return line[len(prefix):].rstrip("\t\r")
    match = re.match(r"diff --git a/(.*) b/\1$", header[0].rstrip("\r"))
    return match.group(1) if match else header[0].rsplit(" b/", 1)[-1].strip('"\r')


def parse_patch(patch):
    records = []
    for block in re.split(r"(?m)^(?=diff --git )", patch):
        if not block.startswith("diff --git "):
            continue
        header, added, removed, number, binary = [], [], 0, None, False
        for line in block.split("\n"):
            hunk = re.match(r"@@ -\S+ \+(\d+)", line)
            if hunk:
                number = int(hunk.group(1))
            elif number is None:
                header.append(line)
                binary = binary or line.startswith(("Binary files ", "GIT binary patch"))
            elif line.startswith("+"):
                added.append((number, line[1:].rstrip("\r")))
                number += 1
            elif line.startswith("-"):
                removed += 1
            elif not line.startswith("\\"):
                number += 1
        records.append(record(block_path(header), block, binary, added, removed))
    return records


def walk_files(root, not_checked):
    paths = []
    for folder, dirs, names in os.walk(str(root)):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(names):
            paths.append(Path(folder, name).relative_to(root).as_posix())
            if len(paths) >= MAX_WALK_FILES:
                not_checked.append("stopped listing files at %d" % MAX_WALK_FILES)
                return paths
    return paths


# ---------- scope ----------

def git_scope(root, base_arg, since_arg, overrides, not_checked):
    """Return (base, head, mode, note, records)."""
    head = commit_of(root, "HEAD")
    notes, records, base, mode = [], [], None, "uncommitted"
    _, untracked, _ = git(root, "ls-files", "--others", "--exclude-standard", "-z")
    untracked = [p for p in split_z(untracked) if not p.endswith("/")]

    if head is None:
        mode = "files"
        notes.append("repository has no commits; reviewing all files")
        _, tracked, _ = git(root, "ls-files", "-z")
        untracked = sorted(set(split_z(tracked) + untracked))
    else:
        diff_from = None
        if since_arg:
            diff_from = commit_of(root, since_arg)
            if diff_from:
                base, mode = since_arg, "since"
            else:
                notes.append("--since %s not found; ignored" % since_arg)
        if not diff_from:
            if base_arg and not commit_of(root, base_arg):
                notes.append("--base %s not found; ignored" % base_arg)
            for name in (base_arg, "main", "master", "origin/HEAD"):
                commit = commit_of(root, name)
                if not commit:
                    continue
                ok, merge_base, _ = git(root, "merge-base", commit, head)
                if ok:
                    base, diff_from = name, merge_base.strip()
                    break
            if diff_from and diff_from != head:
                mode = "branch"
            elif diff_from:
                notes.append("no commits beyond %s; uncommitted changes only" % base)
            else:
                diff_from = head
                notes.append("no main, master or origin/HEAD to compare with; fell back to git diff HEAD")
        records = parse_patch(git_diff(root, diff_from, overrides, not_checked))
        if not records and not untracked:
            if base is None:
                mode = "files"
                notes.append("no changes; fell back to all tracked files")
                _, tracked, _ = git(root, "ls-files", "-z")
                untracked = split_z(tracked)
            else:
                notes.append("no changes found")

    for path in untracked:
        full = root / path
        if os.path.islink(str(full)) or full.is_file():
            records.append(new_file_record(str(full), path, not_checked))
    for item in records:
        full = root / item["path"]
        if not item["content"] and not item["binary"] and full.is_file() and not full.is_symlink():
            try:
                item["content"] = read_text(str(full))[0]
            except OSError:
                pass
    return base, head, mode, "; ".join(notes), records


# ---------- join rules ----------

DOC_LANGS = {"markdown", "text"}

UI_PATH = re.compile(r"\.(html?|css|scss|less|jsx|tsx|vue|svelte|astro|xaml|ejs|erb|hbs|handlebars|njk|jinja2?|j2|"
                     r"twig|pug|cshtml|razor|liquid|mustache)$|(^|/)res/layout[^/]*/[^/]+\.xml$", re.I)
UI_CODE = {
    "javascript": r"\bdocument\.|\bwindow\.|querySelector|innerHTML|addEventListener|getElementById|react-native",
    "typescript": r"\bdocument\.|\bwindow\.|querySelector|innerHTML|addEventListener|getElementById|react-native",
    "swift": r"import (SwiftUI|UIKit|AppKit)",
    "kotlin": r"@Composable|import android\.(view|widget)",
    "dart": r"package:flutter/",
}

DATA_PATH = re.compile(
    r"(^|/)(migrations?|migrate|alembic|models|entities|k8s|kubernetes|helm|terraform|deploy|deployment|"
    r"\.github/workflows|\.circleci)/"
    r"|(^|/)(Dockerfile[^/]*|[^/]*\.dockerfile|(docker-)?compose[^/]*\.ya?ml|\.gitlab-ci\.yml|azure-pipelines\.yml|"
    r"Jenkinsfile|Procfile|serverless\.yml|fly\.toml|vercel\.json|netlify\.toml|\.env[^/]*|config\.[^/]+|"
    r"settings\.[^/]+|appsettings[^/]*\.json|schema\.[^/]+|models\.py|"
    r"[^/]*(deploy|cron|backup)[^/]*\.(sh|ps1|py|js|ts|ya?ml))$"
    r"|\.(sql|tf|tfvars|prisma|env|ini)$", re.I)
DATA_CODE = re.compile(
    r"os\.environ|getenv\(|os\.Getenv|process\.env|import\.meta\.env|GetEnvironmentVariable|System\.getenv|ENV\[|"
    r"env::var|models\.Model\b|\bdb\.Column\(|@Entity\b|mongoose\.Schema|sequelize\.define")

LOOP = re.compile(r"\bfor\b|\bforeach\b|\bwhile\b|\.(map|forEach)\s*\(")
QUERY = re.compile(
    r"\.(query|execute|executemany|find|find_one|findOne|findMany|findUnique|findById|findAll|filter_by|"
    r"fetchone|fetchall|aggregate)\s*\(|\b(query|execute|fetch)\s*\(|\.objects\.|\bSELECT\b.+\bFROM\b|"
    r"\brequests\.|\baxios\b|\.ToListAsync\s*\(|\bQuery(\w*Async)?\s*[<(]")
NETWORK = re.compile(r"\brequests\.|\bfetch\s*\(|\baxios\b")
BACKGROUND = re.compile(r"(?i:cache|queue)|(?<![A-Za-z])(?i:cron)|Cron")
REQUEST_PATH = re.compile(r"(^|/)(routes?|api|controllers?|handlers?|views|endpoints|server|pages)(/|\.)"
                          r"|(^|/)(app|main|index)\.[^/]+$", re.I)
ROUTE_CODE = re.compile(r"@(app|router|bp)\.|\b(app|router)\.(get|post|put|patch|delete)\s*\(|"
                        r"\[Http(Get|Post|Put|Delete)|@(Get|Post|Put|Delete)(Mapping)?\b")

# Long terms match anywhere ("useremail", "is_refundable"); short ones only at the start of a word,
# so "className", "syntax" and "private" don't match.
PERSONAL_ANY = re.compile(r"email|phone|birth|address|consent|cookie|analytics|refund|cancel|track|interest|"
                          r"cpf|cnpj|irpf", re.I)
PERSONAL_PREFIXES = ("ssn", "tax", "vat", "inss")
# Look-alikes that are not about people or law.
NOT_PERSONAL = re.compile(r"addressof\b|email[_-]?template|cancel(animationframe|idlecallback|(lation)?_?token)|"
                          r"backtrack|microphone|headphone|taxonom", re.I)
# Splits camelCase, snake_case and kebab-case identifiers into words ("SSNs" stays whole).
WORDS = re.compile(r"[A-Z]+s(?![a-z])|[A-Z]+(?![a-z])|[A-Z]?[a-z]+")
NOT_CODE = re.compile(
    r"(^|/)(\.gitignore|\.gitattributes|\.dockerignore|\.npmignore|\.editorconfig|LICENSE(\.(md|txt))?|NOTICE|go\.sum)$"
    r"|(\.lock|-lock\.(json|yaml))$|\.(svg|png|jpe?g|gif|webp|ico|pdf|woff2?|ttf|zip)$", re.I)


def personal(text):
    text = NOT_PERSONAL.sub(" ", text)
    if PERSONAL_ANY.search(text):
        return True
    words = (word.lower() for word in WORDS.findall(text))
    return any(word in ("ip", "ips") or word.startswith(PERSONAL_PREFIXES) for word in words)


def is_code(item):
    return item["lang"] not in DOC_LANGS and not NOT_CODE.search(item["path"])


def body(item):
    return "\n".join(item["content"] or [text for _, text in item["added_lines"]])


def ui_rule(item):
    if UI_PATH.search(item["path"]):
        return "front-end file"
    pattern = UI_CODE.get(item["lang"])
    if pattern and re.search(pattern, body(item)):
        return "UI code"
    return None


def data_rule(item):
    if item["lang"] not in DOC_LANGS and DATA_PATH.search(item["path"]):
        return "schema, deploy or config file"
    if is_code(item) and any(DATA_CODE.search(text) for _, text in item["added_lines"]):
        return "reads a setting or defines a model"
    return None


def indent(line):
    return len(line) - len(line.lstrip())


def in_loop(lines, index):
    level = indent(lines[index])
    for line in reversed(lines[:index]):
        if line.strip() and indent(line) < level:
            if line.strip() == "{":
                continue
            if LOOP.search(line):
                return True
            level = indent(line)
    return False


def performance_rule(item):
    if not is_code(item) or item["lang"] == "json":
        return None
    lines = item["content"]
    request_path = bool(REQUEST_PATH.search(item["path"]) or ROUTE_CODE.search(body(item)))
    for number, text in item["added_lines"]:
        if QUERY.search(text) and (LOOP.search(text)
                                   or (0 < number <= len(lines) and in_loop(lines, number - 1))):
            return "query or call inside a loop"
        if BACKGROUND.search(text):
            return "cache, queue or cron"
        if request_path and NETWORK.search(text):
            return "network call on a request path"
    return None


def privacy_rule(item):
    if not is_code(item):
        return None
    for _, text in item["added_lines"]:
        if personal(text):
            return "personal data or legal rule in added lines"
    return None


# role -> rule(item) returning why the file matters to that reviewer, or None
FILE_RULES = {
    "ui": ui_rule,
    "performance": performance_rule,
    "data_deploy": data_rule,
    "privacy_law": privacy_rule,
}


def join_reviewers(records, changed_lines):
    """Return ({role: {join, why}}, {role: records for its slice})."""
    joins, matched = {}, {}
    for role, rule in FILE_RULES.items():
        hits = [(item, rule(item)) for item in records]
        hits = [(item, why) for item, why in hits if why]
        matched[role] = [item for item, _ in hits]
        why = "; ".join("%s: %s" % (item["path"], reason) for item, reason in hits[:3])
        if len(hits) > 3:
            why += "; %d more" % (len(hits) - 3)
        joins[role] = {"join": bool(hits), "why": why or "nothing in scope matches"}
    skipped = [item["skipped"] for item in records if item["skipped"]]
    large = changed_lines > STRUCTURE_LINES or bool(skipped)
    matched["structure"] = records if large else []
    why = "%d changed lines (joins above %d)" % (changed_lines, STRUCTURE_LINES)
    joins["structure"] = {"join": large, "why": "; ".join(skipped[:3]) or why}
    return joins, matched


# ---------- profile and output ----------

def hint_profile(text):
    text = (text or "").lower().strip()
    if text == "max" or re.search(r"max review|at max|best models", text):
        return "max"
    if text == "economy" or re.search(r"cheap review|cheapest models", text):
        return "economy"
    return "balanced" if text == "balanced" else None


def find_profile(root, hint):
    if hint_profile(hint):
        return {"name": hint_profile(hint), "source": "user"}
    candidates = []
    if root:
        candidates += [(root / name, name) for name in ("AGENTS.md", "CLAUDE.md")]
    for name in (".config/opencode/AGENTS.md", ".claude/CLAUDE.md", ".github/copilot-instructions.md"):
        candidates.append((Path.home() / name, "~/" + name))
    for path, source in candidates:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        match = re.search(r"code-review-team profile:\s*(economy|balanced|max)\b", text)
        if match:
            return {"name": match.group(1), "source": source}
    return {"name": "balanced", "source": "default"}


def run_folder(target, name):
    cache = Path(os.environ.get("CRT_CACHE_DIR") or os.path.expanduser(CACHE_ROOT)).resolve()
    digest = hashlib.sha1(str(target).encode("utf-8", "surrogateescape")).hexdigest()[:8]
    stamp = "run-" + time.strftime("%Y%m%d-%H%M%S")
    parent = cache / ("%s-%s" % (name or "root", digest))
    parent.mkdir(parents=True, exist_ok=True)
    number = 1
    while True:
        folder = parent / (stamp if number == 1 else "%s-%d" % (stamp, number))
        try:
            folder.mkdir()
            return folder
        except FileExistsError:
            number += 1


def write_patch(folder, name, records):
    text = "".join(item["patch"] if item["patch"].endswith("\n") else item["patch"] + "\n"
                   for item in records if not item["binary"])
    (folder / name).write_bytes(text.encode("utf-8"))


def prepare(args):
    not_checked = []
    root = Path(args.repo).resolve() if args.repo else None
    base = head = None
    note = ""

    if args.paste:
        snippet = Path(args.paste).resolve()
        records = [new_file_record(str(snippet), snippet.name, not_checked)]
        mode = "paste"
        target, name = (root, root.name) if root else (snippet, snippet.stem)
    else:
        top = next((p for p in [root] + list(root.parents)
                    if (p / ".git" / "HEAD").is_file() or (p / ".git").is_file()), None)
        ok, overrides, problem, ignored_worktree = False, None, "not a git repository", ""
        if top:
            root = top
            ok, git_dir, err = git(root, "rev-parse", "--absolute-git-dir")
            if ok:
                configured = git(root, "config", "--get", "core.worktree")[1].strip()
                if configured and (Path(git_dir.strip()) / configured).resolve() != root:
                    ignored_worktree = "core.worktree in the repo config was ignored"
                overrides = filter_overrides(root)
                problem = "the repo's git filter settings can't be switched off safely"
            else:
                problem = "git can't read this repository"
                not_checked.append("git unavailable: " + err.strip()[:200])
        if overrides is not None:
            base, head, mode, note, records = git_scope(root, args.base, args.since, overrides, not_checked)
        else:
            mode, note = "files", problem + "; reviewing all files"
            if ok:  # listing runs no filters, and keeps ignored files (secrets) out
                not_checked.append("git diff not run: " + problem)
                paths = split_z(git(root, "ls-files", "-z", "-co", "--exclude-standard")[1])
                paths = [p for p in sorted(set(paths)) if (root / p).is_symlink() or (root / p).is_file()]
            else:
                paths = walk_files(root, not_checked)
            records = [new_file_record(str(root / p), p, not_checked) for p in paths]
        note = "; ".join(part for part in (note, ignored_worktree) if part)
        target, name = root, root.name

    records.sort(key=lambda item: item["path"])
    files = [{"path": r["path"], "lang": r["lang"],
              "added": 0 if r["binary"] else len(r["added_lines"]) + r["skipped_lines"],
              "removed": r["removed"], "binary": r["binary"]} for r in records]
    changed_lines = sum(f["added"] + f["removed"] for f in files)
    joins, matched = join_reviewers([r for r in records if not r["binary"]], changed_lines)

    folder = run_folder(target, name)
    write_patch(folder, "diff-full.patch", records)
    slices = {role: "diff-full.patch" for role in ALWAYS}
    for role, items in matched.items():
        if items:
            slices[role] = "diff-%s.patch" % role
            write_patch(folder, slices[role], items)

    result = {
        "scope": {"base": base, "head": head, "mode": mode, "note": note, "files": files,
                  "changed_lines": changed_lines},
        "small_change": changed_lines <= SMALL_CHANGE_LINES and not any(r["skipped"] for r in records),
        "joins": joins,
        "slices": slices,
        "profile": find_profile(root, args.profile_hint),
        "helpers": {},
        "graph": {"graphify": None, "understand": None},
        "tools": [],
        "suspects": [],
        "not_checked": not_checked,
    }
    output = folder / "prep.json"
    output.write_text(json.dumps(result, indent=1), encoding="utf-8")
    return output


def main():
    parser = argparse.ArgumentParser(description="Scope, reviewer joins and diff slices, without a model.")
    parser.add_argument("--repo")
    parser.add_argument("--base")
    parser.add_argument("--since")
    parser.add_argument("--paste")
    parser.add_argument("--profile-hint")
    parser.add_argument("--own-repo", action="store_true", help="accepted; no effect yet")
    args = parser.parse_args()
    if args.repo and not os.path.isdir(args.repo):
        parser.error("repo not found: " + args.repo)
    if args.paste and not os.path.isfile(args.paste):
        parser.error("paste file not found: " + args.paste)
    if not args.repo and not args.paste:
        parser.error("--repo or --paste is required")
    output = prepare(args)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
