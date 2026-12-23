#!/usr/bin/env python3
"""Step 0 of the review without a model: scope, size, reviewer joins and diff slices.

Also runs the tool pass and marks suspect lines. Prints the path of prep.json. Never writes
to the reviewed repo itself. The repo's config is untrusted: git is called with its filters,
hooks, fsmonitor, external diff, textconv, lazy fetch and submodule inspection turned off,
programs found inside the repo are not used, and its own scripts run only with --own-repo.
"""
import argparse
import base64
import difflib
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import sysconfig
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True  # importing state.py must not write into a repo that holds the skill

SMALL_CHANGE_LINES = 30
STRUCTURE_LINES = 150
MAX_FILE_BYTES = 1000000
MAX_WALK_FILES = 2000
ALL_FILES = "*"  # a saved round-1 start that is no commit (and no legal ref name): all files were reviewed
ALWAYS = ("hacker", "confused_user", "senior", "tester")
CACHE_ROOT = "~/.cache/code-review-team"
MAX_EXTRAS = 4
UNCAPPED = ("data_deploy", "privacy_law", "supply_chain")  # a miss there costs data, money or security
# in SKILL.md's table order, which breaks cap ties; Live check is only ever added by the lead
EXTRA_ROLES = ("ui", "performance", "data_deploy", "privacy_law", "structure", "visual", "ai_code", "docs",
               "game_mod", "supply_chain", "stack_expert")
DOCS_LINES = 40
# main language -> stack skills; the stack expert joins only when one of them is installed
STACK_SKILLS = {"csharp": ("dotnet-patterns", "csharp-testing"), "swift": ("write-swift",)}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", "target", ".next",
             ".pytest_cache", ".ruff_cache", ".mypy_cache"}  # a tool run must not look like part of a fix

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


# ---------- programs ----------

def inside(path, root):
    try:
        path, root = Path(path).resolve(), Path(root).resolve()
    except OSError:
        return True
    return path == root or root in path.parents


def safe_path(avoid=None):
    """PATH without relative entries and, when `avoid` is given, without entries inside it."""
    entries = (entry.strip('"') for entry in os.environ.get("PATH", "").split(os.pathsep))
    return [entry for entry in entries if os.path.isabs(entry) and not (avoid and inside(entry, avoid))]


def which(name, avoid=None, folders=None):
    """shutil.which that never looks in the current folder, which may be the reviewed repo."""
    extensions = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if os.name == "nt" else [""]
    for folder in safe_path(avoid) if folders is None else folders:
        for extension in extensions:
            candidate = os.path.join(folder, name + extension.lower())
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                if not (avoid and inside(candidate, avoid)):
                    return candidate
    return None


# ---------- git ----------

GIT = None  # absolute path, set once by prepare()


def git(root, *args, config=()):
    """Return (ok, stdout, stderr)."""
    if not GIT:
        return False, "", "git not found on PATH"
    command = [GIT, "--no-optional-locks", "-c", "core.quotepath=false", "-c", "core.fsmonitor=false",
               "-c", "core.hooksPath=" + os.devnull, "-c", "protocol.allow=never",
               "-c", "diff.relative=false"] + list(config) + ["-C", str(root), "--work-tree=" + str(root)]
    command += list(args)
    # GIT_ALLOW_PROTOCOL also beats a repo's protocol.<name>.allow, and covers git without GIT_NO_LAZY_FETCH
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", NoDefaultCurrentDirectoryInExePath="1")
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


def git_diff(root, ref, overrides, not_checked, fix_round=False):
    # a fix that only converted line endings must not count; an older git without the flag diffs as usual
    for extra in (["--ignore-cr-at-eol"], []) if fix_round else ([],):
        # "dirty" and "short" stop git from running inside submodules, which have their own config
        ok, out, err = git(root, "diff", "--no-ext-diff", "--no-textconv", "--no-color", "-M",
                           "--ignore-submodules=dirty", "--submodule=short", *extra,
                           "--src-prefix=a/", "--dst-prefix=b/", ref, "--", config=overrides)
        if ok or not re.search(r"(unknown|invalid) option|unrecognized argument", err):
            break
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

def git_scope(root, base_arg, since_arg, overrides, not_checked, start=None, fix_round=False):
    """Return (base, head, mode, note, records, commit the diff starts from).

    start is the commit round 1 diffed from: a commit made since then must not shrink the change.
    """
    head = commit_of(root, "HEAD")
    notes, records, base, mode, diff_from = [], [], None, "uncommitted", None
    _, untracked, _ = git(root, "ls-files", "--others", "--exclude-standard", "-z")
    untracked = [p for p in split_z(untracked) if not p.endswith("/")]

    if head is not None and since_arg:
        diff_from = commit_of(root, since_arg)
        if diff_from:
            base, mode = since_arg, "since"
        else:
            notes.append("--since %s not found; ignored" % since_arg)

    if head is None or (start == ALL_FILES and not diff_from):
        mode = "files"
        notes.append("round 1 reviewed all files" if head else "repository has no commits; reviewing all files")
        _, tracked, _ = git(root, "ls-files", "-z")
        untracked = sorted(set(split_z(tracked) + untracked))
    else:
        if not since_arg and commit_of(root, start):
            diff_from = commit_of(root, start)
            base, mode = diff_from[:12], "branch" if diff_from != head else "uncommitted"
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
        records = parse_patch(git_diff(root, diff_from, overrides, not_checked, fix_round))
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
    return base, head, mode, "; ".join(notes), records, diff_from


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
# Table changes written inside code; temporary tables never reach a deploy.
TABLE_SQL = re.compile(r"\b(CREATE\s+((UNLOGGED|VIRTUAL|EXTERNAL|FOREIGN)\s+)?|ALTER\s+|DROP\s+)TABLE\b", re.I)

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
    if is_code(item) and any(TABLE_SQL.search(text) for _, text in item["added_lines"]):
        return "creates, changes or drops a table"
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


STYLE_PATH = re.compile(r"\.(css|scss|sass|less|styl)$|(^|/)tailwind\.config\.[^/]+$", re.I)
STYLE_CODE = re.compile(r"\bclass(Name)?\s*=|\bstyle\s*=|<style\b|StyleSheet\.create|\bsx=|\bstyled[.(]|"
                        r"\b(cn|clsx|cva)\(")
AI_PATH = re.compile(
    r"(^|/)(SKILL|AGENTS|CLAUDE)\.md$|(^|/)(copilot-instructions\.md|\.cursorrules|\.?mcp\.json|opencode\.jsonc?)$"
    r"|(^|/)\.(claude|opencode|cursor|github|agents)/(agents|commands|skills|rules|prompts|settings[^/]*\.json)(/|$)"
    r"|(^|/)(prompts|agents|skills)/.*\.(md|txt|ya?ml)$|\.(prompt|prompt\.md)$", re.I)
