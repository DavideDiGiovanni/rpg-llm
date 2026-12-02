"""Offer a safe Git update before an interactive launch."""

import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SKIP_UPDATE = "RPG_SKIP_UPDATE"
# mondi/ holds the worlds until the app moves them to worlds/.
PROTECTED_PATHS = {b"worlds", b"mondi", b".trash", b".local", b"config/settings.json"}
# The instructions for agents that build worlds are part of the app, though they live in worlds/.
APP_PATHS = {b"worlds/agents.md", b"worlds/claude.md", b"mondi/agents.md", b"mondi/claude.md"}


def offer_update() -> bool:
    if os.environ.get(SKIP_UPDATE) == "1" or not sys.stdin.isatty():
        return False
    if not (ROOT / ".git").exists():
        return False

    environment = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")

    def git(*args: str, timeout: int | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", "-c", "submodule.recurse=false", *args],
            cwd=ROOT,
            check=False,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
        )

    def clean_checkout() -> bool:
        status = git("status", "--porcelain=v1", "--untracked-files=no", "--ignore-submodules=none")
        return status.returncode == 0 and not status.stdout

    try:
        branch = git("symbolic-ref", "--quiet", "HEAD")
        if branch.returncode:
            return False
        name = os.fsdecode(branch.stdout.rstrip(b"\r\n")).removeprefix("refs/heads/")
        remote = git("config", "--get", f"branch.{name}.remote")
        remote_name = os.fsdecode(remote.stdout.rstrip(b"\r\n"))
        if remote.returncode or remote_name in {"", "."}:
            return False
        if (
            "GIT_SSH_COMMAND" not in environment
            and "GIT_SSH" not in environment
            and git("config", "--get", "core.sshCommand").returncode == 1
        ):
            environment["GIT_SSH_COMMAND"] = "ssh -o BatchMode=yes"
        if git("fetch", "--no-tags", "--no-recurse-submodules", "--", remote_name, timeout=8).returncode:
            return False

        head = git("rev-parse", "--verify", "HEAD")
        upstream = git("rev-parse", "--verify", "@{upstream}")
        if head.returncode or upstream.returncode or head.stdout == upstream.stdout:
            return False
        current, target = (commit.stdout.strip().decode("ascii") for commit in (head, upstream))
        if git("merge-base", "--is-ancestor", current, target).returncode:
            if git("merge-base", "--is-ancestor", target, current).returncode == 1:
                print("The local branch and its remote have diverged. Starting without updating.")
            return False

        if not clean_checkout():
            print("An update is available. Local Git changes must be resolved before updating.")
            return False

        changes = git("diff", "--name-only", "--no-renames", "-z", current, target, "--")
        if changes.returncode:
            return False
        for path in changes.stdout.lower().split(b"\0"):
            if path in APP_PATHS:
                continue
            if path == b"config" or any(
                path == protected or path.startswith(protected + b"/")
                for protected in PROTECTED_PATHS
            ):
                print("The update touches a protected local path. Starting without updating.")
                return False

        try:
            answer = input("An update is available. Would you like to update? [Y/n] ")
        except EOFError:
            return False
        if answer.strip().lower() not in {"", "y", "yes"}:
            return False

        if (
            git("symbolic-ref", "--quiet", "HEAD").stdout != branch.stdout
            or git("rev-parse", "--verify", "HEAD").stdout != head.stdout
            or not clean_checkout()
        ):
            print("The checkout changed while waiting for confirmation. Starting without updating.")
            return False

        result = git("merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", target)
        if result.returncode:
            print("Git could not apply the update. Starting without updating.")
            return False
    except (OSError, subprocess.TimeoutExpired):
        return False

    print("RPG LLM updated.", flush=True)
    return True


if __name__ == "__main__":
    sys.exit(0 if offer_update() else 1)
