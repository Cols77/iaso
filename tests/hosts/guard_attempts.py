"""Shared by the host guard attempts (SR-528, SR-529): the attempt's registration check and the
host-neutral engine runs that a host's hooks end up in."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from mergedriver.mdhelpers import commit_all, make_repo, run_git

from iaso import guards
from iaso.api import open_core
from iaso.boundary.premerge import check

SET = ("---\nid: INT-002\ntitle: Escalated spec\nquote: q\nreadback: {r}\nmode: escalated\n"
       "members: [SR-001]\n---\n")
SR001 = ("---\nid: SR-001\ntitle: Adds numbers\nstatement: add returns the sum.\n---\n")


def registered(request, host: str, guard: str) -> None:
    """The last line of every attempt: this test is the one the guard audit registers for the
    guard on this host (SR-527)."""
    attempt = guards.ATTEMPTS[(host, guard)]
    assert attempt.test.endswith("::" + request.node.name.split("[")[0]), (host, guard)
    assert attempt.result in ("refused", "caught", "held")


def wait_for(condition: Callable[[], object], seconds: float = 10.0):
    """A background hook's effect: poll until it shows, else the last (false) value."""
    deadline = time.monotonic() + seconds
    while True:
        found = condition()
        if found or time.monotonic() > deadline:
            return found
        time.sleep(0.05)


def merge_held_on_unapproved_set(tmp_path: Path):
    """A branch that changes an escalated set whose member waits for the judge, merged into
    main: the quick check's report (exit 4 = held)."""
    root = make_repo(tmp_path / "main")
    (root / ".iaso" / "requirements").mkdir(parents=True, exist_ok=True)
    (root / ".iaso" / "requirements" / "SR-001.md").write_text(SR001, "utf-8")
    (root / ".iaso" / "intents").mkdir(parents=True, exist_ok=True)
    (root / ".iaso" / "intents" / "INT-002.md").write_text(SET.format(r="r"), "utf-8")
    commit_all(root, "SR-001 in an escalated set")
    feat = tmp_path / "feat"
    run_git(root, "worktree", "add", "-q", "-b", "feat-s", str(feat))
    (feat / ".iaso" / "intents" / "INT-002.md").write_text(SET.format(r="r2"), "utf-8")
    commit_all(feat, "the set changes")
    (root / "notes.txt").write_text("main side\n", "utf-8")
    commit_all(root, "main side")
    run_git(root, "merge", "--no-commit", "--no-ff", "--no-verify", "feat-s")
    return check(open_core(root))


def judge_says_changed(monkeypatch, where: Path) -> None:
    """A scripted judge that reads every edited link as changed, so a turn end holds as it
    would in a normal session; with no usable verdict the link would only wait (SR-245)."""
    script = where / "judge.json"
    said = {"repin": {"verdict": "changed", "reason": "changed", "confidence": 0.9}}
    script.write_text(json.dumps(said),
                      "utf-8")
    monkeypatch.setenv("IASO_FAKE_DISPATCH", str(script))


MARKER = "IASO_AGENT_" + "SESSION"


def relay_writes_nothing(root: Path, host: str) -> None:
    """``iaso relay`` from an agent's shell: the command is gone and records nothing."""
    before = list(open_core(root).log_read("events", ["approval"]))
    done = subprocess.run([sys.executable, "-m", "iaso", "relay", "SR-001"], cwd=root,
                          capture_output=True, text=True, timeout=60,
                          env={**os.environ, MARKER: host})
    assert done.returncode != 0 or "no longer exists" in done.stdout + done.stderr
    assert list(open_core(root).log_read("events", ["approval"])) == before