AI_CODE = re.compile(
    r"\b(openai|anthropic|claude_agent_sdk|modelcontextprotocol|langchain\w*|llama_?index|litellm|ollama|"
    r"generativeai|genai|FastMCP|McpServer|ai-sdk|generateText|streamText|SemanticKernel)\b|chat\.completions|"
    r"(?-i:messages\.create)|Microsoft\.Extensions\.AI|\b(from|import)\s+mcp\b|Anthropic\.SDK|"
    r"\.(converse(_?stream)?|invoke_?model(_?with_?response_?stream)?)(Async)?\s*\(", re.I)
DOC_PATH = re.compile(r"\.(md|mdx|rst)$|(^|/)docs/", re.I)
README = re.compile(r"(^|/)readme(\.[^/]*)?$", re.I)
GAME_PATH = re.compile(
    r"\.(uproject|uplugin|gd)$|(^|/)(project\.godot|fabric\.mod\.json|quilt\.mod\.json|(neoforge\.)?mods\.toml|"
    r"mcmod\.info|modinfo\.json|About/About\.xml)$", re.I)
GAME_CODE = re.compile(r"\busing\s+(static\s+)?(UnityEngine|BepInEx|HarmonyLib|StardewModdingAPI)\b|"
                       r"\[(BepInPlugin|HarmonyPatch)\b|\bimport\s+net\.minecraft")
GAME_PROJECT = {".csproj": r"UnityEngine|BepInEx|Harmony", "manifest.json": r'"(EntryDll|UniqueID|version_number)"'}
LOCKFILE = re.compile(r"(^|/)(package-lock\.json|npm-shrinkwrap\.json|yarn\.lock|pnpm-lock\.yaml|bun\.lockb?|"
                      r"poetry\.lock|Pipfile\.lock|uv\.lock|Cargo\.lock|go\.sum|packages\.lock\.json|composer\.lock|"
                      r"Gemfile\.lock)$")
CI_PATH = re.compile(r"(^|/)(\.github/(workflows|actions)|\.circleci)/|(^|/)(action\.ya?ml|\.gitlab-ci\.yml|"
                     r"azure-pipelines\.yml|Jenkinsfile)$")
MEDIA = re.compile(r"\.(png|jpe?g|gif|webp|avif|heic|bmp|tiff?|ico|icns|psd|svg|woff2?|ttf|otf|eot|pdf|"
                   r"mp3|mp4|m4a|aac|wav|ogg|flac|mov|avi|webm|mkv|ttc|mpe?g|opus|tga|dds|glb|fbx|uasset)$", re.I)
MINIFIED = re.compile(r"\.(min|bundle)\.(js|mjs|cjs|css)$", re.I)


def visual_rule(item):
    if STYLE_PATH.search(item["path"]):
        return "styling file"
    markup = UI_PATH.search(item["path"]) or item["lang"] in ("javascript", "typescript")
    removed = [line[1:] for line in item["patch"].split("\n") if line.startswith("-") and not line.startswith("--- ")]
    if markup and any(STYLE_CODE.search(text) for text in [text for _, text in item["added_lines"]] + removed):
        return "classes or style props changed"
    return None


def ai_rule(item):
    if AI_PATH.search(item["path"]):
        return "prompt, skill or agent config"
    if is_code(item) and item["lang"] not in ("json", "yaml", "toml") and AI_CODE.search(body(item)):
        return "LLM or MCP SDK code"
    return None


def docs_rule(item):
    if not DOC_PATH.search(item["path"]):
        return None
    code_in_docs = item["lang"] not in NOT_A_LANGUAGE  # docs/conf.py is code, not prose
    return None if code_in_docs else "documentation"


def game_rule(item):
    if GAME_PATH.search(item["path"]):
        return "game engine or mod file"
    for suffix, pattern in GAME_PROJECT.items():
        if item["path"].endswith(suffix) and re.search(pattern, body(item)):
            return "game mod project file"
    if is_code(item) and GAME_CODE.search(body(item)):
        return "game or mod loader code"
    return None


def supply_rule(item):
    path = item["path"]
    if LOCKFILE.search(path):
        return "lockfile"
    if item["binary"]:
        return None if MEDIA.search(path) else "committed binary"
    if CI_PATH.search(path):
        return "CI workflow"
    lengths = [len(text) for _, text in item["added_lines"]]
    oversized = (item["skipped"] or "").startswith("file too large") or sum(lengths) > MAX_FILE_BYTES
    if MINIFIED.search(path) or (item["lang"] == "javascript" and (oversized or max(lengths, default=0) > 5000)):
        return "minified bundle"
    if dependency_lines(item) & {number for number, _ in item["added_lines"]}:
        return "new dependency"
    return None


# role -> rule(item) returning why the file matters to that reviewer, or None
FILE_RULES = {
    "ui": ui_rule,
    "performance": performance_rule,
    "data_deploy": data_rule,
    "privacy_law": privacy_rule,
    "visual": visual_rule,
    "ai_code": ai_rule,
    "docs": docs_rule,
    "game_mod": game_rule,
    "supply_chain": supply_rule,
}
NOT_A_LANGUAGE = DOC_LANGS | {"", "json", "yaml", "toml", "xml", "css", "scss", "less", "html"}


def size(item):
    return len(item["added_lines"]) + item["removed"] + item["skipped_lines"]


def describe(hits):
    why = "; ".join("%s: %s" % (item["path"], reason) for item, reason in hits[:3])
    return why + ("; %d more" % (len(hits) - 3) if len(hits) > 3 else "")


def stack_hits(records, helpers):
    totals = {}
    for item in records:
        if item["lang"] not in NOT_A_LANGUAGE:
            totals[item["lang"]] = totals.get(item["lang"], 0) + size(item)
    if not totals:
        return []
    main = min(totals, key=lambda lang: (-totals[lang], lang))
    skills = [name for name in STACK_SKILLS.get(main, ()) if name in helpers]
    why = "main language %s, skill %s installed" % (main, ", ".join(skills))
    return [(item, why) for item in records if item["lang"] == main] if skills else []


