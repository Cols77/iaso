"""SR-554 EX-3: memory of iaso's background processes when several sessions end an idle turn,
measured before the change (the default branch's code) and after it (this branch's code).

Usage (Linux, reads /proc): python .iaso/proofs/SR-554-measure.py <before-src> <after-src> [n]
Each side gets a fresh clone of this repository; n sessions (default 4) each end two turns.
The first turn's workers finish their upkeep by themselves; the second turn end has nothing
waiting. Both go through the real turn-end entry (summary.queue_after_stop), which starts the
real detached worker when it decides upkeep is due. 20 s after the second turn, the workers it
started in that clone are counted and their resident memory read, then stopped."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TURN = """
import sys
from pathlib import Path
from iaso.understand import summary
summary.queue_after_stop(Path(sys.argv[1]), sys.argv[2],
                         {"turn_start": 1.0, "prompt_digest": "x"}, None)
"""


def workers(clone: Path) -> list[tuple[int, int]]:
    """(pid, resident KB) of every iaso worker whose command line or cwd is in ``clone``."""
    found = []
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            cmd = (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode()
            cwd = os.readlink(proc / "cwd")
            mine = str(clone) in cmd or cwd.startswith(str(clone))
            if "iaso" in cmd and "worker" in cmd and mine:
                kb = next(int(x.split()[1]) for x in (proc / "status").read_text().splitlines()
                          if x.startswith("VmRSS:"))
                found.append((int(proc.name), kb))
        except (OSError, StopIteration, ValueError):
            continue
    return found


def side(label: str, src: Path, repo: Path, n: int) -> None:
    with tempfile.TemporaryDirectory() as scratch:
        clone = Path(scratch) / "repo"
        subprocess.run(["git", "clone", "-q", "--no-hardlinks", str(repo), str(clone)], check=True)
        env = {**os.environ, "PYTHONPATH": str(src)}
        first: set[int] = set()
        for turn in (1, 2):   # the first turn end of a session tells its marks; the 2nd is idle
            for i in range(n):
                subprocess.run([sys.executable, "-c", TURN, str(clone), f"measure-{i}"],
                               env=env, cwd=clone, check=True, capture_output=True, timeout=300)
            time.sleep(20)
            if turn == 1:     # let the first turn's upkeep finish by itself, then the idle one
                first = {pid for pid, _ in workers(clone)}
                deadline = time.time() + 600
                while workers(clone) and time.time() < deadline:
                    time.sleep(5)
        found = [(p, kb) for p, kb in workers(clone) if p not in first]   # started by turn 2
        total = sum(kb for _, kb in found) // 1024
        print(f"{label}: {n} idle (second) turn ends -> {len(found)} full background processes, "
              f"{total} MB resident" + "".join(f"\n  pid {p}: {kb // 1024} MB" for p, kb in found))
        for pid, _ in found:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass


def main() -> None:
    before, after = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    n = int(sys.argv[3]) if len(sys.argv) > 3 else 4
    repo = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True,
                               text=True, check=True).stdout.strip())
    side("before (default branch code)", before, repo, n)
    side("after (this branch's code)", after, repo, n)


if __name__ == "__main__":
    main()
