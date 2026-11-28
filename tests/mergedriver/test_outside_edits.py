"""An uncommitted record file the merge does not touch holds a merge into main (DEC-634:
each writer commits its own writes); a merge into a work branch only lists it."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso.api import open_core
from iaso.boundary.premerge import check
from mergedriver.mdhelpers import commit_all, ex, make_repo, record, run_git, write_record


@pytest.mark.parametrize(("into", "code"), [("main", 1), ("feat-x", 0)])
def test_edits_outside_the_merge_hold_main_only(tmp_path: Path, into: str, code: int) -> None:
    root = make_repo(tmp_path / "main")
    write_record(root, record("SR-001", "first", statement="One.", examples=[ex(1)]))
    entry = root / ".iaso" / "log" / "note.txt"
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text("one\n", encoding="utf-8")
    commit_all(root, "SR-001")
    wt = tmp_path / "wt"
    run_git(root, "worktree", "add", "-q", "-b", "feat-y", str(wt))
    (wt / "notes.txt").write_text("work\n", encoding="utf-8")
    commit_all(wt, "work")
    if into != "main":
        run_git(root, "switch", "-q", "-c", into)
    write_record(root, record("SR-002", "other", statement="Other.", examples=[ex(1)]))
    entry.write_text("one\ntwo\n", encoding="utf-8")   # a log entry never holds
    run_git(root, "merge", "--no-commit", "--no-ff", "feat-y")
    report = check(open_core(root))
    path = ".iaso/requirements/SR-002.md"
    assert report.exit == code, report.lines
    assert report.outside == (path,) and not report.unstaged
    assert any(path in line for line in report.lines), report.lines