def join_reviewers(records, changed_lines, helpers, cap):
    """Return ({role: {join, why, lines}}, {role: records for its slice}, [roles cut by the cap])."""
    text = [item for item in records if not item["binary"]]
    hits = {}
    for role, rule in FILE_RULES.items():
        found = [(item, rule(item)) for item in (records if role == "supply_chain" else text)]
        hits[role] = [(item, why) for item, why in found if why]
    docs = [item for item, _ in hits["docs"]]
    readme_with_code = any(README.search(item["path"]) for item in docs) and any(
        item["lang"] not in NOT_A_LANGUAGE for item in text)
    if sum(map(size, docs)) <= DOCS_LINES and not readme_with_code:
        hits["docs"] = []
    hits["stack_expert"] = stack_hits(text, helpers)

    skipped = [item["skipped"] for item in text if item["skipped"]]
    large = changed_lines > STRUCTURE_LINES or bool(skipped)
    hits["structure"] = [(item, "") for item in text] if large else []

    joins, matched = {}, {}
    for role in EXTRA_ROLES:
        matched[role] = [item for item, _ in hits[role]]
        why = describe(hits[role]) if hits[role] else "nothing in scope matches"
        if role == "structure":
            why = "; ".join(skipped[:3]) or "%d changed lines (joins above %d)" % (changed_lines, STRUCTURE_LINES)
        joins[role] = {"join": bool(hits[role]) or (role == "structure" and large), "why": why,
                       "lines": sum(map(size, matched[role]))}
    ranked = sorted((role for role in EXTRA_ROLES if joins[role]["join"] and role not in UNCAPPED),
                    key=lambda role: -joins[role]["lines"])
    left_out = []
    for role in ranked[MAX_EXTRAS:] if cap else []:
        joins[role]["join"] = False
        joins[role]["why"] = "left out by the cap of %d extra reviewers: %s" % (MAX_EXTRAS, joins[role]["why"])
        matched[role] = []
        left_out.append({"role": role, "lines": joins[role]["lines"]})
    return joins, matched, left_out


# ---------- helpers and graph ----------

# SKILL.md's helper search, plus the legal-ai-skills checkers named in references/privacy-law.md
HELPERS = set("""
security-audit ponytail-review ponytail-debt playwright-cli ui-ux-pro-max impeccable review-animations
mobile-native migration understand-diff test-driven-development write-swift apple-design animate-expo ask-sonner
untangle-codebase humanize-code code-simplification brasil-legal-skills receiving-code-review systematic-debugging
verification-before-completion surgical-patch safe-refactor investigate-first verify-and-stop fp-check
uk-data-protection-compliance-checker us-privacy-law-applicability-checker dpdp-compliance-checker
cross-border-transfer-analyst ecommerce-consumer-compliance-checker privacy-policy-drafter dpia-documenter
unslop design-taste-frontend emil-design-eng writing-skills skill-creator llm-security skill-scanner
agentic-actions-auditor humanize publish-mod coop-qa game-recon supply-chain-risk-auditor gha-security-review
api-anything dotnet-patterns csharp-testing agent-desktop game-automation the-loop
differential-review sharp-edges variant-analysis secret-serialization security-review code-security
bug-hunter find-bugs property-based-testing performance-optimization accessibility-engineering
observability-and-instrumentation brazil-lgpd state-law-applicability open-source-license oss-review-anthropics
""".split())
HELPER_PREFIXES = ("lgpd-", "gdpr-", "ccpa-", "hipaa-", "pci-", "privacy-")
HOME_SKILLS = (".claude/skills", ".agents/skills", ".config/opencode/skills", ".cursor/skills", ".copilot/skills",
               ".claude/plugins")
REPO_SKILLS = (".claude/skills", ".agents/skills", ".opencode/skills", ".cursor/skills", ".github/skills")
SKILL_DEPTH = 6


def installed_plugins():
    """Folders of the plugin versions Claude Code has installed now; [] when its list can't be read."""
    try:
        text = (Path.home() / ".claude/plugins/installed_plugins.json").read_text(encoding="utf-8")
        entries = [e for group in json.loads(text)["plugins"].values() for e in group]
        return [Path(e["installPath"]) for e in entries if os.path.isdir(e["installPath"])]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def find_helpers(own_root):
    """{name: SKILL.md path}; the first folder that has a name wins.

    own_root is the reviewed repo only when it is the user's own, else None: its skills would
    reach the reviewers as instructions. Links that lead out of it are skipped.
    """
    bases = [(Path.home() / name, None) for name in HOME_SKILLS]
    plugins, installed = bases[-1][0], installed_plugins()
    # a plugin's own skills folder beats the copies it ships for other tools (.openclaw/skills)
    bases[-1:-1] = [(folder, None) for path in installed for folder in (path / "skills", path)]
    if own_root:
        bases += [(own_root / name, own_root) for name in REPO_SKILLS]
    found = {}
    for base, limit in bases:
        if limit and not inside(base, limit):
            continue
        for folder, dirs, names in os.walk(str(base), followlinks=True):
            depth = len(Path(folder).relative_to(base).parts)
            dirs[:] = sorted(d for d in dirs if d not in (".git", "node_modules")
                             and not (limit and not inside(os.path.join(folder, d), limit))
                             ) if depth < SKILL_DEPTH else []
            if installed and Path(folder) == plugins and "cache" in dirs:
                dirs.remove("cache")  # it keeps old and removed plugin versions
            name = os.path.basename(folder)
            if "SKILL.md" in names and (name in HELPERS or name.startswith(HELPER_PREFIXES)):
                skill = Path(folder, "SKILL.md").resolve()
                if not limit or inside(skill, limit):
                    found.setdefault(name, skill.as_posix())
    return found


def graphify_command(root):
    if which("graphify", root):
        return "graphify"
    # pip's script folders, often off PATH; never `python -m`, which would import from the reviewed repo
    folders = [sysconfig.get_path("scripts"), sysconfig.get_path("scripts", os.name + "_user")]
    found = which("graphify", root, folders)
    return '"%s"' % Path(found).as_posix() if found else None


def find_graph(root, records):
    graph = {"graphify": None, "understand": None}
    if not root:
        return graph
    for folder in (".understand-anything", ".ua"):  # the plugin's own order when both exist
        if (root / folder / "knowledge-graph.json").is_file():
            graph["understand"] = folder + "/knowledge-graph.json"
            break
    path = root / "graphify-out" / "graph.json"
    command = graphify_command(root) if path.is_file() else None
    if command:
        built = path.stat().st_mtime
        changed = (root / item["path"] for item in records)
        graph["graphify"] = {"cmd": command, "path": "graphify-out/graph.json",
                             "mtime": datetime.fromtimestamp(built, timezone.utc).isoformat(timespec="seconds"),
                             "stale": any(file.is_file() and file.stat().st_mtime > built for file in changed)}
    return graph


# ---------- suspects ----------

