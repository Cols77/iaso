"""report-6b5d0287: ``iaso status`` says "also being changed elsewhere: nothing" only when
it read every other worktree and branch and they hold nothing. A worktree nobody ran a
session in (commits made by hand, so no published list) and work linked to no record (new
tests) used to be invisible."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from awareness.gitrepo import commit_all, requirement, run_git
from awareness.scenario import setup
from iaso.api import open_core
from iaso.awareness.lines import status_data, status_section
from iaso.contracts import Overlap
from iaso.present import owner_text


def _cli_tests(root: Path) -> None:
    (root / "tests").mkdir(exist_ok=True)
    (root / "tests" / "test_cli.py").write_text("def test_cli():\n    pass\n", encoding="utf-8")


def test_nothing_is_said_when_every_other_place_holds_nothing(tmp_path: Path) -> None:
    main, _other = setup(tmp_path)
    assert status_section(open_core(main))[0] == owner_text.STATUS_NO_OVERLAPS


def test_status_reads_a_hand_committed_worktree_branch(tmp_path: Path) -> None:
    """Issue 006: the CLI tests sit on a worktree branch, committed by hand."""
    main, other = setup(tmp_path)
    _cli_tests(other)
    requirement(other, "SR-005", "relay checks", "A relay pins the stated group.")
    commit_all(other, "cli tests and the relay group, by hand")
    lines = status_section(open_core(main))
    assert owner_text.STATUS_NO_OVERLAPS not in lines
    assert lines[0] == owner_text.STATUS_OVERLAPS_HEADER
    assert any("SR-005" in line and "feat-x" in line and "(worktree " in line
               for line in lines), lines
    assert any("feat-x" in line and "tests/test_cli.py" in line
               and "linked to no record" in line for line in lines), lines
    data = status_data(open_core(main))
    assert ("SR-005", "feat-x") in {(o["record"], o["branch"]) for o in data["overlaps"]}
    assert data["unlinked"][0]["paths"] == ["tests/test_cli.py"]


def test_status_reads_a_branch_without_a_worktree_at_once(tmp_path: Path) -> None:
    """No session start has scanned the branch yet: status scans it itself."""
    main, _other = setup(tmp_path)
    run_git(main, "checkout", "-q", "-b", "feat-z")
    _cli_tests(main)
    commit_all(main, "cli tests")
    run_git(main, "checkout", "-q", "main")
    lines = status_section(open_core(main))
    assert any("feat-z" in line and "tests/test_cli.py" in line for line in lines), lines


def test_a_merged_branch_is_not_named(tmp_path: Path) -> None:
    main, other = setup(tmp_path)
    _cli_tests(other)
    commit_all(other, "cli tests")
    run_git(main, "merge", "-q", "--no-verify", "--no-edit", "feat-x")
    assert not any("feat-x" in line for line in status_section(open_core(main)))


def test_status_reads_uncommitted_work_in_an_unlisted_worktree(tmp_path: Path) -> None:
    """report-812d46f5: feat-x's HEAD is main's, its work is edited and new files."""
    main, other = setup(tmp_path)
    _cli_tests(other)
    requirement(other, "SR-005", "relay checks", "A relay pins the stated group.")
    (other / "README.md").write_text("changed\n", encoding="utf-8")
    index = Path(run_git(other, "rev-parse", "--absolute-git-dir").strip()) / "index"
    before = index.read_bytes()
    data = status_data(open_core(main))
    assert ("SR-005", "feat-x") in {(o["record"], o["branch"]) for o in data["overlaps"]}
    assert data["unlinked"][0]["paths"] == ["README.md", "tests/test_cli.py"]
    assert data["unread"] == []
    assert owner_text.STATUS_NO_OVERLAPS not in status_section(open_core(main))
    assert index.read_bytes() == before      # nothing written there (SR-258 EX-3)


def test_status_reads_uncommitted_work_in_the_default_branch_checkout(tmp_path: Path) -> None:
    main, other = setup(tmp_path)
    _cli_tests(main)
    [item] = status_data(open_core(other))["unlinked"]
    assert (item["branch"], item["paths"]) == ("main", ["tests/test_cli.py"])


def test_a_worktree_in_the_middle_of_a_merge_is_named_not_read(tmp_path: Path) -> None:
    """Its files are the other line's work until the merge ends, never its own edits."""
    main, other = setup(tmp_path)
    _cli_tests(main)
    commit_all(main, "cli tests")
    run_git(other, "merge", "-q", "--no-ff", "--no-commit", "main")
    data = status_data(open_core(main))
    assert [u["branch"] for u in data["unread"]] == ["feat-x"]
    assert data["unlinked"] == []


