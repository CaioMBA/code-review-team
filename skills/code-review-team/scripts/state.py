#!/usr/bin/env python3
"""Findings memory between review rounds, in prep's cache folder, never in the reviewed repo.

state.py save <prep.json> <findings file>: one "role | SEV | new|existing | path:line | problem |
case | fix" line per finding. Replaces that round's findings, prints each existing finding seen
on an earlier run, and deletes the findings file.
"""
import hashlib
import json
import re
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True  # the skill may sit inside the reviewed repo
import prep  # noqa: E402

ROLES = prep.ALWAYS + prep.EXTRA_ROLES + ("live_check",)
# wider than prep's suspect pattern, which only has to point a reviewer at a line
SECRETS = (
    dict(prep.SUSPECT_RULES)["secret"].pattern,
    r"(?<![A-Za-z0-9])(?:sk-[\w-]{8,}|gh[pousr]_\w{8,}|github_pat_\w{8,}|AIza[\w-]{10,}|xox[abpr]-|glpat-[\w-]{8,})",
    r"(?:AKIA|ASIA)[0-9A-Z]{16}",
    r"://[^\s/|:@]*:[^\s/|@]+@",
    # a name such as SECRET_KEY, then "= value" or a quoted value straight after it
    r"""(?i:[\w-]*(?:password|passwd|secret|token|api[_-]?key)[\w-]*["']?"""
    r"""(?:\s*[:=]\s*(?:"[^"|]{6,}|'[^'|]{6,}|`[^`|]{6,}|[^\s"'`|]{6,})|\s+(?:"[^"|]{6,}"|'[^'|]{6,}'|`[^`|]{6,}`)))""",
)
# the rest of the field goes too: several patterns only match the start of a secret
SECRET = re.compile("(?:%s)[^|]*" % "|".join(SECRETS))


# to take the value itself out of a flagged line; unquoted ones need a digit, so code such as input() isn't one
NAMED = r"""(?i:(?:password|passwd|pwd|secret|token|api[_-]?key)[\w-]*(?<!tokens)["']?\s*[:=]\s*)"""
VALUES = tuple(re.compile(pattern) for pattern in (
    NAMED + r"""(["'`])([^"'`]{4,})\1""",
    NAMED + r"""()((?=[^\s"'`;,]*\d)[^\s"'`;,()\[\]{}]{4,})""",
    r"://[^\s/:@]*:()([^\s/@]{4,})@",
    r"()((?:%s|%s)[\w-]*)" % SECRETS[1:3],
))
# a line gitleaks reported needs no keyword: any literal on it, or what follows = or :
FLAGGED = (re.compile(r"""(["'`])([^"'`]{4,})\1"""), re.compile(r"""[:=]\s*()([^\s"'`;,]{4,})"""))


def secret_values(prep_json, run):
    """The literal secrets this run saw, read again from the code: prep.json itself holds none."""
    lines = []
    for patch in Path(prep_json).parent.glob("*.patch"):
        lines += [line[1:] for line in patch.read_text(encoding="utf-8", errors="replace").split("\n")]
    for snapshot in (Path(run["state_dir"]) / "state").glob("snapshot-*.json"):
        for text in (read_json(snapshot) or {}).get("text", {}).values():
            lines += text
    lines += [code_line(run["root"], item["file"], item["line"])
              for item in run.get("suspects", []) if item["rule"] == "secret"]
    found = [(pattern, line) for line in lines for pattern in VALUES]
    for tool in run.get("tools", []):
        if tool["name"] == "gitleaks":
            for path, number in re.findall(r"File:\s+(.+?)\s*\n(?:.*\n)*?Line:\s+(\d+)", tool.get("tail") or ""):
                flagged = code_line(run["root"], path, int(number))
                found += [(pattern, flagged) for pattern in VALUES + FLAGGED]
    # bare numbers are limits and ports more often than secrets, and would blank line numbers
    return {match[1] for pattern, line in found for match in pattern.findall(line) if not match[1].isdigit()}


def mask_values(text, values):
    """Whole values only: a password "test" must not eat into test_users."""
    for value in sorted(values, key=len, reverse=True):
        text = re.sub(r"(?<!\w)%s(?!\w)" % re.escape(value), "***", text)
    return text


