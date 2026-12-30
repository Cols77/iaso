"""Run a git call that has a time limit so that ending it leaves no index.lock behind
(case report-07d65376).

``subprocess.run`` ends a command that outlasts its timeout with SIGKILL; git then cannot
remove its lock, and the empty ``index.lock`` refuses the next commit. Here git is asked to
stop first (SIGTERM, on which it removes its locks) and killed only if it does not. The
timed git calls that may write or refresh the index go through ``run``. Standard library only.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Sequence
from typing import Any

STOP_GRACE_S = 0.5     # how long git gets to remove its locks and exit before it is killed


def run(argv: Sequence[str], *, timeout: float | None = None, input: Any = None,
        capture_output: bool = False, check: bool = False,
        **kwargs: Any) -> subprocess.CompletedProcess[Any]:
    """``subprocess.run``, except for how a call that runs out of time is ended. It raises
    ``TimeoutExpired`` as ``subprocess.run`` does."""
    # shortcut: Windows has no signal git could catch, so there the lock can still stay behind;
    # when that is seen, remove the lock this call made once its git is gone
    if timeout is None or os.name == "nt":
        return subprocess.run(argv, timeout=timeout, input=input, check=check,
                              capture_output=capture_output, **kwargs)
    if input is not None:
        kwargs["stdin"] = subprocess.PIPE
    if capture_output:
        kwargs["stdout"] = kwargs["stderr"] = subprocess.PIPE
    with subprocess.Popen(argv, **kwargs) as process:
        try:
            out, err = process.communicate(input, timeout=timeout)
        except BaseException:   # a time limit too: the worker's is a timer that raises
            _stop(process)
            raise
    done = subprocess.CompletedProcess(process.args, process.returncode, out, err)
    if check:
        done.check_returncode()
    return done


def _stop(process: subprocess.Popen[Any]) -> None:
    # waits for git to exit, not for its pipes to close: a filter git started can hold them
    process.terminate()
    try:
        process.wait(STOP_GRACE_S)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
