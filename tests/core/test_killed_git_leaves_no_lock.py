"""A git call ended by a hook's time limit leaves no index.lock behind (report-07d65376)."""

from __future__ import annotations

import os
import time
from types import SimpleNamespace

import pytest

from iaso import log, merge, timebox
from tests.conftest import git


@pytest.mark.parametrize("call", [
    lambda root: log._run_git(root, "diff", "--name-only", "HEAD"),
    lambda root: merge._git(SimpleNamespace(root=root), "diff", "--name-only", "HEAD"),
], ids=["log", "merge"])
def test_git_ended_by_time_limit_leaves_no_index_lock(tmp_path, call):
    root = tmp_path / "work"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    tracked = root / "a.txt"
    tracked.write_text("same\n")
    git(root, "add", "a.txt")
    git(root, "commit", "-qm", "one")

    # A clean filter that stalls only while git holds the index lock, so that the time limit
    # always ends git at that moment. It notes that it did.
    stalled = tmp_path / "stalled"
    git(root, "config", "filter.stall.clean",
        f"if [ -e '{root}/.git/index.lock' ]; then : > '{stalled}'; "
        "sleep 8 >/dev/null 2>&1; fi; cat")
    (root / ".git" / "info").mkdir(exist_ok=True)
    (root / ".git" / "info" / "attributes").write_text("a.txt filter=stall\n")
    past = time.time() - 1000
    os.utime(tracked, (past, past))   # same content, stale stat: git refreshes the index

    with timebox.until(2.0):
        try:
            call(root)
        except Exception:   # being out of time may be reported as an error
            pass

    assert stalled.exists(), "git never reached the step where it holds the index lock"
    assert not (root / ".git" / "index.lock").exists()
