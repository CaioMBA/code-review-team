"""Run eval cases with `claude -p` and report cost and tokens per reviewer. See README.md."""
import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

EVALS = Path(__file__).resolve().parent
SKILL = EVALS.parent / "skills" / "code-review-team"
TIMEOUT_S = 40 * 60
GIT_BASH = r"C:\Program Files\Git\bin\bash.exe"
# without --forward-subagent-text, reviewers' text messages (and their usage) are not in the stream
CLAUDE_ARGS = ["--dangerously-skip-permissions", "--output-format", "stream-json", "--verbose",
               "--forward-subagent-text"]
VERDICT = re.compile(r"Verdict:\s*(APPROVED TO SHIP|REJECTED)")
TOKENS = {"input_tokens": "input_tokens", "output_tokens": "output_tokens",
          "cache_read_tokens": "cache_read_input_tokens",
          "cache_creation_tokens": "cache_creation_input_tokens"}


def parse_stream(lines):
    launches = {}  # tool_use id -> input, in launch order
    usage = {}     # (parent id, message id) -> usage
    models = {}    # parent id -> model
    result = {}
    text = ""
    for n, line in enumerate(lines):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "result":
            result = event
            if VERDICT.search(str(event.get("result") or "")):
                text = event["result"]
        if event.get("type") != "assistant":
            continue
        parent = event.get("parent_tool_use_id")
        message = event.get("message") or {}
        if parent and message.get("model"):
            models[parent] = message["model"]
        for block in message.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") in ("Task", "Agent"):
                launches[block.get("id")] = block.get("input") or {}
        # one API message arrives as several events that repeat its usage: keep the largest
        seen = usage.setdefault((parent, message.get("id") or n), {})
        for key, value in (message.get("usage") or {}).items():
            if isinstance(value, int):
                seen[key] = max(value, seen.get(key, 0))

    def total(parent, key):
        return sum(u.get(TOKENS[key], 0) for (p, _), u in usage.items() if p == parent)

    verdict = VERDICT.search(text)
    duration = result.get("duration_ms")
    return {
        "cost_usd": result.get("total_cost_usd"),
        "duration_s": None if duration is None else duration / 1000,
        "turns": result.get("num_turns"),
        "subagents": [
            {"description": inp.get("description"), "model": models.get(tool_id) or inp.get("model"),
             **{key: total(tool_id, key) for key in TOKENS}}
            for tool_id, inp in launches.items()
        ],
        "lead_input_tokens": total(None, "input_tokens"),
        "lead_output_tokens": total(None, "output_tokens"),
        "verdict": verdict.group(1) if verdict else None,
    }


def strip_frontmatter(text):
    # the frontmatter is eval metadata, and a leading "---" would be read as a CLI option
    return re.sub(r"\A---\r?\n.*?\r?\n---\r?\n", "", text, flags=re.S).strip()


def find_skill(name):
    for root in (".claude/skills", ".agents/skills", ".config/opencode/skills"):
        path = Path.home() / root / name
        if (path / "SKILL.md").is_file():
            return path.resolve()
    sys.exit(f"extra skill not found: {name}")


def scaffold(case):
    work = Path(tempfile.mkdtemp(prefix=f"eval-{case}-"))
    script = EVALS / case / "place-files.sh"
    if script.is_file():
        bash = GIT_BASH if os.name == "nt" else "bash"
        done = subprocess.run([bash, script.as_posix()], cwd=work, capture_output=True,
                              text=True, errors="replace", stdin=subprocess.DEVNULL, timeout=300)
        if done.returncode:
            raise RuntimeError(f"place-files.sh failed: {done.stderr.strip()}")
    return work


def make_config(config, extra_skills):
    shutil.copy2(Path.home() / ".claude" / ".credentials.json", config / ".credentials.json")
    ignore = shutil.ignore_patterns("__pycache__", ".git")
    for source in [SKILL, *extra_skills]:
        shutil.copytree(source, config / "skills" / source.name, ignore=ignore)


def remove_config(config):
    def retry(function, path, _):
        os.chmod(path, stat.S_IWRITE)
        function(path)

    try:
        (config / ".credentials.json").unlink(missing_ok=True)
        shutil.rmtree(config, onerror=retry)
    except OSError as error:
        print(f"WARNING: delete {config} by hand, it may hold credentials: {error}", file=sys.stderr)