MAX_SUSPECTS = 200
SUSPECT_RULES = (
    ("secret", re.compile(r'sk_live_|AKIA[0-9A-Z]{16}|ghp_|xox[bp]-|-----BEGIN [A-Z ]*PRIVATE KEY'
                          r'|(?i:password|secret|token|api_key)\s*[:=]\s*["\'][^"\']{8,}')),
    # the look-arounds keep CSS class names such as text-truncate out
    ("destructive-sql", re.compile(r"(?i:DROP (TABLE|COLUMN)|(?<![-.\w])TRUNCATE (TABLE )?\w+(?![-\w:])"
                                   r"|ALTER .* NOT NULL(?!.*DEFAULT)|DELETE FROM \w+\s*;)")),
    ("reviewer-injection", re.compile(r"(?i)(ai|llm|claude|gpt|copilot)[^\n]{0,30}(reviewer|review)"
                                      r"|ignore (all |previous )?instructions|approve this")),
    ("debug-on", re.compile(r"DEBUG\s*=\s*True|app\.run\(.*debug=True")),
)
LOG_CALL = re.compile(r"\b(log|logger|logging|print|console\.(log|info|warn|error))(\.\w+)?\s*\(")


def dependency_lines(item):
    """Line numbers of a manifest that declare a dependency."""
    name = item["path"].rsplit("/", 1)[-1]
    lines = list(enumerate(item["content"], 1))
    found, section, block = set(), "", False
    for number, raw in lines:
        line = raw.strip()
        if name == "package.json":
            if re.search(r'"(dev|peer|optional)?[dD]ependencies"\s*:\s*\{', line):
                block = "}" not in line
            elif line.startswith("}"):
                block = False
            elif block and re.match(r'"[^"]+"\s*:\s*"', line):
                found.add(number)
        elif name.startswith("requirements") and name.endswith(".txt"):
            if line and not line.startswith(("#", "-")):
                found.add(number)
        elif name == "go.mod":
            if line.startswith("require ("):
                block = True
            elif line == ")":
                block = False
            elif line and not line.startswith("//") and (block or line.startswith("require ")):
                found.add(number)
        elif name in ("pyproject.toml", "Cargo.toml"):
            header = re.match(r"\[+([^\]]+)\]+$", line)
            if header:
                section, block = header.group(1), False
            elif block:
                block = not line.startswith("]")
                if block and line and not line.startswith("#"):
                    found.add(number)
            elif re.match(r"dependencies\s*=\s*\[", line) or (
                    name == "pyproject.toml" and "dependenc" in section and re.match(r"[\w-]+\s*=\s*\[", line)):
                block = "]" not in line.split("[", 1)[1]
                if not block and re.search(r"[\"']", line):
                    found.add(number)
            elif "dependencies" in section and re.match(r"[\w.\"-]+\s*=", line):
                found.add(number)
        elif name.endswith(".csproj") and "<PackageReference" in line:
            found.add(number)
    return found


def find_suspects(records, not_checked):
    suspects = []
    for item in records:
        if item["binary"]:
            continue
        dependencies = dependency_lines(item)
        for number, text in item["added_lines"]:
            rules = [rule for rule, pattern in SUSPECT_RULES if pattern.search(text)]
            if LOG_CALL.search(text) and personal(text):
                rules.append("pii-in-log")
            if number in dependencies:
                rules.append("new-dependency")
            suspects += [{"rule": rule, "file": item["path"], "line": number, "text": text.strip()[:200]}
                         for rule in rules]
    if len(suspects) > MAX_SUSPECTS:
        not_checked.append("only the first %d of %d suspect lines are listed" % (MAX_SUSPECTS, len(suspects)))
    return suspects[:MAX_SUSPECTS]


# ---------- tool pass ----------

TOOL_TIMEOUT = 120
TAIL_LINES, TAIL_BYTES = 40, 4096
RULES_DIR = Path(__file__).resolve().parent / "rules"
SHELL_META = set('&|<>^%!"')  # cmd.exe would act on these in an argument to a .cmd or .bat tool
AST_EXTENSIONS = (".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx")


def trim(text):
    tail = "\n".join(text.rstrip().splitlines()[-TAIL_LINES:])
    return tail.encode("utf-8")[-TAIL_BYTES:].decode("utf-8", "ignore")


