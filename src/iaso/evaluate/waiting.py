"""SR-726: wait for a proof check that runs on this machine with ``iaso evaluate wait``, never
with a loop of the agent's own (one that looked for the check's command line found itself and
never ended). Each check keeps one file: it touches it while it works and writes its lines there
when it ends. Who waits watches that file alone: a process id says nothing from inside a host's
sandbox, and the clock jumps when the machine sleeps."""

from __future__ import annotations

import contextlib
import json
import os
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from iaso.paths import state_dir
from iaso.progress import elapsed_text
from iaso.understand import files

LIMIT_S = 100.0     # a host's shell tool ends a command after two minutes by default
BEAT_S = 5.0
SILENT_S = 30.0     # not touched for so long while it was watched: ended
POLL_S = 1.0
GRACE_S = 5.0       # a check started in the same moment shows itself a little later
OLD_S = 86400.0
STARTED = ("iaso: the evaluator checks {ids}. If this runs in the background, wait for it with: "
           "iaso evaluate wait (never with a loop of your own)")
RUNNING = ("iaso: still running: the check of {ids}. Run iaso evaluate wait again; do not start "
           "it a second time")
ENDED = ("iaso: the check of {ids} ended without a verdict (it was stopped or it crashed): start "
         "it again with iaso evaluate proof {ids}")
LAST = "iaso: no proof check runs now; the last one, of {ids}, ended {ago} ago and said:\n{said}"
NONE = ("iaso: no proof check runs here and none left an answer; iaso show SR-### says what the "
        "last one found")


def _runs(root: Path) -> dict[Path, tuple[dict[str, Any], float]]:
    """Each check's file with what it holds and when it was touched."""
    out = {}
    for path in sorted((state_dir(Path(root)) / "cache" / "proof-checks").glob("*.json")):
        with contextlib.suppress(OSError, ValueError):      # gone meanwhile
            out[path] = (json.loads(path.read_text(encoding="utf-8")), path.stat().st_mtime)
    return out


def start(root: Path, ids: Sequence[str]) -> Callable[[str, int], None]:
    """Say that a check of ``ids`` runs; the returned call says how it ended. A process that
    dies first leaves a file nobody touches any more."""
    for old, (run, touched) in _runs(root).items():
        if "said" in run or run.get("ids") == list(ids) or time.time() - touched > OLD_S:
            old.unlink(missing_ok=True)
    path = state_dir(Path(root)) / "cache" / "proof-checks" / f"{uuid.uuid4().hex}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    files.write_json_atomic(path, {"ids": list(ids)})
    over = threading.Event()

    def beat() -> None:
        while not over.wait(BEAT_S):
            with contextlib.suppress(OSError):
                os.utime(path)

    threading.Thread(target=beat, daemon=True).start()

    def end(said: str, code: int) -> None:
        over.set()
        files.write_json_atomic(path, {"ids": list(ids), "said": said, "code": code})

    return end


def wait(root: Path, seconds: float = LIMIT_S) -> tuple[str, int]:
    """What the checks of this checkout said once all have ended, or that they still run (3)
    after ``seconds``; that only of one seen at work, so a dead one is never waited for twice.
    An answer that was there already is given as an old one, and only when no new check shows."""
    begun = time.monotonic()
    last: dict[Path, tuple[float, float]] = {}      # when touched, and when that was first seen
    working: set[Path] = set()
    while True:
        now, runs = time.monotonic(), _runs(root)
        silent, still = [], []
        for path, (run, touched) in runs.items():
            if "said" in run:
                continue
            if path not in last or last[path][0] != touched:
                if path in last:
                    working.add(path)
                last[path] = (touched, now)
            (still if now - last[path][1] < SILENT_S else silent).append(path)
        if not still and (last or now - begun >= GRACE_S):
            break
        if still and now - begun >= seconds and working.issuperset(still):
            return "\n".join(RUNNING.format(ids=" ".join(runs[p][0]["ids"])) for p in still), 3
        time.sleep(POLL_S)
    for path in silent:
        path.unlink(missing_ok=True)
    said = []
    for run, touched in runs.values():
        ids = " ".join(run["ids"])
        text = run.get("said") or ENDED.format(ids=ids)
        said.append(text if last else LAST.format(
            ids=ids, ago=elapsed_text(time.time() - touched), said=text))
    return "\n".join(said) or NONE, max((run.get("code", 1) for run, _ in runs.values()), default=1)
