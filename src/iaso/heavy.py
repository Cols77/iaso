"""SR-386: the one-heavy-job lock, taken by iaso's heavy commands themselves.

``<git common dir>/iaso-heavy.lock``, created exclusively, shared by every session and
worktree. Line 1 says what the job is (people and scripts cat it); line 2 is ``pid <n>``.
Waiters take it in the order they came: each holds a ticket in ``iaso-heavy.queue/``.
``iaso heavy -- <command...>`` runs any command under it.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

HEAVY_WAIT_S = float(os.environ.get("IASO_HEAVY_WAIT_S") or 1.0)
LEFT_S = 3600.0     # a sandboxed job takes an older lock for one left behind
HELD = "IASO_HEAVY_HELD"
_TURNS = threading.RLock()      # SR-388: threads of one process take turns too


def common_dir(cwd: Path) -> Path:
    out = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=cwd, capture_output=True,
                         text=True, encoding="utf-8", check=True).stdout.strip()
    return Path(cwd, out)


def _holder(lock: Path) -> tuple[str, int | None]:
    """What the lock says the job is, and the pid of its holder (None: none written)."""
    try:
        lines = lock.read_text(encoding="utf-8").splitlines()
    except OSError:
        return "", None
    pid = lines[1].split() if len(lines) > 1 else []
    return (lines[0] if lines else ""), (int(pid[1]) if len(pid) == 2 and pid[0] == "pid"
                                         and pid[1].isdigit() else None)


def _age(lock: Path) -> float:
    try:
        return time.time() - lock.stat().st_mtime
    except OSError:
        return float("inf")


def _dead(pid: int | None) -> bool:
    # shortcut: a lock with no pid line is only waited for
    if pid is None:
        return False
    from iaso.understand.worker import _pid_alive  # asks Windows without signalling

    return not _pid_alive(pid)


@contextlib.contextmanager
def heavy(cwd: Path, what: str) -> Iterator[None]:
    """The lock of ``_heavy``, one thread of the process at a time (the same thread may go in
    again)."""
    with _TURNS, _heavy(cwd, what):
        yield


TMP_FLOOR_GB = 1   # the temp folder is often a small tmpfs: a lower floor than the disk's


class SpaceShort(RuntimeError):
    """report-dadc31d7: a heavy job does not start when the disk or the temp folder is short."""


def _check_space(cwd: Path, what: str) -> None:
    import shutil
    import tempfile

    if os.environ.get("IASO_SKIP_SPACE_CHECK"):    # the tests run on whatever disk they have
        return
    from iaso import selfdebug  # the disk floor of SR-402, one number for both (DEC-495)

    for where, floor in ((Path(cwd), selfdebug.FLOOR_GB), (Path(tempfile.gettempdir()),
                                                         TMP_FLOOR_GB)):
        free = shutil.disk_usage(where).free / 1e9
        if free < floor:
            raise SpaceShort(f"{' '.join(what.split())} not started: only {free:.1f} GB free on "
                             f"{where} (the floor is {floor} GB); free some space, then run it "
                             "again")


def _first(ticket: Path) -> bool:
    """No living process has waited longer than ``ticket``'s (written again if it is gone);
    the tickets of processes that are gone are removed."""
    ticket.parent.mkdir(exist_ok=True)
    ticket.touch()
    for other in sorted(ticket.parent.iterdir()):
        if other.name >= ticket.name:
            break
        pid = other.name.rpartition("-")[2]
        if not (pid.isdigit() and _dead(int(pid))):
            return False
        other.unlink(missing_ok=True)
    return True


@contextlib.contextmanager
def _heavy(cwd: Path, what: str) -> Iterator[None]:
    """Hold the lock for the block: wait while another job holds it (saying once what for),
    take over a lock whose holder is gone. Does nothing under a holder (``IASO_HEAVY_HELD``)."""
    if os.environ.get(HELD):
        yield
        return
    _check_space(cwd, what)
    from iaso import gitfolder

    lock = common_dir(Path(cwd)) / "iaso-heavy.lock"
    told = False
    if gitfolder.closed(cwd):
        # shortcut: a sandboxed job (Codex) waits for the running one but holds no other back; a
        # write for it in ``gitfolder`` is the upgrade if two such jobs ever exhaust a machine
        while _age(lock) < LEFT_S:      # the sandbox does not show whether its holder runs
            if not told:
                print(f"iaso: waiting for {_holder(lock)[0] or 'another heavy job'}",
                      file=sys.stderr)
                told = True
            time.sleep(HEAVY_WAIT_S)
        yield
        return
    # report-4dab45ee: a job that releases and takes again at once queues behind the waiters
    ticket = lock.with_name("iaso-heavy.queue") / f"{time.time_ns():020d}-{os.getpid()}"
    try:
        while True:
            try:
                if not _first(ticket):
                    raise FileExistsError(lock)
                with open(lock, "x", encoding="utf-8") as fh:
                    fh.write(f"{' '.join(what.split())}\npid {os.getpid()}\n")
                break
            except (FileExistsError, PermissionError):
                job, pid = _holder(lock)
                if _dead(pid):
                    print(f"iaso: taking over the heavy lock of process {pid}, no longer "
                          f"running: {job}", file=sys.stderr)
                    if _holder(lock)[1] == pid:  # still the dead one: another taker may have won
                        lock.unlink(missing_ok=True)
                    continue
                if not told:
                    hand = "" if pid or not lock.exists() else (
                        " (a lock written by hand: if it is your own, run the command through "
                        "`iaso heavy --` or set IASO_HEAVY_HELD=1)")
                    print(f"iaso: waiting for {job or 'another heavy job'}{hand}", file=sys.stderr)
                    told = True
                time.sleep(HEAVY_WAIT_S)
    finally:
        ticket.unlink(missing_ok=True)
    os.environ[HELD] = "1"
    try:
        yield
    finally:
        del os.environ[HELD]
        lock.unlink(missing_ok=True)


def run(command: str, argv: list[str]) -> int:
    """``iaso heavy -- <command...>``: run it under the lock; exit with its exit code."""
    cmd = argv[1:] if argv[:1] == ["--"] else argv
    if not cmd or cmd[0] in ("-h", "--help"):
        print("usage: iaso heavy -- <command...>   run a command under the one-heavy-job lock")
        return 0 if cmd else 2
    try:
        with heavy(Path.cwd(), "iaso heavy: " + " ".join(cmd)):
            try:
                return subprocess.run(cmd).returncode
            except OSError as exc:
                print(f"iaso: {exc}", file=sys.stderr)
                return 127
    except SpaceShort as exc:
        print(f"iaso: {exc}", file=sys.stderr)
        return 3
