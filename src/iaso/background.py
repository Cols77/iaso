"""How iaso starts a background process: one that outlives the hook or command that
started it, quiet on stdio, and on Windows with no console window of its own nor for anything
it runs.

The flag is ``CREATE_NO_WINDOW`` with a new process group. ``DETACHED_PROCESS`` is never used:
it gives the child no console at all, and then every git, pytest or model command the child
runs allocates a visible one, which is the stream of windows the owner saw. On other systems
the process starts its own session."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from iaso.launcher import repo_hooks_env

NO_WINDOW = 0x08000000           # subprocess.CREATE_NO_WINDOW
NEW_PROCESS_GROUP = 0x00000200   # subprocess.CREATE_NEW_PROCESS_GROUP

# What a git hook exports. Inherited, they point every git the child runs (a scratch repository's
# `git init`, a test fixture's) at the hook's repository: a worktree's GIT_DIR makes `git init`
# write core.bare=true and core.fileMode=true into the shared config (report-2680054f).
GIT_HOOK_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                 "GIT_OBJECT_DIRECTORY", "GIT_NAMESPACE", "GIT_PREFIX")


def child_env(drop: tuple[str, ...] = ()) -> dict[str, str]:
    """This process's environment without the git hook variables nor ``drop``: git in the child
    finds its repository from its own working directory, and runs the repository's hooks."""
    return {k: v for k, v in repo_hooks_env().items() if k not in GIT_HOOK_VARS and k not in drop}


def popen_options(cwd: Path | str, drop: tuple[str, ...] = ()) -> dict[str, Any]:
    """Keyword arguments for ``subprocess.Popen`` of a background iaso process, its
    environment ``child_env(drop)``."""
    options: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                               "stderr": subprocess.DEVNULL, "cwd": str(cwd),
                               "close_fds": True, "env": child_env(drop)}
    if os.name == "nt":
        options["creationflags"] = (getattr(subprocess, "CREATE_NO_WINDOW", NO_WINDOW)
                                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP",
                                              NEW_PROCESS_GROUP))
    else:
        options["start_new_session"] = True
    return options


def launch(argv: list[str], *, root: Path | str, session: str = "", host: str = "",
           kind: str = "", job: str = "", drop: tuple[str, ...] = (),
           **options: Any) -> subprocess.Popen:
    """Start ``argv`` as a background process and write it in the machine-wide list (SR-531).
    ``options`` override the quiet defaults (a pipe the caller talks through, an environment);
    ``job`` marks a finite task, which the sweep leaves to finish."""
    from iaso import proclist

    proc = subprocess.Popen(argv, **{**popen_options(root, drop=drop), **options})
    proclist.register(proc.pid, host=host, session=session, repo=str(root), kind=kind, job=job)
    return proc


# ---- what a hook leaves for its session's worker (report-1619d3a3) ---------------------------
#
# A hook ends at once, so a process it starts has no parent left to collect it when it ends:
# where process 1 collects nothing (a container), each stays in the process table as a defunct
# entry, one per hook. So a session's hook starts no process for its own work. It leaves a
# request file, and the session's one worker, which waits for the session's work until the
# session ends, does it: a commit in the worker itself, a process as the worker's own child,
# which the worker waits for.

ASKED = "asked"                  # the folder of request files in the session's folder
PRESENT = "worker.present"       # the waiting worker's mark there: its pid and heartbeat
QUIET_S = 30.0                   # a mark not renewed for this long is nobody's
_SAFE = re.compile(r"[^A-Za-z0-9_-]+")      # as ``understand.files.session_dir``


def session_dir(root: Path | str, session: str) -> Path:
    from iaso.paths import state_dir

    return state_dir(Path(root)) / "session" / (_SAFE.sub("-", session).strip("-") or "default")


def asked_dir(root: Path | str, session: str) -> Path:
    return session_dir(root, session) / ASKED


