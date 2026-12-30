"""report-5b13d05e: an evaluator call that runs out of time ends what it started too."""
import os
import signal
import subprocess
import sys
import time

import pytest

from iaso.evaluate import run

# the agent: starts a long "test run" of its own, notes its pid, and outlives the time limit
AGENT = """#!{python}
import pathlib, subprocess, sys, time
tests = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
pathlib.Path("tests.pid").write_text(str(tests.pid))
time.sleep(120)
"""


def _running(pid: int) -> bool:
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)],
                           capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in agent is a shebang script")
def test_a_timed_out_evaluator_call_leaves_no_test_process(tmp_path):
    agent = tmp_path / "agent"
    agent.write_text(AGENT.format(python=sys.executable), encoding="utf-8")
    agent.chmod(0o755)
    pid = None
    try:
        got = run.claude_turn(str(agent), tmp_path, "check it", model="m", session_id=None,
                              system="s", timeout_s=10)
        assert got["capped"], got
        pid = int((tmp_path / "tests.pid").read_text())
        deadline = time.monotonic() + 5
        while _running(pid) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert not _running(pid), "the process the evaluator started is still running"
    finally:
        if pid is not None and _running(pid):
            os.kill(pid, signal.SIGKILL)
