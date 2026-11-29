"""An uncommitted record file the merge does not touch holds a merge into main (DEC-634:
each writer commits its own writes); a merge into a work branch only lists it.
Proofs, studies, config and log entries never hold."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso.api import open_core
from iaso.boundary.premerge import check
from iaso.boundary.report import merge_report, render
from mergedriver.mdhelpers import commit_all, ex, make_repo, record, run_git, write_record


@pytest.mark.parametrize(("into", "code"), [("main", 1), ("feat-x", 0)])
def test_edits_outside_the_merge_hold_main_only(tmp_path: Path, into: str, code: int) -> None:
    root = make_repo(tmp_path / "main")
    write_record(root, record("SR-001", "first", statement="One.", examples=[ex(1)]))
    # not records: a log entry, a proof, a study and the config never hold
    others = [root / ".iaso" / name for name in
              ("config.yaml", "log/note.txt", "proofs/a.md", "studies/s.md")]
    for other in others:
        other.parent.mkdir(parents=True, exist_ok=True)
        if not other.exists():
            other.write_text("# one\n", encoding="utf-8")
    commit_all(root, "SR-001")
    wt = tmp_path / "wt"
    run_git(root, "worktree", "add", "-q", "-b", "feat-y", str(wt))
    (wt / "notes.txt").write_text("work\n", encoding="utf-8")
    commit_all(wt, "work")
    if into != "main":
        run_git(root, "switch", "-q", "-c", into)
    write_record(root, record("SR-002", "other", statement="Other.", examples=[ex(1)]))
    for other in others:
        other.write_text(other.read_text(encoding="utf-8") + "# two\n", encoding="utf-8")
    run_git(root, "merge", "--no-commit", "--no-ff", "feat-y")
    report = check(open_core(root))
    path = ".iaso/requirements/SR-002.md"
    assert report.exit == code, report.lines
    assert path in report.outside and len(report.outside) == 5 and not report.unstaged
    holds = [line for line in report.lines if "holds the merge" in line]
    assert [path in line for line in holds] == ([True] if code else []), report.lines
    assert any(path in line for line in report.lines) == bool(code), report.lines  # SR-374 EX-6
    assert not any("proofs/a.md" in line for line in report.lines), report.lines
    full = render(merge_report(open_core(root), into, run_full=False))
    assert any(path in line for line in full), full