def kill_tree(process):
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
    else:
        process.kill()  # shortcut: grandchildren survive on POSIX, use a process group if they linger


def run_claude(command, work, env, out):
    """Returns an error message, or None."""
    timed_out = threading.Event()
    with open(out / "transcript.jsonl", "wb") as transcript, open(out / "stderr.log", "wb") as stderr:
        process = subprocess.Popen(command, cwd=work, env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=stderr)

        def expire():
            timed_out.set()
            kill_tree(process)

        timer = threading.Timer(TIMEOUT_S, expire)
        timer.start()
        try:
            for line in process.stdout:
                transcript.write(line)
                transcript.flush()
            process.wait()
        finally:
            timer.cancel()
            kill_tree(process)
    if timed_out.is_set():
        return "timeout"
    if process.returncode:
        return f"claude exited with {process.returncode}, see {out / 'stderr.log'}"


def claude_command(case):
    prompt = strip_frontmatter((EVALS / case / "prompt.md").read_text(encoding="utf-8"))
    return [shutil.which("claude") or "claude", "-p", prompt, *CLAUDE_ARGS]


def run_case(case, out_root, isolated, extra_skills):
    out = out_root / case
    out.mkdir(parents=True, exist_ok=True)
    work = scaffold(case)
    env = dict(os.environ)
    config = None
    try:
        if isolated:
            config = Path(tempfile.mkdtemp(prefix="eval-config-"))
            make_config(config, extra_skills)
            env["CLAUDE_CONFIG_DIR"] = str(config)
        error = run_claude(claude_command(case), work, env, out)
    finally:
        if config:
            remove_config(config)
    with open(out / "transcript.jsonl", encoding="utf-8", errors="replace") as transcript:
        summary = {"case": case, **parse_stream(transcript)}
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    if not error and summary["cost_usd"] is None:
        error = "no result event"
    return summary, work, error


HEADER = ("| case | cost USD | seconds | turns | lead in/out | reviewers | reviewers in/out/cache read "
          "| verdict |\n|---|---|---|---|---|---|---|---|")


def row(s):
    subs = s["subagents"]
    sums = "/".join(str(sum(a[k] for a in subs)) for k in ("input_tokens", "output_tokens", "cache_read_tokens"))
    return (f"| {s['case']} | {s['cost_usd']} | {s['duration_s']} | {s['turns']} "
            f"| {s['lead_input_tokens']}/{s['lead_output_tokens']} | {len(subs)} | {sums} | {s['verdict']} |")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="*", metavar="case")
    parser.add_argument("--all", action="store_true", help="every folder with a case.yaml")
    parser.add_argument("--extra-skill", action="append", default=[], metavar="NAME")
    parser.add_argument("--isolated", action="store_true", help="temporary CLAUDE_CONFIG_DIR")
    parser.add_argument("--out", type=Path, default=EVALS / "results")
    parser.add_argument("--parallel", type=int, default=1, metavar="N")
    parser.add_argument("--dry-run", action="store_true", help="scaffold and print the command only")
    args = parser.parse_args()

    known = sorted(p.parent.name for p in EVALS.glob("*/case.yaml"))
    cases = known if args.all else list(dict.fromkeys(args.cases))
    unknown = [c for c in cases if c not in known]
    if unknown or not cases:
        parser.error(f"unknown case: {', '.join(unknown)}" if unknown else "name a case or use --all")
    if args.extra_skill and not args.isolated:
        parser.error("--extra-skill needs --isolated")
    extra_skills = [find_skill(name) for name in args.extra_skill]

    if args.dry_run:
        for case in cases:
            print(f"{case}: {scaffold(case)}")
            print(subprocess.list2cmdline(claude_command(case)))
        return 0

    failed = False
    print(HEADER, flush=True)
    with ThreadPoolExecutor(max_workers=max(1, args.parallel)) as pool:
        jobs = {pool.submit(run_case, c, args.out.resolve(), args.isolated, extra_skills): c for c in cases}
        for job in as_completed(jobs):
            try:
                summary, work, error = job.result()
            except Exception as exception:  # one broken case must not lose the others' rows
                failed = True
                print(f"{jobs[job]}: {exception}", file=sys.stderr, flush=True)
                continue
            print(row(summary), flush=True)
            print(f"{jobs[job]}: workdir {work}" + (f"; ERROR: {error}" if error else ""),
                  file=sys.stderr, flush=True)
            failed = failed or bool(error)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
