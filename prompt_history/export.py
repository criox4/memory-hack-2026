#!/usr/bin/env python3
"""Copy this project's Claude Code sessions (and their subagent folders) here, scrubbed.

    python3 prompt_history/export.py      # run from the repository root; safe to re-run

Nothing personal is written into this script: the name, home path and runtime key are read
from the machine at run time. Fails loudly if anything sensitive survives.
"""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = Path.home() / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(ROOT))
OUT = ROOT / "prompt_history" / "claude-code"

sample = "".join(p.read_text(errors="ignore") for p in (ROOT / "data").rglob("*") if p.is_file())
EMAIL = re.compile(r"(?<!\\)[A-Za-z0-9._%+\-…()]+@(?:gmail|googlemail|outlook|hotmail|yahoo|icloud|proton|protonmail)\.[a-z.]{2,}")
name = subprocess.run(["git", "config", "user.name"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
env = (ROOT / ".env").read_text() if (ROOT / ".env").exists() else ""
keys = [v.strip() for v in re.findall(r"^\w*API_KEY=(.{16,})$", env, re.M)]

PATTERNS = [
    (re.compile(r"sk-(?:or-v1-|ant-|proj-)?[A-Za-z0-9_\-]{20,}"), "[REDACTED_KEY]"),
    (re.compile(r"openrouter\.ai/workspaces/[A-Za-z0-9_\-/]+"), "openrouter.ai/[REDACTED_KEY_PAGE]"),
    (re.compile(r"org_[A-Za-z0-9]{20,}"), "[REDACTED_ID]"),
    (re.compile(r'((?:workspace|budget|organization)_id[\\"]*:[\\"]*)[A-Za-z0-9_\-]{20,}'), r"\1[REDACTED_ID]"),
    (re.compile(r"(?<![A-Z0-9-])[0-9A-Z]{5}(?:-[0-9A-Z]{5}){3}(?![A-Z0-9-])"), "[REDACTED_CODE]"),
]


def other_containers() -> list:
    """Names of Docker containers that belong to other projects on this machine."""
    try:
        out = subprocess.run(["docker", "ps", "-a", "--format", "{{.Names}}"], capture_output=True, text=True).stdout
    except OSError:
        return []
    ours = ("memory-hack", "jobstest", "memdev")
    return sorted((n for n in out.split() if not n.startswith(ours)), key=len, reverse=True)


OTHERS = other_containers()


def private_repos() -> list:
    """Names of private GitHub repos, minus ordinary words this project's own files use."""
    try:
        out = subprocess.run(["gh", "repo", "list", "--visibility", "private", "--limit", "500",
                              "--json", "name", "-q", ".[].name"], capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        sys.exit("cannot list private repos (is gh logged in?): do not commit")
    own = subprocess.run(["git", "grep", "-hI", "", "--", ".", ":!prompt_history", ":!session_logs"],
                         cwd=ROOT, capture_output=True, text=True, errors="ignore").stdout
    return [r for r in out.split() if not re.search(rf"\b{re.escape(r)}\b", own, re.I)]


PRIVATE = private_repos()


def scrub(text: str, local_parts: set) -> str:
    for key in keys:
        text = text.replace(key, "[REDACTED_KEY]")
    for pattern, new in PATTERNS:
        text = pattern.sub(new, text)
    for other in OTHERS:
        text = text.replace(other, "[other-container]")
    for repo in PRIVATE:
        text = re.sub(rf"(?:(?<=\\[ntr])|(?<![A-Za-z0-9_])){re.escape(repo)}(?![A-Za-z0-9_])", "[private-repo]", text, flags=re.I)
    text = EMAIL.sub(lambda m: m.group() if m.group() in sample else "[REDACTED_EMAIL]", text)
    for part in sorted(local_parts, key=len, reverse=True):
        found = re.escape(part)
        text = re.sub(rf"(?<=\\[ntr]){found}|(?<!\\){found}", "[REDACTED_EMAIL]", text)
    if name:
        for word in [name, *name.split()]:
            text = re.sub(re.escape(word), "[participant]", text, flags=re.I)
    home = str(Path.home())
    return text.replace(home, "/Users/user").replace(re.sub(r"[^A-Za-z0-9]", "-", home) + "-", "-Users-user-")


def sources():
    yield from SRC.glob("*.jsonl")
    yield from (p for p in SRC.glob("*/subagents/**/*") if p.is_file())


def main() -> int:
    files = sorted(sources())
    if not files:
        print("no session files found in", SRC)
        return 1
    # local parts of personal addresses, so a bare user name before the @ is removed too
    local_parts = {m.split("@")[0] for f in files for m in EMAIL.findall(f.read_text(errors="replace"))
                   if m not in sample and len(m.split("@")[0]) > 6 and "…" not in m}
    # and the letters-only stem, which shows up on its own in search patterns
    local_parts |= {m.group() for part in local_parts if (m := re.match(r"[A-Za-z]{7,}", part))}
    shutil.rmtree(OUT, ignore_errors=True)
    problems = 0
    for f in files:
        target = OUT / f.relative_to(SRC)
        target.parent.mkdir(parents=True, exist_ok=True)
        text = scrub(f.read_text(errors="replace"), local_parts)
        target.write_text(text)
        broken = 0
        if f.suffix == ".jsonl":
            for line in text.splitlines()[:-1]:  # the last line of a live session may be half written
                try:
                    json.loads(line)
                except ValueError:
                    broken += 1
        left = sum(text.count(k) for k in keys) + sum(len(p.findall(text)) for p, _ in PATTERNS[:1]) \
            + sum(m not in sample for m in EMAIL.findall(text)) + sum(len(re.findall(rf"(?<=\\[ntr]){re.escape(p)}|(?<!\\){re.escape(p)}", text)) for p in local_parts) \
            + (text.count(name) if name else 0)
        problems += broken + left
        print(f"{target.relative_to(ROOT)}  {len(text) / 1e6:.2f} MB  broken lines {broken}  leftovers {left}")
    print("OK" if not problems else f"{problems} PROBLEM(S): do not commit")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