def test_a_branch_that_could_not_be_read_is_named_not_skipped(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    main, other = setup(tmp_path)
    _cli_tests(other)
    commit_all(other, "cli tests")
    monkeypatch.setattr("iaso.awareness.scan._diff", lambda *args: None)
    lines = status_section(open_core(main))
    assert owner_text.STATUS_NO_OVERLAPS not in lines
    assert any("feat-x" in line and "not read" in line for line in lines), lines


def test_a_long_status_is_bounded_and_json_keeps_every_row(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A repository with hundreds of branches printed 1.4 MB: rows are capped per record and
    in all, what is left out is counted, and ``--json`` still lists everything."""
    main, _other = setup(tmp_path)
    found = tuple(Overlap(record=f"SR-{r:03d}", title="t", branch=f"b{b:03d}", how="edited")
                  for r in range(50) for b in range(20))
    loose = [{"branch": f"u{n}", "worktree": "", "paths": ["x.py"]} for n in range(300)]
    monkeypatch.setattr("iaso.awareness.scan.status_scan", lambda core, asked=None: {
        "overlaps": found, "unlinked": loose, "unread": [{"branch": f"r{n}", "worktree": ""}
                                                         for n in range(300)]})
    lines = status_section(open_core(main))
    assert len(lines) < 60
    assert sum("SR-000" in line for line in lines) == 3   # one record does not fill the list
    assert any("+970 more overlaps (50 records" in line for line in lines), lines
    assert sum("+290 more branches" in line and "--json" in line for line in lines) == 2
    data = status_data(open_core(main))
    assert (len(data["overlaps"]), len(data["unlinked"]), len(data["unread"])) == (1000, 300, 300)


def test_what_a_head_committed_is_asked_once_until_it_moves(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.awareness import scan

    main, other = setup(tmp_path)
    _cli_tests(other)
    commit_all(other, "cli tests")
    asked: list[str] = []
    real = scan._diff
    monkeypatch.setattr(scan, "_diff",
                        lambda root, default, tip: asked.append(tip) or real(root, default, tip))
    first = status_section(open_core(main))
    assert len(asked) == 1 and status_section(open_core(main)) == first and len(asked) == 1
    (other / "more.py").write_text("x = 1\n", encoding="utf-8")
    commit_all(other, "more")
    assert "more.py" in "\n".join(status_section(open_core(main))) and len(asked) == 2


def test_the_merged_check_is_not_one_git_process_per_branch(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    main, other = setup(tmp_path)
    _cli_tests(other)
    commit_all(other, "cli tests")
    for n in range(8):
        run_git(main, "checkout", "-q", "-b", f"old-{n}", "main")
        requirement(main, f"SR-10{n}", f"thing {n}")
        commit_all(main, f"old-{n}")
        run_git(main, "checkout", "-q", "main")
        run_git(main, "merge", "-q", "--no-ff", "--no-verify", "--no-edit", f"old-{n}")
    ran: list[str] = []
    real = subprocess.Popen     # every git process, however it is started

    def run(args, *a, **k):
        if args[0] == "git":
            ran.append(args[1])
        return real(args, *a, **k)

    monkeypatch.setattr(subprocess, "Popen", run)
    lines = status_section(open_core(main))
    assert not any("old-" in line for line in lines), lines
    assert "merge-base" not in ran, ran
    assert ran.count("diff") == 1, ran      # feat-x alone: a merged branch needs none
