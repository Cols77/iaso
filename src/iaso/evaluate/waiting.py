"""SR-726: ``iaso evaluate proof`` starts a check as a process of its own, waits for it within a
host's usual limit for one command, and run again goes on with the same check until its answer
was given. So an agent has nothing to put in the background and no loop to write: one it wrote
looked for the check's command line, found itself and never ended.

Each set of requirements has one file: the check touches it while it works and writes its lines
there when it ends. Who waits watches that file alone: a process id says nothing from inside a
host's sandbox, and the clock jumps when the machine sleeps."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sys
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from iaso.debug import _locked
from iaso.heavy import common_dir
from iaso.paths import state_dir
from iaso.progress import elapsed_text
from iaso.understand import files

LIMIT_S = 60.0      # a host's shell tool ends a call after two minutes by default, and agents put
#                     another command (a commit) in the same call
BEAT_S = 5.0
SILENT_S = 30.0     # not touched for so long while it was watched: ended
POLL_S = 0.5
OLD_S = 86400.0     # an answer nobody read for a day is not worth giving
RUNNING = ("iaso: still running: the check of {ids}. Run the same command again, alone in its "
           "call, not in the background and not in a loop: it waits by itself, goes on with "
           "this check and starts no other")
DIED = ("iaso: the check of {ids} ended without a verdict (it was stopped or it crashed{why}). "
        "Run the same command again: it starts a new one")
EARLIER = ("iaso: this check ended {ago} ago, its answer was not read yet; run the same command "
           "again for a new check")
READ_ONLY = ("iaso: no check was started: git's folder can't be written here ({git}), so its "
             "verdict would be lost. Codex's sandbox keeps it read-only: run this command outside "
             "the sandbox")
# a sandbox whose first process ends everything in it once the command returns: Codex's on Linux
# (seen with 0.180), and bubblewrap's own
SANDBOXES = ("codex", "bwrap")


def _file(root: Path, ids: Sequence[str]) -> Path:
    name = hashlib.sha256(" ".join(sorted(set(ids))).encode()).hexdigest()[:16]
    return state_dir(Path(root)) / "cache" / "proof-checks" / f"{name}.json"


def _read(path: Path) -> tuple[dict[str, Any], float]:
    """What the check left and when it was touched; an empty one is nobody's."""
    try:
        return json.loads(path.read_text(encoding="utf-8")), path.stat().st_mtime
    except (OSError, ValueError):
        return {}, 0.0


def _ends_with_the_command() -> bool:
    try:
        return Path("/proc/1/comm").read_text(encoding="utf-8").startswith(SANDBOXES)
    except OSError:
        return False


def start(root: Path, ids: Sequence[str], options: Sequence[str]) -> None:
    from iaso.background import launch

    path = _file(root, ids)
    with path.with_suffix(".log").open("wb") as log:
        launch([sys.executable, "-P", "-m", "iaso", "evaluate", "proof-run", *ids, "--root",
                str(root), *options], root=root, kind="proof-check", job=" ".join(ids),
               stdout=log, stderr=log)


def run(root: Path, ids: Sequence[str], work: Callable[[], tuple[str, int]]) -> int:
    """The check's own process: ``work`` with a sign of life beside it, then its answer."""
    path, over = _file(root, ids), threading.Event()

    def beat() -> None:
        while True:
            with contextlib.suppress(OSError):
                os.utime(path)
            if over.wait(BEAT_S):
                return

    threading.Thread(target=beat, daemon=True).start()
    said, code = work()
    over.set()
    files.write_json_atomic(path, {"ids": list(ids), "said": said, "code": code})
    return code


def check(root: Path, ids: Sequence[str], options: Sequence[str] = (),
          seconds: float = LIMIT_S) -> int:
    """Print what the check of ``ids`` says and return its code, or 3 when it still works after
    ``seconds``. It joins one that works, gives an answer nobody read, else starts one."""
    git = common_dir(Path(root))
    if git.is_dir() and not os.access(git, os.W_OK):
        print(READ_ONLY.format(git=git))
        return 2
    path = _file(root, ids)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _locked(path):     # the same call from two shells starts one check
        found, touched = _read(path)
        if not found or found.get("read") or ("said" in found and time.time() - touched > OLD_S):
            # where one died, the next is not left alone: whatever ends it, ends it in sight
            found = {"ids": list(ids), "stay": bool(found.get("died"))}
            files.write_json_atomic(path, found)
            start(root, ids, options)
    if found.get("stay") or _ends_with_the_command():
        seconds = float("inf")
    if "said" in found:
        print(EARLIER.format(ago=elapsed_text(time.time() - touched)))
    begun = since = time.monotonic()
    seen: list[float] = []
    while "said" not in (found := (got := _read(path))[0]):
        now = time.monotonic()
        if got[1] not in seen[-1:]:
            seen, since = [*seen[-1:], got[1]], now
        if not found or found.get("died") or now - since >= SILENT_S:
            found = {**found, "ids": list(ids), "died": True}
            break
        if now - begun >= seconds and len(seen) > 1:    # seen at work: not a dead one
            print(RUNNING.format(ids=" ".join(ids)))
            return 3
        time.sleep(POLL_S)
    if "said" in found:
        print(found["said"], flush=True)
    else:
        with contextlib.suppress(OSError, IndexError):
            last = path.with_suffix(".log").read_text("utf-8", "replace").splitlines()[-1]
            found["why"] = f": {last.strip()[:200]}"
        print(DIED.format(ids=" ".join(ids), why=found.get("why", "")), flush=True)
    with _locked(path):     # given: the same command starts a new check from now on
        if _read(path) == got or _read(path)[0].get("died"):
            files.write_json_atomic(path, {**found, "read": True})
    return int(found.get("code", 1))
