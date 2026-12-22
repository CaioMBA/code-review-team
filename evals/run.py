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
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

EVALS = Path(__file__).resolve().parent
SKILL = EVALS.parent / "skills" / "code-review-team"
TIMEOUT_S = 40 * 60
CREDENTIALS_LOCK = threading.Lock()
GIT_BASH = r"C:\Program Files\Git\bin\bash.exe"
# without --forward-subagent-text, reviewers' text messages (and their usage) are not in the stream
CLAUDE_ARGS = ["--dangerously-skip-permissions", "--output-format", "stream-json", "--verbose",
               "--forward-subagent-text"]
VERDICT = re.compile(r"Verdict:\s*(APPROVED TO SHIP|REJECTED)")
TOKENS = {"input_tokens": "input_tokens", "output_tokens": "output_tokens",
          "cache_read_tokens": "cache_read_input_tokens",
          "cache_creation_tokens": "cache_creation_input_tokens"}


def add_usage(seen, key, message):
    # one API message arrives as several events that repeat its usage: keep the largest
    largest = seen.setdefault(key, {})
    for name, value in (message.get("usage") or {}).items():
        if isinstance(value, int):
            largest[name] = max(value, largest.get(name, 0))


def token_totals(messages):
    return {key: sum(u.get(source, 0) for u in messages) for key, source in TOKENS.items()}


def events(lines):
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            yield event


def read_subagent_usage(config, session_id):
    """Per-subagent usage from Claude Code's own transcripts, keyed by the launching tool_use id."""
    found = {}
    if not session_id:
        return found
    for path in Path(config).glob(f"projects/*/{session_id}/subagents/**/agent-*.jsonl"):
        try:
            tool_id = json.loads(path.with_suffix(".meta.json").read_text(encoding="utf-8"))["toolUseId"]
            seen, model = {}, None
            with open(path, encoding="utf-8", errors="replace") as transcript:
                for n, event in enumerate(events(transcript)):
                    if event.get("type") == "assistant":
                        message = event.get("message") or {}
                        model = message.get("model") or model
                        add_usage(seen, message.get("id") or n, message)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if seen:
            found[tool_id] = {"model": model, **token_totals(seen.values())}
    return found