def mask(line, values=()):
    """A finding line. Severity, tag and path:line are never touched by the values, only by the patterns."""
    fields = line.split(" | ", 3)
    if len(fields) == 4:
        fields[3] = mask_values(fields[3], values)
    return SECRET.sub("***", " | ".join(fields))


def round_file(cache_dir, round_):
    return Path(cache_dir) / "state" / ("round-%d.json" % round_)


def snapshot_file(cache_dir, round_):
    return Path(cache_dir) / "state" / ("snapshot-%d.json" % round_)


def read_json(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1), encoding="utf-8")


def forget_from(cache_dir, round_):
    """Drop this round and later ones, so a new review never reads an older review's findings."""
    for path in (Path(cache_dir) / "state").glob("*-*.json"):
        if int(path.stem.rsplit("-", 1)[1]) >= round_:
            path.unlink()


def forget_snapshots_before(cache_dir, round_):
    """Snapshots hold code, so only the ones a fix round still reads are kept."""
    for path in (Path(cache_dir) / "state").glob("snapshot-*.json"):
        if int(path.stem.rsplit("-", 1)[1]) < round_:
            path.unlink()


def save_findings(cache_dir, round_, role, lines, values=()):
    data = read_json(round_file(cache_dir, round_)) or {}
    data[role] = [mask(line, values) for line in lines]
    write_json(round_file(cache_dir, round_), data)


def load_findings(cache_dir, round_):
    """{role: [line]}, or None when that round was never saved."""
    return read_json(round_file(cache_dir, round_))


def fingerprint(path, rule_or_problem, code_line):
    parts = (path, " ".join(rule_or_problem.lower().split()[:6]), "".join(code_line.split()))
    return hashlib.sha1("\0".join(parts).encode("utf-8", "surrogateescape")).hexdigest()


def code_line(root, path, number):
    file = Path(root or ".") / path
    if not root or not prep.inside(file, root):
        return ""
    try:
        return file.read_text(encoding="utf-8", errors="replace").split("\n")[number - 1]
    except (OSError, IndexError):
        return ""


def save(prep_json, findings):
    run = json.loads(Path(prep_json).read_text(encoding="utf-8"))
    by_role, existing = {}, []
    for number, raw in enumerate(Path(findings).read_text(encoding="utf-8-sig").splitlines(), 1):
        if not raw.strip():
            continue
        fields = [field.strip() for field in raw.strip().lstrip("-* ").split("|")]
        if len(fields) < 5 or fields[0] not in ROLES or fields[1] not in ("CRITICAL", "HIGH", "MEDIUM", "LOW"):
            sys.exit("nothing saved: line %d is not 'role | SEV | new|existing | path:line | problem | ...'; "
                     "roles: %s" % (number, ", ".join(ROLES)))
        by_role.setdefault(fields[0], []).append(" | ".join(fields[1:]))
        if fields[2] == "existing":
            existing.append((fields[3], fields[4]))

    cache_dir, round_ = run["state_dir"], run["round"]
    values = secret_values(prep_json, run)
    write_json(round_file(cache_dir, round_), {})
    for role, lines in by_role.items():
        save_findings(cache_dir, round_, role, lines, values)

    known_file = Path(cache_dir) / "state" / "known.json"
    known = read_json(known_file) or {}
    printed = set()
    for location, problem in existing:
        path, _, number = location.strip("`").rpartition(":")
        number = re.match(r"\d*", number).group()
        key = fingerprint(path, problem, code_line(run["root"], path, int(number or 0) or 10 ** 9))
        if key in known and key not in printed:
            print("%s | %s | still present (first seen %s)" % (location, SECRET.sub("***", mask_values(problem, values)), known[key]))
            printed.add(key)
        elif key not in known:
            known[key] = time.strftime("%Y-%m-%d")
            printed.add(key)  # two reviewers on one new-to-memory finding: not "seen before"
    write_json(known_file, known)
    Path(findings).unlink()  # it holds the lines unmasked


def main():
    if len(sys.argv) != 4 or sys.argv[1] != "save":
        sys.exit("usage: state.py save <prep.json> <findings file>")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    save(sys.argv[2], sys.argv[3])


if __name__ == "__main__":
    main()