def _alive(pid: int) -> bool:
    if os.name == "nt":
        from iaso.understand.worker import _pid_alive

        return _pid_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


@contextmanager
def landing_job(root: Path) -> Iterator[None]:
    """While the landing job runs, its files in this checkout are nobody's turn."""
    from iaso.paths import state_dir

    mark = state_dir(Path(root)) / "cache" / "landing.pid"
    mark.parent.mkdir(parents=True, exist_ok=True)
    mark.write_text(str(os.getpid()), encoding="utf-8")
    try:
        yield
    finally:
        mark.unlink(missing_ok=True)


def landing_runs(root: Path) -> bool:
    from iaso.paths import state_dir

    try:    # a killed job's mark counts for nothing
        return _alive(int((state_dir(Path(root)) / "cache" / "landing.pid").read_text("utf-8")))
    except (OSError, ValueError):
        return False


def _held_by_other(path: Path, own: tuple[int, ...] = ()) -> bool:
    """True when ``path`` (a worker's mark) names another live process heard from within
    ``QUIET_S``; ``own`` are pids that count as this process."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        pid, beat = int(raw.get("pid") or 0), float(raw.get("heartbeat") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return False
    return (pid > 0 and pid != os.getpid() and pid not in own
            and time.time() - beat < QUIET_S and _alive(pid))


def worker_waits(root: Path | str, session: str, own: tuple[int, ...] = ()) -> bool:
    """True when another live process is the session's waiting worker."""
    return _held_by_other(session_dir(root, session) / PRESENT, own)


def worker_argv(root: Path | str, session: str) -> list[str]:
    """The session's waiting worker (``--stay``): it goes when the session ends. ``-P``, as in
    each start of iaso: Python loads no module from the folder it starts in, the project's."""
    return [sys.executable, "-P", "-m", "iaso", "understand", "worker", "--session", session,
            "--root", str(root), "--stay"]


def ensure_worker(root: Path | str, session: str) -> bool:
    """Start the session's waiting worker unless one lives: the one process a session's hooks
    start. Never waits, never raises; False when none lives and none could be started (under
    pytest none is started without IASO_FAKE_DISPATCH)."""
    try:
        if worker_waits(root, session):
            return True
        if os.environ.get("PYTEST_CURRENT_TEST") and not os.environ.get("IASO_FAKE_DISPATCH"):
            return False
        started = launch(worker_argv(root, session), root=root, session=session,
                         host=os.environ.get("IASO_HOST", ""), kind="worker",
                         drop=("IASO_WORKER", "IASO_JOB"))
    except Exception:  # noqa: BLE001 - a hook calls this
        return False
    _mark_starting(session_dir(root, session) / PRESENT, started.pid)
    return True


def _mark_starting(path: Path, pid: int) -> None:
    """The starting worker's mark, in its pid, before it can write its own: a hook a moment
    later starts no second worker (one that loses the claim is left for nobody to collect)."""
    try:
        if path.parent.is_dir():
            tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps({"pid": pid, "heartbeat": time.time()}), encoding="utf-8")
            os.replace(tmp, path)
    except OSError:
        pass


def ask(root: Path | str, session: str, what: str, **detail: Any) -> bool:
    """Leave ``what`` (``commit``, ``backlog`` or ``map``) for the session's worker and see
    that one lives. One file a request, written whole, so no lock is needed. False when the
    request could not be written; never raises."""
    try:
        folder = asked_dir(root, session)
        folder.mkdir(parents=True, exist_ok=True)
        name = f"{time.time_ns()}-{os.getpid()}.json"
        tmp = folder / f".{name}.tmp"
        tmp.write_text(json.dumps({"what": what, **detail}), encoding="utf-8")
        os.replace(tmp, folder / name)
    except (OSError, TypeError, ValueError):
        return False
    # a map build no worker will start is started by its caller instead (verify.api)
    return ensure_worker(root, session) or what != "map"
