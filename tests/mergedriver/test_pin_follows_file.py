"""report-09b5ccb1: a link's pin both sides set differently follows the side that changed the
linked file, never the stale one."""

from __future__ import annotations

from pathlib import Path

import pytest

from mergedriver.mdhelpers import (
    commit_all,
    install_driver,
    link,
    make_repo,
    parse,
    record,
    run_git,
    write_record,
)

SR = ".iaso/requirements/SR-005.md"
CODE = "src/relay.py"
BASE_CODE = "NAME = 'a'\n" + "\n" * 8 + "def relay():\n    return 1\n"


def _rec(pin: str, statement: str = "s") -> str:
    return record(statement=statement, links=[link("implemented_by", path=CODE, pin=pin)])


def _sides(tmp_path: Path) -> tuple[Path, Path]:
    root = make_repo(tmp_path / "main")
    install_driver(root)
    (root / "src").mkdir()
    (root / CODE).write_text(BASE_CODE, encoding="utf-8")
    write_record(root, _rec("a"))
    commit_all(root, "SR-005")
    other = tmp_path / "feat"
    run_git(root, "worktree", "add", "-q", "-b", "feat-x", str(other))
    return root, other


def _pin(root: Path) -> str:
    data, _ = parse((root / SR).read_text(encoding="utf-8"))
    assert "conflict" not in data
    return data["links"][0]["pin"]["to"]


@pytest.mark.sr("SR-256")
def test_main_merged_into_branch_keeps_mains_pin_of_the_file_it_changed(tmp_path: Path) -> None:
    root, other = _sides(tmp_path)
    (root / CODE).write_text(BASE_CODE.replace("return 1", "return 2"), encoding="utf-8")
    write_record(root, _rec("c"))  # main landed a change of the file and repinned
    commit_all(root, "landed fix")
    write_record(other, _rec("b", statement="s2"))  # the branch's older pin of the same link
    commit_all(other, "branch repin")
    run_git(other, "merge", "--no-edit", "main")
    assert _pin(other) == "sha256:c"


@pytest.mark.sr("SR-256")
def test_main_merged_into_branch_both_changed_the_file_takes_mains_pin(tmp_path: Path) -> None:
    root, other = _sides(tmp_path)
    (root / CODE).write_text(BASE_CODE.replace("return 1", "return 2"), encoding="utf-8")
    write_record(root, _rec("c"))
    commit_all(root, "landed fix")
    # the branch changed the file too, far from main's change (the file merges cleanly)
    (other / CODE).write_text(BASE_CODE.replace("NAME = 'a'", "NAME = 'b'"), encoding="utf-8")
    write_record(other, _rec("b"))
    commit_all(other, "branch change")
    run_git(other, "merge", "--no-edit", "main")
    assert _pin(other) == "sha256:c"  # the branch's change is what is left to judge


@pytest.mark.sr("SR-256")
def test_branch_merged_into_main_keeps_the_pin_of_the_side_that_changed(tmp_path: Path) -> None:
    root, other = _sides(tmp_path)
    write_record(root, _rec("c", statement="s2"))  # main repinned, file untouched
    commit_all(root, "main repin")
    (other / CODE).write_text(BASE_CODE.replace("return 1", "return 3"), encoding="utf-8")
    write_record(other, _rec("b"))
    commit_all(other, "branch change")
    run_git(root, "merge", "--no-edit", "feat-x")
    assert _pin(root) == "sha256:b"
