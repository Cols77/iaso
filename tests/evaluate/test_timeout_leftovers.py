"""report-5b13d05e: an evaluator call that runs out of time ends what it started too."""
import os
import signal
import subprocess
import sys
import time

import pytest

from iaso.evaluate import proctree, run
from iaso.understand.worker import _pid_alive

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


# as Claude runs its commands: each in a session of its own, and one whose parent has ended
OWN_SESSION = """import pathlib, subprocess, sys, time
quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
wait = [sys.executable, "-c", "import time; time.sleep(120)"]
own = subprocess.Popen(wait, start_new_session=True, **quiet)
between = "import subprocess, sys; print(subprocess.Popen(sys.argv[1:], start_new_session=True, " \\
          "stdin=-3, stdout=-3, stderr=-3).pid)"
orphan = subprocess.run([sys.executable, "-c", between, *wait], capture_output=True, text=True)
pathlib.Path("pids").write_text(f"{own.pid} {orphan.stdout}")
time.sleep(120)
"""


def test_a_command_in_a_session_of_its_own_is_ended_too(tmp_path):
    """Ending the agent's process group would leave both of them running."""
    bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    pids: list[int] = []
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            proctree.run([sys.executable, "-c", OWN_SESSION], cwd=tmp_path, timeout=10)
        pids = [int(pid) for pid in (tmp_path / "pids").read_text().split()]
        if sys.platform != "linux":     # elsewhere nothing links a process to a parent that ended
            os.kill(pids.pop(), signal.SIGTERM)
        deadline = time.monotonic() + 5
        while any(map(_going, pids)) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert not [pid for pid in pids if _going(pid)]
        assert bystander.poll() is None     # only what the call started
    finally:
        bystander.kill()
        bystander.wait()
        for pid in filter(_going, pids):
            os.kill(pid, signal.SIGTERM)


def _going(pid: int) -> bool:
    return _pid_alive(pid) if sys.platform == "win32" else _running(pid)
