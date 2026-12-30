"""A git call ended by a hook's time limit leaves no index.lock behind (report-07d65376)."""

from __future__ import annotations

import ast
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import iaso
from iaso import gitrun, log, merge, timebox
from iaso.awareness import publish
from iaso.hosts.claude_code import edit_check
from iaso.understand import worker
from tests.conftest import git

# git commands that never write or refresh the index, however they are ended
READ_ONLY = {"archive", "cat-file", "check-ignore", "config", "ls-files", "ls-remote",
             "ls-tree", "merge-base", "merge-tree", "rev-parse", "show"}


def _publish(root, monkeypatch):
    monkeypatch.setattr(publish, "GIT_TIMEOUT_S", 2.0)
    # not ``status``: it refreshes before it takes the lock, so the filter below never stalls it
    publish._git(root, "diff", "--name-only", "HEAD")


def _worker_job(root, monkeypatch):
    """The worker's limit on a job is a timer that raises, whatever git's own timeout is."""
    monkeypatch.setattr(worker, "ALARM_GRACE_S", 0.0)
    try:
        with worker._limited(time.monotonic() + 2.0):
            gitrun.run(["git", "diff", "--name-only", "HEAD"], cwd=root, capture_output=True,
                       timeout=60)
    except worker._Overtime:
        pass


def _after_shell(root, monkeypatch):
    monkeypatch.setattr(edit_check, "WAIT_S", 2.0)
    (root / ".iaso").mkdir()
    edit_check.after_shell(root, "s", {"cwd": str(root), "tool_input": {"command": "ls"}})


@pytest.mark.skipif(os.name == "nt", reason="Windows has no signal git could catch: the lock "
                                           "can still stay behind there (gitrun)")
@pytest.mark.parametrize("call", [
    lambda root, _: log._run_git(root, "diff", "--name-only", "HEAD"),
    lambda root, _: merge._git(SimpleNamespace(root=root), "diff", "--name-only", "HEAD"),
    _publish,
    _after_shell,
    _worker_job,
], ids=["log", "merge", "publish", "after_shell", "worker_job"])
def test_git_ended_by_time_limit_leaves_no_index_lock(tmp_path, monkeypatch, call):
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
            call(root, monkeypatch)
        except Exception:   # being out of time may be reported as an error
            pass

    assert stalled.exists(), "git never reached the step where it holds the index lock"
    assert not (root / ".git" / "index.lock").exists()


def _may_touch_index(argv: ast.expr) -> bool:
    """Whether ``argv``, written as ``["git", ...]``, may name a command not in READ_ONLY."""
    if not (isinstance(argv, ast.List) and argv.elts
            and isinstance(argv.elts[0], ast.Constant) and argv.elts[0].value == "git"):
        return False
    words = iter(argv.elts[1:])
    for word in words:
        if not isinstance(word, ast.Constant):
            return True     # *args: any command
        if word.value in ("-C", "-c"):
            next(words, None)
        elif not str(word.value).startswith("-"):
            return word.value not in READ_ONLY
    return True


def test_no_timed_git_call_that_may_lock_the_index_is_killed_outright():
    source = Path(iaso.__file__).parent
    found = []
    for path in sorted(source.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and node.args
                    and ast.unparse(node.func).startswith("subprocess.")
                    and any(k.arg == "timeout" for k in node.keywords)
                    and _may_touch_index(node.args[0])):
                found.append(f"{path.relative_to(source).as_posix()}:{node.lineno}")
    assert found == [], "use iaso.gitrun.run for these"
