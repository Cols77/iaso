"""Time iaso's prompt, edit and stop hooks on a fresh small repository (SR-458).

usage: python scripts/time_hooks.py [--runs 20]
Each hook runs as `python -m iaso hook <event>` with its JSON on stdin, from a throwaway git
repository adopted by iaso; one line per hook: median and p95 in seconds.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
HOOKS = {"prompt": "prompt", "edit": "post-edit", "stop": "stop"}


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def fresh_repo(root: Path) -> None:
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "T")
    sys.path.insert(0, str(SRC))
    from iaso.commands import init_repo
    from iaso.paths import state_dir  # the guard has its own tests: off here

    init_repo(root)
    config = state_dir(root) / "config.yaml"
    old = config.read_text(encoding="utf-8") if config.exists() else ""
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(old + "\nmerge:\n  guard_main: false\n", encoding="utf-8")
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "start")


def once(root: Path, event: str) -> float:
    data = {"session_id": "timing", "cwd": str(root), "prompt": "add a function",
            "hook_event_name": event, "tool_name": "Edit",
            "tool_input": {"file_path": str(root / "a.py")}}
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    start = time.perf_counter()
    subprocess.run([sys.executable, "-m", "iaso", "hook", event], input=json.dumps(data),
                   cwd=root, env=env, capture_output=True, text=True, encoding="utf-8")
    return time.perf_counter() - start


def p95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=20, help="runs per hook (default 20)")
    runs = parser.parse_args().runs
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        fresh_repo(root)
        for name, event in HOOKS.items():
            times = [once(root, event) for _ in range(runs)]
            print(f"{name}: median = {statistics.median(times):.2f} s, p95 = {p95(times):.2f} s"
                  f" ({runs} runs)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
