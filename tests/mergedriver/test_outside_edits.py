"""An edit in main's checkout that the merge does not touch is listed by the quick check,
never a hold."""

from __future__ import annotations

from pathlib import Path

from iaso.api import open_core
from iaso.boundary.premerge import check
from iaso.boundary.report import merge_report, render
from mergedriver.mdhelpers import commit_all, ex, make_repo, record, run_git, write_record


def test_edits_outside_the_merge_are_listed_not_held(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "main")
    write_record(root, record("SR-001", "first", statement="One.", examples=[ex(1)]))
    commit_all(root, "SR-001")
    wt = tmp_path / "wt"
    run_git(root, "worktree", "add", "-q", "-b", "feat-y", str(wt))
    (wt / "notes.txt").write_text("work\n", encoding="utf-8")
    commit_all(wt, "work")
    write_record(root, record("SR-002", "other", statement="Other.", examples=[ex(1)]))
    run_git(root, "merge", "--no-commit", "--no-ff", "feat-y")
    report = check(open_core(root))
    assert report.exit == 0, report.lines
    assert report.outside == (".iaso/requirements/SR-002.md",) and not report.unstaged
    path = ".iaso/requirements/SR-002.md"
    assert not any(path in line for line in report.lines), report.lines  # SR-374 EX-6
    full = render(merge_report(open_core(root), "main", run_full=False))
    assert f"  {path}" in full, full
