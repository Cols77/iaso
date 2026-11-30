"""report-f610d3e3, DEC-256: a requirement committed straight on the default branch (a loop's
records, written there before any of its code) is no delivery at the push."""

from __future__ import annotations

from pathlib import Path

import pytest
from merge_helpers import commit, git, project, repin_all, write

from iaso import approvals
from iaso.api import open_core
from iaso.boundary import merge_report
from iaso.capture import proof
from iaso.log import RECORDS_SUBJECT

pytestmark = pytest.mark.sr("SR-260")

NEW = "---\nid: {id}\ntitle: {title}\nstatement: It does a new thing.\n---\n"


def _main(repo: Path) -> None:
    project(repo)
    approvals.approve(open_core(repo), ["SR-001", "SR-002", "INT-001"])
    proof.set_plan(open_core(repo), "SR-001", "run the add command", "command", evaluator=True)
    commit(repo, "project")
    git(repo, "tag", "pushed")       # what the remote has


def _land(repo: Path, branch: str) -> None:
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "--no-verify", "-m", f"land {branch}", branch)


def _report(repo: Path, **kw):
    return merge_report(open_core(repo), "pushed", **kw)


def test_a_requirement_committed_straight_on_main_is_not_delivered(repo: Path) -> None:
    _main(repo)
    # another session's loop writes its requirement in main, before any of its code
    write(repo, ".iaso/requirements/SR-003.md", NEW.format(id="SR-003", title="Pictures"))
    commit(repo, f"{RECORDS_SUBJECT}\n\nSR: SR-329")
    # a landing that changes code only
    git(repo, "checkout", "-q", "-b", "feat")
    write(repo, "src/pkg/mod.py", "def add(a, b):\n    return b + a\n")
    repin_all(repo)
    commit(repo, "change add\n\nSR: SR-001")
    _land(repo, "feat")
    assert [p["id"] for p in _report(repo, run_full=False).proofs] == []
    # the loop's own branch lands: now its requirement is delivered and owes its proof
    git(repo, "checkout", "-q", "-b", "loop")
    write(repo, ".iaso/requirements/SR-003.md",
          NEW.format(id="SR-003", title="Pictures").replace("new thing", "new thing, shown"))
    write(repo, ".iaso/requirements/SR-004.md", NEW.format(id="SR-004", title="Tables"))
    commit(repo, "build the pictures\n\nSR: SR-003")
    _land(repo, "loop")
    assert sorted(p["id"] for p in _report(repo, run_full=False).proofs) == ["SR-003", "SR-004"]
