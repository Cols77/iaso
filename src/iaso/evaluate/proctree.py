"""Run a host's agent so that one that runs out of time leaves nothing running (report-5b13d05e).

``subprocess.run`` ends only the process it started; the agent's own commands (its test runs) go
on. Here they are all ended when the time runs out. The agent stays in iaso's process group, so
Ctrl-C and a kill of the whole group still reach it."""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

# inherited by everything the call starts: on Linux it still names a process whose parent ended
MARKER = "IASO_CALL_TREE"


def run(argv: Sequence[str], *, input: str | None = None, timeout: float | None = None,
        env: dict[str, str] | None = None, **options: Any) -> subprocess.CompletedProcess[str]:
    """``subprocess.run`` with captured UTF-8 text, ending the whole tree on a timeout."""
    mark = uuid.uuid4().hex
    env = {**(os.environ if env is None else env), MARKER: mark}
    with subprocess.Popen(argv, stdin=subprocess.PIPE if input is not None else None,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                          encoding="utf-8", env=env, **options) as process:
        try:
            out, err = process.communicate(input, timeout=timeout)
        except subprocess.TimeoutExpired:
            _end_tree(process, mark)
            raise
        except BaseException:   # as subprocess.run: only the process it started
            process.kill()
            raise
    return subprocess.CompletedProcess(argv, process.returncode, out, err)


def _end_tree(process: subprocess.Popen[str], mark: str) -> None:
    if os.name == "nt":     # /T follows the parent links, so before the parent is gone
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):   # the kill below stays
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)],
                           capture_output=True, check=False, timeout=30)
    else:
        # stop each one before looking again: a stopped process starts no more, and keeps its
        # children's parent link
        stopped: set[int] = set()
        while found := _members(process.pid, mark) - stopped:
            for pid in found:
                _signal(pid, signal.SIGSTOP)
            stopped |= found
        for pid in stopped:
            _signal(pid, signal.SIGKILL)
    process.kill()
    process.wait()


def _members(root: int, mark: str) -> set[int]:
    """``root``, the processes that carry the call's mark, and all their descendants."""
    parents = _parents()
    found = {root} | {pid for pid in parents if _marked(pid, mark)}
    while more := {pid for pid, parent in parents.items() if parent in found} - found:
        found |= more
    return found - {os.getpid()}


def _parents() -> dict[int, int]:
    """Each running process's parent: from /proc where it exists, else from ps."""
    parents: dict[int, int] = {}
    if Path("/proc/self/stat").exists():
        for stat in Path("/proc").glob("[0-9]*/stat"):
            try:    # the parent is the second field after the command's closing parenthesis
                parents[int(stat.parent.name)] = int(
                    stat.read_bytes().rsplit(b")", 1)[1].split()[1])
            except (OSError, IndexError, ValueError):
                continue
        return parents
    try:
        listed = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True,
                                timeout=10, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return parents
    for line in listed.splitlines():
        pid, parent = line.split()
        parents[int(pid)] = int(parent)
    return parents


def _marked(pid: int, mark: str) -> bool:
    try:
        return f"{MARKER}={mark}".encode() in Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:     # gone, another user's, or no /proc
        return False


def _signal(pid: int, number: int) -> None:
    try:
        os.kill(pid, number)
    except OSError:
        pass
