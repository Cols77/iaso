"""IDS: two files holding one record are not an ID collision (sp6 5.1; concept 4.4; SR-072).

"The same record" is ``collision.same_record``: equal record hashes, which leave ``links``
and their pins out. A side that only linked or repinned an imported record, or a merge
driver resolution equal after parsing, is one record. One test per check that compares:
the unmerged add/add, two files in the working tree, the add/add a merge kept one of, and
the ``--from`` preview; and ``merge-fix`` renumbers none of them."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso import ids
from iaso.api import open_core
from iaso.cli import main
from ids.gitrepo import commit_all, make_repo, record_text, run_git, write

pytestmark = pytest.mark.sr("SR-257")

LINKS = [{"kind": "implemented_by", "path": "a.py"}]
TITLE = "imported on both sides"


def _both_sides_add(tmp_path: Path, *, merge: bool = True) -> Path:
    """``side`` adds SR-009 and links it; ``main`` adds the same SR-009 unlinked."""
    root = make_repo(tmp_path / "r")
    run_git(root, "checkout", "-q", "-b", "side")
    write(root, "SR-009", TITLE, links=LINKS)
    commit_all(root, "side")
    run_git(root, "checkout", "-q", "main")
    write(root, "SR-009", TITLE)
    commit_all(root, "main")
    if merge:
        run_git(root, "merge", "--no-edit", "side", check=False)
    return root


def test_unmerged_add_add_differing_only_in_links_is_not(tmp_path: Path) -> None:
    root = _both_sides_add(tmp_path)
    assert "SR-009.md" in run_git(root, "ls-files", "-u")  # git did stop on it
    assert ids.collisions(open_core(root)) == ()
    result = ids.merge_fix(open_core(root))
    assert result.renumbered == () and result.remaining == ()
    assert sorted(p.name for p in (root / ".iaso" / "requirements").glob("*.md")) == \
        ["SR-009.md"]


def test_duplicate_files_differing_only_in_links_are_not(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    write(root, "SR-009", TITLE)
    (root / ".iaso" / "requirements" / "SR-009-copy.md").write_text(
        record_text("SR-009", TITLE, links=LINKS), encoding="utf-8")
    assert ids.collisions(open_core(root)) == ()


def test_kept_one_resolved_to_the_linked_record_is_not(tmp_path: Path) -> None:
    root = _both_sides_add(tmp_path)
    write(root, "SR-009", TITLE, links=LINKS)  # the resolution a merge driver writes
    run_git(root, "add", "-A")
    run_git(root, "commit", "-q", "--no-verify", "--no-edit")
    assert ids.collisions(open_core(root), "HEAD^1") == ()


def test_from_preview_of_the_same_record_is_not(tmp_path: Path, capsys) -> None:
    root = _both_sides_add(tmp_path, merge=False)
    assert ids.merge_fix(open_core(root), from_ref="side").remaining == ()
    assert main(["merge-fix", "--from", "side", "--root", str(root)]) == 0
    assert "nothing to fix" in capsys.readouterr().out


def test_a_different_title_is_still_a_collision(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    run_git(root, "checkout", "-q", "-b", "side")
    write(root, "SR-009", "export csv", links=LINKS)
    commit_all(root, "side")
    run_git(root, "checkout", "-q", "main")
    write(root, "SR-009", "relay checks")
    commit_all(root, "main")
    run_git(root, "merge", "--no-edit", "side", check=False)
    [found] = ids.collisions(open_core(root))
    assert found.sides == ("relay checks", "export csv")


def test_a_record_both_sides_moved_and_reworded_is_not(tmp_path: Path) -> None:
    """Both branches moved the records folder (the rename to IASO) and one reworded a record:
    the file is new at its path on both sides, but the record was there at the fork."""
    root = make_repo(tmp_path / "r")
    old = root / "old" / "requirements"
    old.mkdir(parents=True)
    (old / "SR-009.md").write_text(record_text("SR-009", TITLE), encoding="utf-8")
    commit_all(root, "the record, in the old folder")
    for branch, title in (("side", "reworded on the side"), ("main", TITLE)):
        run_git(root, "checkout", "-q", "-B", branch, "main" if branch == "side" else "main")
        if branch == "main":
            run_git(root, "checkout", "-q", "main")
        (old / "SR-009.md").unlink(missing_ok=True)
        write(root, "SR-009", title)
        commit_all(root, f"{branch} moves the folder")
        run_git(root, "checkout", "-q", "main")
    run_git(root, "merge", "--no-edit", "side", check=False)
    write(root, "SR-009", "reworded on the side")
    run_git(root, "add", "-A")
    run_git(root, "commit", "-q", "--no-verify", "--no-edit")
    assert ids.collisions(open_core(root), "HEAD^1") == ()


@pytest.mark.parametrize("moved", ["theirs", "ours"])
@pytest.mark.parametrize("change", ["", "s"])
def test_a_record_renumbered_by_hand_is_not_unless_a_word_changed(
        tmp_path: Path, moved: str, change: str) -> None:
    """The merge gave SR-009 to one side and wrote the other's record again as SR-010."""
    root = make_repo(tmp_path / "r")
    run_git(root, "checkout", "-q", "-b", "side")
    write(root, "SR-009", "export csv", links=LINKS)
    commit_all(root, "side")
    run_git(root, "checkout", "-q", "main")
    write(root, "SR-009", "relay checks")
    commit_all(root, "main")
    run_git(root, "merge", "--no-edit", "side", check=False)
    stays, goes = (("relay checks", "export csv") if moved == "theirs"
                   else ("export csv", "relay checks"))
    write(root, "SR-009", stays)
    write(root, "SR-010", goes + change)
    run_git(root, "add", "-A")
    run_git(root, "commit", "-q", "--no-verify", "--no-edit")
    base = run_git(root, "rev-parse", "HEAD^1").strip()
    held = ["kept-one"] if change else []
    assert [c.how for c in ids.collisions(open_core(root), base)] == held
    write(root, "SR-009", "reworded since")   # the one that kept the ID may change later
    commit_all(root, "reword")
    assert [c.how for c in ids.collisions(open_core(root), base)] == held


def test_a_record_the_merge_dropped_is_held_though_the_other_stands_twice(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    run_git(root, "checkout", "-q", "-b", "side")
    write(root, "SR-009", "export csv")
    commit_all(root, "side")
    run_git(root, "checkout", "-q", "main")
    write(root, "SR-009", "relay checks")
    commit_all(root, "main")
    run_git(root, "merge", "--no-edit", "side", check=False)
    write(root, "SR-009", "a third text")
    write(root, "SR-010", "export csv")
    run_git(root, "add", "-A")
    run_git(root, "commit", "-q", "--no-verify", "--no-edit")
    assert [c.how for c in ids.collisions(open_core(root), "HEAD^1")] == ["kept-one"]