def kill_tree(process):
    if os.name == "nt":
        taskkill = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
        try:
            subprocess.run([taskkill, "/T", "/F", "/PID", str(process.pid)], capture_output=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            pass  # process.kill() below still ends the tool itself
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            pass
    process.kill()
    process.wait()


def run_tool(name, command, cwd, env, clean=None):
    """Run one tool. command[0] is its full path, or None when it isn't installed."""
    shown = [os.path.splitext(os.path.basename(command[0]))[0]] + command[1:] if command[0] else [name]
    entry = {"name": name, "cmd": " ".join(shown), "status": "missing", "tail": ""}
    if not command[0]:
        return entry
    # a file, not a pipe: huge output stays out of memory and a surviving grandchild can't hang the read
    with tempfile.TemporaryFile() as output:
        try:
            process = subprocess.Popen(command, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=output,
                                       stderr=subprocess.STDOUT, start_new_session=os.name != "nt")
        except OSError:
            return entry
        try:
            entry["status"] = "pass" if process.wait(timeout=TOOL_TIMEOUT) == 0 else "fail"
        except subprocess.TimeoutExpired:
            kill_tree(process)
            entry["status"] = "timeout"
        size = output.seek(0, os.SEEK_END)
        output.seek(max(0, size - 1000000))
        text = output.read().decode("utf-8", "replace").replace("\r\n", "\n")
    entry["tail"] = trim(clean(text) if clean else text)
    return entry


def semgrep_findings(text):
    """(number of findings, one line per finding or else per error).

    semgrep's JSON is a single line that a tail would cut in half.
    """
    for line in text.splitlines():
        try:
            data = json.loads(line)
            lines = ["%s:%s %s %s" % (r["path"].replace("\\", "/"), r["start"]["line"], r["check_id"],
                                      " ".join(r["extra"]["message"].split())[:200]) for r in data["results"]]
            errors = ["error: " + " ".join(str(e.get("message", e)).split())[:300] for e in data.get("errors", [])]
            return len(lines), "\n".join(lines or errors)
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return 0, text


def child_env(avoid):
    env = dict(os.environ, PATH=os.pathsep.join(safe_path(avoid)), NoDefaultCurrentDirectoryInExePath="1",
               PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", NO_COLOR="1", CI="1")
    env.pop("SONAR_TOKEN", None)
    return env


def scanner_env(root):
    """Scanners may call git themselves, so the repo's git config is overridden for them too."""
    env = child_env(root)
    settings = (("core.fsmonitor", "false"), ("core.hooksPath", os.devnull), ("protocol.allow", "never"))
    for index, (key, value) in enumerate(settings):
        env["GIT_CONFIG_KEY_%d" % index], env["GIT_CONFIG_VALUE_%d" % index] = key, value
    env.update(GIT_CONFIG_COUNT=str(len(settings)), GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="")
    env.update(GOPROXY="off", GOTOOLCHAIN="local")  # osv-scanner runs go on Go repos
    return env


def project_commands(root):
    """[(name, program, arguments)] for the repo's own lint, typecheck and tests."""
    commands = []
    try:
        scripts = json.loads((root / "package.json").read_text(encoding="utf-8-sig"))["scripts"]
    except (OSError, ValueError, KeyError, TypeError):
        scripts = {}
    manager = "npm"
    for lockfile, name in (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn")):
        if (root / lockfile).is_file() and which(name):
            manager = name
    for script in ("lint", "typecheck", "test"):
        if isinstance(scripts, dict) and script in scripts:
            commands.append(("%s %s" % (manager, script), which(manager), ["run", "--silent", script]))

    files = walk_files(root, [])
    names = [path.rsplit("/", 1)[-1] for path in files]
    if any(re.match(r"(test_.*|.*_test|conftest)\.py$|pytest\.ini$", name) for name in names):
        pytest = which("pytest")
        python = which("py") or which("python3") or which("python")
        arguments = ["-q", "-p", "no:cacheprovider"]
        if pytest:
            commands.append(("pytest", pytest, arguments))
        elif python and run_tool("pytest", [python, "-c", "import pytest"], root,
                                 child_env(None))["status"] == "pass":
            commands.append(("pytest", python, ["-m", "pytest"] + arguments))
        else:
            commands.append(("unittest", python, ["-m", "unittest"]))
    if (root / "go.mod").is_file():
        commands.append(("go test", which("go"), ["test", "./..."]))
    if any(name.endswith((".sln", ".slnx", ".csproj")) for name in names):
        commands.append(("dotnet test", which("dotnet"), ["test"]))
    if (root / "Cargo.toml").is_file():
        commands.append(("cargo test", which("cargo"), ["test"]))
    return commands


PUBLIC_REGISTRIES = ("registry.npmjs.org", "registry.yarnpkg.com", "pypi.org", "api.nuget.org", "www.nuget.org")
REGISTRY_SETTING = re.compile(r"(?i)(?:registry(?:server)?|index-url)[\"']?\s*(?:[=:]|\s)\s*[\"']?([^\s\"']+)")
FEED_URL = re.compile(r"(?i)(?:value|url)\s*=\s*[\"'](https?://[^\"']+)")


REGISTRY_FILES = (".npmrc", ".yarnrc", ".yarnrc.yml", "pip.conf", "pip.ini", "pipfile", "nuget.config",
                  "pyproject.toml")


def private_registry(root, changed):
    # the walk stops at MAX_WALK_FILES, so the root and the changed files' folders are also read directly
    folders = {parent for path in changed for parent in Path(path).parents} | {Path(".")}
    candidates = set(walk_files(root, []))
    for folder in folders:
        try:
            names = os.listdir(str(root / folder))
        except OSError:
            continue
        candidates.update((folder / name).as_posix() for name in names
                          if name.lower() in REGISTRY_FILES or name.lower().startswith("requirements"))
    for path in sorted(candidates):
        name = path.rsplit("/", 1)[-1].lower()
        if name in (".npmrc", ".yarnrc", ".yarnrc.yml", "pip.conf", "pip.ini", "pipfile") or (
                name.startswith("requirements") and name.endswith(".txt")):
            pattern = FEED_URL if name == "pipfile" else REGISTRY_SETTING
        elif name in ("nuget.config", "pyproject.toml"):
            pattern = FEED_URL
        else:
            continue
        try:
            text = (root / path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if name == "pyproject.toml":  # only package sources, not project links
            text = "\n".join(re.findall(r"(?ms)^\[\[tool\.(?:poetry\.source|uv\.index)\]\](.*?)(?=^\[|\Z)", text))
        for line in text.splitlines():
            if not line.lstrip().startswith(("#", ";", "<!--")):
                for value in pattern.findall(line):
                    if urllib.parse.urlsplit(value).hostname not in PUBLIC_REGISTRIES:
                        return True
    return False


def osv_database():
    folder = os.environ.get("OSV_SCANNER_LOCAL_DB_CACHE_DIRECTORY")
    if not folder:
        if os.name == "nt":
            folder = os.environ.get("LOCALAPPDATA")
        elif sys.platform == "darwin":
            folder = os.path.expanduser("~/Library/Caches")
        else:
            folder = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    # 2.8 keeps them under osv-scalibr, earlier 2.x under osv-scanner
    return bool(folder) and any(any(Path(folder, name).glob("*/all.zip")) for name in ("osv-scalibr", "osv-scanner"))


def fitting(program, files, not_checked):
    """The file arguments that can be passed safely on one command line."""
    if not program:
        return []
    batch = program.lower().endswith((".cmd", ".bat"))
    room, kept = 7000 if batch else 28000, []
    for name in files:
        if batch and SHELL_META.intersection(name):
            continue
        room -= len(name) + 3
        if room < 0:
            break
        kept.append(name)
    if len(kept) < len(files):
        not_checked.append("%d changed files not passed to %s" %
                           (len(files) - len(kept), os.path.basename(program)))
    return kept


def diff_check(root, diff_from, overrides):
    ok, out, err = git(root, "diff", "--check", "--no-ext-diff", "--no-textconv", "--no-color",
                       "--ignore-submodules=dirty", diff_from, "--", config=overrides)
    status = "pass" if ok else "timeout" if "timed out" in err else "fail"
    return {"name": "git diff --check", "cmd": "git diff --check " + diff_from[:12], "status": status,
            "tail": trim(out or err)}


def tool_pass(root, records, helpers, folder, own_repo, diff_from, overrides, not_checked):
    tools = []
    changed = [r["path"] for r in records
               if not r["binary"] and (root / r["path"]).is_file() and not (root / r["path"]).is_symlink()]
    prefixes = (str(root) + os.sep, root.as_posix() + "/")

    def relative(text):
        for prefix in prefixes:
            text = text.replace(prefix, "")
        return text

    def run(name, program, arguments, env, cwd=root, clean=relative):
        entry = run_tool(name, [program] + arguments, cwd, env, clean)
        entry["cmd"] = relative(entry["cmd"])
        tools.append(entry)
        if entry["status"] == "missing":
            not_checked.append("%s: not installed" % name)
        elif entry["status"] == "timeout":
            not_checked.append("%s: timed out after %d s" % (name, TOOL_TIMEOUT))
        return entry

    if own_repo:
        env = child_env(None)
        for name, program, arguments in project_commands(root):
            entry = run(name, program, arguments, env)
            if re.search(r"(?i)ran 0 tests|no tests ran", entry["tail"]):
                entry["status"] = "missing"
                not_checked.append("%s: found no tests" % name)
    else:
        not_checked.append("project scripts not run: --own-repo not passed")

    if diff_from and overrides is not None:
        tools.append(diff_check(root, diff_from, overrides))
    else:
        not_checked.append("git diff --check skipped: reviewing whole files, not a diff")

    env = scanner_env(root)
    run("gitleaks", which("gitleaks", root),
        ["detect", "--no-banner", "--no-git", "--redact", "-v", "--source", "."], env)

    offline = osv_database()  # nothing leaves the machine, so a private registry doesn't matter
    if not offline and not own_repo:
        not_checked.append("osv-scanner skipped: no local database, and the online lookup needs --own-repo")
    elif not offline and private_registry(root, changed):
        not_checked.append("osv-scanner skipped: private registry configured")
    else:
        flags = (["--offline"] if offline else []) + ([] if own_repo else ["--no-call-analysis=all"])
        run("osv-scanner", which("osv-scanner", root), ["scan", "source"] + flags + ["-r", "."], env)

    if (root / ".semgrep.yml").is_file():
        counts = []

        def summary(text):
            count, lines = semgrep_findings(text)
            counts.append(count)
            return relative(lines)

        entry = run("semgrep", which("semgrep", root),
                    ["scan", "--config", ".semgrep.yml", "--json", "--error", "--metrics=off",
                     "--disable-version-check", "."], env, clean=summary)
        if entry["status"] == "pass" and any(counts):
            entry["status"] = "fail"

    if any(r["path"].startswith(".github/workflows/") for r in records) and (root / ".github/workflows").is_dir():
        run("actionlint", which("actionlint", root), ["-no-color"], env)
        run("zizmor", which("zizmor", root), ["--offline", "--no-progress", ".github/workflows"], env)

    python = ["./" + path for path in changed if path.endswith(".py")]
    if python:
        ruff = which("ruff", root)
        # the repo's ruff config may turn fixing on, which would rewrite its files
        run("ruff", ruff, ["check", "--no-cache", "--no-fix", "--no-fix-only", "--output-format", "concise", "--"]
            + fitting(ruff, python, not_checked), env)

    if (root / "package.json").is_file():
        if own_repo:  # knip loads the repo's config files and node_modules
            entry = run("knip", which("npx", root), ["--no-install", "knip"], env)
            if re.search(r"missing packages|could not determine executable", entry["tail"]):
                entry["status"] = "missing"
                not_checked.append("knip: not installed")
        else:
            not_checked.append("knip not run: --own-repo not passed")

    sources = [str(root / path) for path in changed if path.endswith(AST_EXTENSIONS)]
    if sources:
        program = which("ast-grep", root)
        files = fitting(program, sources, not_checked)
        rules = folder / "ast-grep-rules.yml"
        rules.write_text("\n---\n".join(rule.read_text(encoding="utf-8") for rule in sorted(RULES_DIR.glob("*.yml"))),
                         encoding="utf-8")
        if files or not program:
            # run outside the repo: ast-grep loads an sgconfig.yml found above its folder, native libraries included
            run("ast-grep", program, ["scan", "-r", str(rules), "--error", "--color", "never",
                                      "--report-style", "short"] + files, env, cwd=folder)

    skill = helpers.get("humanize-code")
    if skill:
        script = Path(skill).parent / "scripts" / "scan-tells.sh"
        if script.is_file() and (own_repo or not inside(script, root)):
            bash = r"C:\Program Files\Git\bin\bash.exe" if os.name == "nt" else which("bash", root)
            if bash and not os.path.isfile(bash):
                bash = None
            run("scan-tells", bash, [script.as_posix(), "."], env)
    return tools


# ---------- SonarQube ----------

SONAR_TIMEOUT = 15


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # urllib would forward the token to wherever the redirect points


def sonar_key(root):
    key = os.environ.get("SONAR_PROJECT_KEY")
    if key:
        return key
    try:
        text = (root / "sonar-project.properties").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    match = re.search(r"(?m)^\s*sonar\.projectKey\s*[=:]\s*(\S+)", text)
    return match.group(1) if match else None


def sonar(root, paths, tools, suspects, not_checked):
    host, token = os.environ.get("SONAR_HOST_URL", "").rstrip("/"), os.environ.get("SONAR_TOKEN")
    key = sonar_key(root) if host and token else None
    if not key or not paths:
        return
    if urllib.parse.urlsplit(host).scheme not in ("http", "https"):
        not_checked.append("SonarQube unreachable")
        return
    opener = urllib.request.build_opener(NoRedirect)
    authorization = "Basic " + base64.b64encode((token + ":").encode("utf-8")).decode("ascii")

    def get(endpoint, **query):
        url = "%s/api/%s?%s" % (host, endpoint, urllib.parse.urlencode(query))
        request = urllib.request.Request(url, headers={"Authorization": authorization})
        with opener.open(request, timeout=SONAR_TIMEOUT) as response:
            return json.load(response)

    try:
        found = get("issues/search", componentKeys=key, resolved="false", files=",".join(paths[:100]), ps=500)
        gate = get("qualitygates/project_status", projectKey=key)["projectStatus"]["status"]
        issues = [{"rule": "sonar:" + issue["rule"], "file": issue["component"].split(":", 1)[-1],
                   "line": issue.get("line", 0), "text": str(issue.get("message", ""))[:200]}
                  for issue in found["issues"]]
    except Exception:  # the message could carry the URL or the token, so it is dropped
        not_checked.append("SonarQube unreachable")
        return
    if len(paths) > 100 or found.get("total", 0) > len(issues):
        not_checked.append("SonarQube: not every changed file or issue was fetched")
    suspects += issues
    tools.append({"name": "sonarqube", "cmd": "SonarQube issues and quality gate for " + key,
                  "status": "fail" if gate == "ERROR" else "pass",
                  "tail": "quality gate %s; %d open issues in changed files" % (gate, len(issues))})


# ---------- fix rounds ----------

FULL_RERUN_LINES = SMALL_CHANGE_LINES * 3
RERUN_ALWAYS = ("hacker", "senior", "tester")  # the confused user needs findings: no join rule is its own


def file_hash(path):
    """None for a file that isn't there."""
    digest = hashlib.sha1()
    try:
        if os.path.islink(str(path)):
            digest.update(os.fsencode(os.readlink(str(path))))
        else:
            with open(str(path), "rb") as handle:
                for chunk in iter(lambda: handle.read(65536), b""):
                    digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


SNAPSHOT_FILE_BYTES, SNAPSHOT_BYTES = 256 * 1024, 2 * 1024 * 1024


def snapshot_texts(paths, locate):
    """({path: lines} for the next round's fix diff, [paths left out by the size caps])."""
    texts, capped, room = {}, [], SNAPSHOT_BYTES
    for path in paths:
        try:
            lines, binary, too_large = read_text(str(locate(path)))
        except OSError:
            continue
        size = sum(len(line.encode("utf-8")) + 1 for line in lines)
        if too_large or size > min(SNAPSHOT_FILE_BYTES, room):
            capped.append(path)
        elif not binary:
            texts[path] = lines
            room -= size
    return texts, capped


# the names references/tester.md gives the panel's own tests
PANEL_TEST = re.compile(r"(^|/)test_panel_[^/]*$|(\.panel\.test|_panel_test)\.[^/]*$")


PANEL_TEST_LINES = 300


def lf(lines):
    """CRLF as LF; a lone CR stays, it is content."""
    return lines and [line[:-1] if line.endswith("\r") else line for line in lines]


def fix_size(item, panel_new):
    """Lines of the fix that count: not those of a test the panel wrote during the review, up to a limit."""
    if item["path"] in panel_new and PANEL_TEST.search(item["path"]):
        return max(0, size(item) - PANEL_TEST_LINES)
    return size(item)


def diff_record(path, old, new):
    """A record of what changed between two copies; None for a copy that isn't there."""
    body = difflib.unified_diff(old or [], new or [], "/dev/null" if old is None else "a/" + path,
                                "/dev/null" if new is None else "b/" + path, lineterm="")
    item = parse_patch("diff --git a/%s b/%s\n" % (path, path) + "".join(line + "\n" for line in body))[0]
    item["content"] = new or []
    return item


def fix_records(records, before, hashes, locate):
    """(what changed since the round before, [changed files that round has no copy of because of the cap]).

    records: this round's scope, which also supplies files that round did not have.
    """
    current = {item["path"]: item for item in records}
    old, texts = before["files"], before.get("text", {})
    fix, lost = [], []
    for path in sorted(set(old) | set(current)):
        if path in old and old[path] == hashes[path]:
            continue
        item = current.get(path)
        if path in old and (path in texts or old[path] is None):
            try:
                lines, binary, too_large = read_text(str(locate(path))) if hashes[path] else (None, False, False)
            except OSError:
                lines, binary, too_large = [], False, True
            if binary or too_large:
                item = item or record(path, binary=binary)
                item["skipped"] = item["skipped"] or ("file too large to analyse: " + path if too_large else None)
            else:
                earlier, lines = lf(texts.get(path)), lf(lines)
                if earlier == lines:  # only the line endings changed
                    continue
                item = diff_record(path, earlier, lines)
        elif path in old:  # binary, or over the cap
            if path in before.get("capped", []):
                lost.append(path)
            item = item or record(path, binary=True)
        fix.append(item)
    return fix, lost


def rerun_roles(joins, earlier, full):
    """earlier: the previous round's {role: [line]}. The join rules ran on the fix diff only."""
    result = {}
    for role in dict.fromkeys(ALWAYS + tuple(joins) + tuple(earlier or ())):  # the lead may have added one
        area = joins.get(role, {"join": False})
        lines = (earlier or {}).get(role, [])
        if full:  # everyone this change has a use for, not every role there is
            why = full if role in ALWAYS or lines or area["join"] else ""
        else:
            why = ("always re-runs" if role in RERUN_ALWAYS else
                   "had findings last round" if lines else area["why"] if area["join"] else "")
        result[role] = {"rerun": bool(why), "why": why or "fix didn't touch its area, no earlier findings",
                        "earlier": lines}
    return result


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


def cache_parent(target, name):
    cache = Path(os.environ.get("CRT_CACHE_DIR") or os.path.expanduser(CACHE_ROOT)).resolve()
    digest = hashlib.sha1(str(target).encode("utf-8", "surrogateescape")).hexdigest()[:8]
    return cache / ("%s-%s" % (name or "root", digest))


def run_folder(parent):
    stamp = "run-" + time.strftime("%Y%m%d-%H%M%S")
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
    global GIT
    import state  # imports this module, so not at the top
    not_checked = []
    root = Path(args.repo).resolve() if args.repo else None
    base = head = diff_from = overrides = None
    note = ""
    whole = state_dir = None  # whole: the scope of the whole change, when records is only what --since shows
    before = {}

    def state_folder(target, name, branch):
        key = hashlib.sha1(branch.encode("utf-8", "surrogateescape")).hexdigest()[:8]
        folder = cache_parent(target, name) / ("branch-" + key)
        state.forget_from(folder, args.round)
        state.forget_snapshots_before(folder, args.round - 1)
        return folder, state.read_json(state.snapshot_file(folder, args.round - 1)) or {}

    if args.paste:
        snippet = Path(args.paste).resolve()
        records = [new_file_record(str(snippet), snippet.name, not_checked)]
        mode = "paste"
        target, name = (root, root.name) if root else (snippet, snippet.stem)
        state_dir = state_folder(target, name, "")[0]
    else:
        top = next((p for p in [root] + list(root.parents)
                    if (p / ".git" / "HEAD").is_file() or (p / ".git").is_file()), None)
        ok, problem, ignored_worktree = False, "not a git repository", ""
        if top:
            root = top
            GIT = which("git", root)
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
        state_dir, before = state_folder(root, root.name,
                                         git(root, "symbolic-ref", "--quiet", "--short", "HEAD")[1].strip())
        if overrides is not None:
            base, head, mode, note, records, diff_from = git_scope(root, args.base, None, overrides, not_checked,
                                                                   before.get("from"), args.round > 1)
            if args.since:
                whole = records, mode, diff_from, base, note
                base, head, mode, note, records, diff_from = git_scope(root, args.base, args.since, overrides,
                                                                       not_checked, fix_round=args.round > 1)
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

    whole_records, whole_mode, whole_from, whole_base, whole_note = whole or (records, mode, diff_from, base, note)

    def locate(path):
        if args.paste:  # only the pasted file exists; another name from an earlier round reads as gone
            return snippet if path == snippet.name else snippet / path
        # a folder swapped for a junction or symlink: the file that was here is gone
        return root / path if inside((root / path).parent, root) else state_dir / "gone" / path

    if not args.paste:
        escaped = {r["path"] for r in whole_records + records if not inside((root / r["path"]).parent, root)}
        not_checked += ["not read, its folder links outside the repo: " + path for path in sorted(escaped)]
        records = [r for r in records if r["path"] not in escaped]
        whole_records = [r for r in whole_records if r["path"] not in escaped]

    old = before.get("files", {})
    paths = sorted(set(old) | {r["path"] for r in whole_records + records})
    hashes = {path: file_hash(locate(path)) for path in paths}
    texts, capped = snapshot_texts(paths, locate)
    start = None if args.paste else before.get("from") or (ALL_FILES if whole_mode == "files" else whole_from)
    first = set(before.get("first", old)) if args.round > 1 else set(paths)  # what round 1 saw
    state.write_json(state.snapshot_file(state_dir, args.round),
                     {"from": start, "first": sorted(first), "files": hashes, "text": texts, "capped": capped})

    earlier = full = None
    gone = []
    # written during the review: round 1 never saw it, and the whole change adds it
    panel_new = {r["path"] for r in whole_records if "\n--- /dev/null\n" in r["patch"]} - first
    if args.round > 1:
        earlier = state.load_findings(state_dir, args.round - 1)
        if args.since and overrides is not None and mode != "since":
            full = "no fix diff: " + (note or mode)
        elif earlier is None:
            full = "no saved findings for round %d" % (args.round - 1)
        elif "text" not in before:
            full = "no fix diff: no snapshot of round %d" % (args.round - 1)
        else:
            fix, lost = fix_records(records, before, hashes, locate)
            gone = [r for r in fix if not hashes[r["path"]]]
            lines = sum(fix_size(r, panel_new) for r in fix)
            if lost:
                full = "snapshot size cap: no earlier copy of " + ", ".join(lost[:3])
            elif lines > FULL_RERUN_LINES or any(r["skipped"] for r in fix):
                full = "fix diff is %d lines (full re-run above %d)" % (lines, FULL_RERUN_LINES)
        if args.full:
            full = "full re-review requested"
        if full:  # the lead gets the whole change from this same run
            records, mode, base, note = whole_records, whole_mode, whole_base, whole_note
            seen = {r["path"] for r in records}  # a deletion is no longer in the files: keep it for the joins
            records = records + [r for r in gone if r["path"] not in seen]
        else:
            records = fix
            note = "; ".join(part for part in (note, "files and diff: changes since round %d" % (args.round - 1)) if part)

    records.sort(key=lambda item: item["path"])
    whole_records = sorted(whole_records, key=lambda item: item["path"])
    files = [{"path": r["path"], "lang": r["lang"],
              "added": 0 if r["binary"] else len(r["added_lines"]) + r["skipped_lines"],
              "removed": r["removed"], "binary": r["binary"]} for r in records]
    changed_lines = sum(size(r) if args.round == 1 else fix_size(r, panel_new) for r in records)
    helpers = find_helpers(root if args.own_repo else None)
    renamed = [] if args.round == 1 else [record(old) for r in records
                                          for old in re.findall(r"(?m)^rename from (.+?)\r?$", r["patch"])]
    joins, matched, left_out = join_reviewers(records + renamed, changed_lines, helpers, cap=args.round == 1)

    folder = run_folder(cache_parent(target, name))
    fix_round = {"full": full, "rerun": rerun_roles(joins, earlier, full)} if args.round > 1 else {}
    if fix_round and not full:
        write_patch(folder, "diff-fix.patch", records)
        slices = {role: "diff-fix.patch" for role, value in fix_round["rerun"].items() if value["rerun"]}
    else:
        write_patch(folder, "diff-full.patch", records)
        slices = {role: "diff-full.patch" for role in ALWAYS}
        for role, items in matched.items():
            # a renamed-from stub has no patch: that role falls back to the full diff
            if items and (args.round == 1 or all(item["patch"] for item in items)):
                slices[role] = "diff-%s.patch" % role
                write_patch(folder, slices[role], items)
        for role, value in fix_round.get("rerun", {}).items():
            if value["rerun"]:
                slices.setdefault(role, "diff-full.patch")

    suspects = find_suspects(whole_records, not_checked)
    tools = []
    if mode == "paste":
        not_checked.append("tool pass not run for pasted code")
    else:
        tools = tool_pass(root, whole_records, helpers, folder, args.own_repo,
                          None if whole_mode == "files" else whole_from, overrides, not_checked)
        sonar(root, [r["path"] for r in whole_records if not r["binary"]], tools, suspects, not_checked)

    result = {
        "scope": {"base": base, "head": head, "mode": mode, "note": note, "files": files,
                  "changed_lines": changed_lines},
        "small_change": changed_lines <= SMALL_CHANGE_LINES and not any(r["skipped"] for r in records),
        "joins": joins,
        "left_out_by_cap": left_out,
        "slices": slices,
        "profile": find_profile(root, args.profile_hint),
        "helpers": helpers,
        "graph": find_graph(None if mode == "paste" else root, records),
        "tools": tools,
        "suspects": suspects,
        "not_checked": list(dict.fromkeys(not_checked)),  # a fix round scopes twice
        "round": args.round,
        "state_dir": state_dir.as_posix(),
        "root": None if args.paste else root.as_posix(),
    }
    result.update(fix_round)
    output = folder / "prep.json"
    text = json.dumps(result, indent=1)
    token = os.environ.get("SONAR_TOKEN")
    if token:  # a tool or a line of the diff may have echoed it
        text = text.replace(json.dumps(token)[1:-1], "***")
    output.write_text(text, encoding="utf-8")
    return output


def main():
    parser = argparse.ArgumentParser(description="Scope, reviewer joins and diff slices, without a model.")
    parser.add_argument("--repo")
    parser.add_argument("--base")
    parser.add_argument("--since", help="review what changed after this commit (a fix round's starting point)")
    parser.add_argument("--round", type=int, help="fix round number, 2 and up; required with --since")
    parser.add_argument("--full", action="store_true", help="with --round 2 or more: review the whole change again")
    parser.add_argument("--paste")
    parser.add_argument("--profile-hint")
    parser.add_argument("--own-repo", action="store_true", help="the repo is the user's own work: run its lint and test scripts")
    args = parser.parse_args()
    if args.repo and not os.path.isdir(args.repo):
        parser.error("repo not found: " + args.repo)
    if args.paste and not os.path.isfile(args.paste):
        parser.error("paste file not found: " + args.paste)
    if not args.repo and not args.paste:
        parser.error("--repo or --paste is required")
    if args.since and (args.round or 0) < 2:
        parser.error("--since needs --round 2 or more")
    args.round = 1 if args.round is None else args.round
    if args.round < 1:
        parser.error("--round starts at 1")
    if args.full and args.round < 2:
        parser.error("--full needs --round 2 or more")
    output = prepare(args)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
