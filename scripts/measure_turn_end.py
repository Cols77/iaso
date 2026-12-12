"""SR-554: print the resident memory of running iaso worker processes and the peak memory of
one turn end's background work (``after_stop``) on a scratch copy of this repository's
records. Usage: python scripts/measure_turn_end.py [repo]   (Linux; workers via /proc)."""

from __future__ import annotations

import os
import resource
import subprocess
import sys
import tempfile
from pathlib import Path

CHILD = """
import resource, sys
from pathlib import Path
from iaso.api import open_core
from iaso.understand import summary, worker
worker.start_detached = lambda root, session: None
core = open_core(Path(sys.argv[1]))
summary.queue_after_stop(core.root, "measure", {"turn_start": 1.0, "prompt_digest": "x"}, None)
summary.after_stop(core, "measure")
print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
"""


def worker_rss() -> list[tuple[int, int]]:
    """(pid, resident KB) of every process whose command line runs iaso's worker."""
    found = []
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            cmd = (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode()
            if "iaso" in cmd and "worker" in cmd:
                rss = next(int(line.split()[1]) for line in (proc / "status").read_text()
                           .splitlines() if line.startswith("VmRSS:"))
                found.append((int(proc.name), rss))
        except (OSError, StopIteration, ValueError):
            continue
    return found


def main() -> None:
    repo = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    for pid, kb in worker_rss():
        print(f"worker pid {pid}: {kb // 1024} MB resident")
    with tempfile.TemporaryDirectory() as scratch:
        copy = Path(scratch) / "repo"
        subprocess.run(["git", "clone", "-q", "--no-hardlinks", str(repo), str(copy)], check=True)
        env = {**os.environ, "PYTHONPATH": str(repo / "src")}
        out = subprocess.run([sys.executable, "-c", CHILD, str(copy)], env=env, check=True,
                             capture_output=True, text=True)
    print(f"after_stop peak: {int(out.stdout.split()[-1]) // 1024} MB (ru_maxrss, {resource.getpagesize()} B pages)")


if __name__ == "__main__":
    main()