def parse_stream(lines, subagent_usage=None):
    launches = {}  # tool_use id -> input, in launch order
    usage = {}     # (parent id, message id) -> usage
    models = {}    # parent id -> model
    results = []
    session_id = None
    text = ""
    for n, event in enumerate(events(lines)):
        if event.get("type") == "system" and event.get("subtype") == "init":
            session_id = event.get("session_id")
        if event.get("type") == "result":
            results.append(event)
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
        add_usage(usage, (parent, message.get("id") or n), message)

    def subagent(tool_id, inp):
        entry = {"description": inp.get("description"), "model": models.get(tool_id) or inp.get("model")}
        on_disk = (subagent_usage or {}).get(tool_id)
        if on_disk:
            return {**entry, **on_disk, "model": on_disk["model"] or entry["model"]}
        streamed = token_totals([u for (parent, _), u in usage.items() if parent == tool_id])
        # the stream only carries each message's starting output count, so it is unknown here
        return {**entry, **streamed, "output_tokens": None}

    def summed(values):
        values = [v for v in values if v is not None]
        return sum(values) if values else None

    last = results[-1] if results else {}
    verdict = VERDICT.search(text)
    duration = summed(r.get("duration_ms") for r in results)
    return {
        "session_id": session_id,
        "cost_usd": last.get("total_cost_usd"),
        "duration_s": None if duration is None else duration / 1000,
        "turns": summed(r.get("num_turns") for r in results),
        "subagents": [subagent(tool_id, inp) for tool_id, inp in launches.items()],
        "lead_input_tokens": token_totals([u for (p, _), u in usage.items() if p is None])["input_tokens"],
        "lead_output_tokens": summed((r.get("usage") or {}).get("output_tokens") for r in results),
        "model_usage": last.get("modelUsage"),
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


def user_credentials():
    return Path.home() / ".claude" / ".credentials.json"


def make_config(config, extra_skills):
    """Returns the credential bytes that were copied, to detect a refresh."""
    copied = user_credentials().read_bytes()
    (config / ".credentials.json").write_bytes(copied)
    ignore = shutil.ignore_patterns("__pycache__", ".git")
    for name, source in [(SKILL.name, SKILL), *extra_skills]:
        shutil.copytree(source, config / "skills" / name, ignore=ignore)
    return copied


def oauth(data):
    return json.loads(data).get("claudeAiOauth") or {}


def save_refreshed_credentials(config, copied):
    """A refresh inside the isolated run rotates the token; losing it would log the user out."""
    temp = None
    try:
        new = (config / ".credentials.json").read_bytes()
        if new == copied:
            return
        token = oauth(new)
        if not token.get("refreshToken"):
            raise ValueError("the run left no refresh token")
        with CREDENTIALS_LOCK:
            target = user_credentials()
            try:
                current = oauth(target.read_bytes()).get("expiresAt") or 0
            except (OSError, ValueError, AttributeError):
                current = 0
            if token["expiresAt"] <= current:
                return
            handle, temp = tempfile.mkstemp(dir=target.parent, prefix=".credentials-")
            with os.fdopen(handle, "wb") as file:
                file.write(new)
            os.replace(temp, target)
            temp = None
    except Exception as error:  # type name only: the message could quote the file
        print(f"WARNING: could not keep the refreshed Claude login ({type(error).__name__}); "
              "you may need to run /login", file=sys.stderr)
    finally:
        if temp:
            Path(temp).unlink(missing_ok=True)


def remove_config(config, copied=None):
    def retry(function, path, _):
        os.chmod(path, stat.S_IWRITE)
        function(path)

    try:
        if copied is not None:
            save_refreshed_credentials(config, copied)
    finally:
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


def run_claude(command, prompt, work, env, out):
    """Returns an error message, or None."""
    timed_out = threading.Event()
    (out / "prompt.txt").write_text(prompt, encoding="utf-8")
    with open(out / "prompt.txt", "rb") as stdin, open(out / "transcript.jsonl", "wb") as transcript, \
            open(out / "stderr.log", "wb") as stderr:
        process = subprocess.Popen(command, cwd=work, env=env, stdin=stdin,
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


def claude_command():
    return [shutil.which("claude") or "claude", "-p", *CLAUDE_ARGS]


def read_prompt(case):
    return strip_frontmatter((EVALS / case / "prompt.md").read_text(encoding="utf-8"))


def run_case(case, out_root, isolated, extra_skills):
    out = out_root / case
    out.mkdir(parents=True, exist_ok=True)
    work = scaffold(case)
    env = dict(os.environ)
    config = copied = None
    try:
        if isolated:
            config = Path(tempfile.mkdtemp(prefix="eval-config-"))
            copied = make_config(config, extra_skills)
            env["CLAUDE_CONFIG_DIR"] = str(config)
        error = run_claude(claude_command(), read_prompt(case), work, env, out)
        lines = (out / "transcript.jsonl").read_text(encoding="utf-8", errors="replace").split("\n")
        # must be read before the isolated config, and its transcripts, are deleted
        claude_dir = env.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude"
        on_disk = read_subagent_usage(claude_dir, parse_stream(lines)["session_id"])
    finally:
        if config:
            remove_config(config, copied)
    summary = {"case": case, **parse_stream(lines, on_disk)}
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    if not error and summary["cost_usd"] is None:
        error = "no result event"
    if not error and any(a["output_tokens"] is None for a in summary["subagents"]):
        print(f"{case}: WARNING: a subagent transcript was not found, its output tokens are null", file=sys.stderr)
    return summary, work, error


HEADER = ("| case | cost USD | seconds | turns | lead in/out | reviewers | reviewers in/out/cache read "
          "| verdict |\n|---|---|---|---|---|---|---|---|")


def row(s):
    subs = s["subagents"]
    sums = "/".join("?" if any(a[k] is None for a in subs) else str(sum(a[k] for a in subs))
                    for k in ("input_tokens", "output_tokens", "cache_read_tokens"))
    return (f"| {s['case']} | {s['cost_usd']} | {s['duration_s']} | {s['turns']} "
            f"| {s['lead_input_tokens']}/{s['lead_output_tokens']} | {len(subs)} | {sums} | {s['verdict']} |")


def report(case, job):
    """Prints the case's row; returns True if it failed."""
    try:
        summary, work, error = job.result()
    except Exception as exception:  # one broken case must not lose the others' rows
        print(f"{case}: {exception}", file=sys.stderr, flush=True)
        return True
    print(row(summary), flush=True)
    print(f"{case}: workdir {work}" + (f"; ERROR: {error}" if error else ""), file=sys.stderr, flush=True)
    return bool(error)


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
    extra_skills = [(name, find_skill(name)) for name in args.extra_skill]
    if args.isolated and not args.dry_run:
        if not user_credentials().is_file():
            parser.error(f"--isolated needs {user_credentials()}: run claude and /login first")
        if args.parallel > 1:
            print("WARNING: parallel isolated runs share one refresh token and can invalidate each "
                  "other's; you may need to run /login", file=sys.stderr)

    if args.dry_run:
        for case in cases:
            print(f"{case}: {scaffold(case)}")
            print(subprocess.list2cmdline(claude_command()))
            print(f"stdin: {read_prompt(case)}")
        return 0

    failed = False
    print(HEADER, flush=True)
    with ThreadPoolExecutor(max_workers=max(1, args.parallel)) as pool:
        jobs = {pool.submit(run_case, c, args.out.resolve(), args.isolated, extra_skills): c for c in cases}
        pending = list(jobs)
        try:
            while pending:
                # sleep, not as_completed: Ctrl+C interrupts it at once, also on Windows
                time.sleep(0.2)
                for job in [j for j in pending if j.done()]:
                    pending.remove(job)
                    failed = report(jobs[job], job) or failed
        except KeyboardInterrupt:
            pool.shutdown(wait=False, cancel_futures=True)
            raise
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
