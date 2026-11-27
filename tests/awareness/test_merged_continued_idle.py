"""SR-258 EX-14 with no feat-x hook after the commit: feat-x's session published its SR-005
edit as pending, the edit was committed, main merged feat-x with a merge commit, and feat-x
got one more unrelated commit. Its stale ``changing.json`` (pending list included) names
nothing main has already taken."""

from __future__ import annotations

from pathlib import Path

import pytest

from awareness.gitrepo import add_worktree, commit_all, make_repo, requirement, run_git
from iaso import awareness
from iaso.api import open_core
from iaso.awareness import publish as pub
from iaso.awareness.turn import at_session_start, at_stop

pytestmark = pytest.mark.sr("SR-258")

LINE = 'iaso: SR-005 "relay checks" is also being changed on branch feat-x'
FILE = ".iaso/requirements/SR-005.md"


def _scenario(tmp_path: Path, *, earlier_commit: bool, merge: bool = True,
              main_moves: bool = False) -> Path:
    """Returns main's root. With ``earlier_commit`` feat-x published an earlier commit
    first, so its list's ``committed`` part is not empty."""
    main = make_repo(tmp_path / "main")
    requirement(main, "SR-005", "relay checks", "A relay pins every stated record.")
    commit_all(main, "records")
    other = add_worktree(main, tmp_path / "wt-x", "feat-x")
    if earlier_commit:
        (other / "early.txt").write_text("early\n", encoding="utf-8")
        commit_all(other, "feat-x early work")
        pub.publish(open_core(other), [])
    requirement(other, "SR-005", "relay checks",
                "A relay pins the stated group, named by its title.")
    pub.publish(open_core(other), [FILE])
    data = pub.read_changing(pub.changing_path(other)) or {}
    assert FILE in data.get("pending", [])
    assert bool(data.get("committed")) is earlier_commit
    commit_all(other, "relay group")       # no feat-x hook runs from here on
    if merge:
        run_git(main, "merge", "-q", "--no-ff", "-m", "merge feat-x", "feat-x")
    if main_moves:
        requirement(main, "SR-005", "relay checks",
                    "A relay pins the stated group and says so.")
        commit_all(main, "main's later relay checks")
    (other / "notes.txt").write_text("after the merge\n", encoding="utf-8")
    commit_all(other, "feat-x goes on")
    assert pub.read_changing(pub.changing_path(other)) == data   # still the stale list
    return main


@pytest.mark.parametrize("earlier_commit", [False, True])
@pytest.mark.parametrize("main_moves", [False, True])
def test_merged_then_continued_without_a_hook_names_nothing(
        tmp_path: Path, earlier_commit: bool, main_moves: bool) -> None:
    main = _scenario(tmp_path, earlier_commit=earlier_commit, main_moves=main_moves)
    requirement(main, "SR-005", "relay checks", "A relay pins only the affirmed records.")
    pub.publish(open_core(main), [FILE])
    assert awareness.delta_lines(open_core(main), ["SR-005"]) == []
    assert [line.text for line in at_session_start(open_core(main))] == []
    assert awareness.brief_lines(open_core(main)) == []
    assert [line.text for line in at_stop(open_core(main), [FILE], ["SR-005"])] == []
    assert not any("feat-x" in line for line in awareness.status_section(open_core(main)))
    assert awareness.snapshot_fields(open_core(main), ["SR-005"]) == {}


@pytest.mark.parametrize("earlier_commit", [False, True])
def test_unmerged_then_continued_without_a_hook_still_shows(
        tmp_path: Path, earlier_commit: bool) -> None:
    """Control: the same idle branch, never merged, is still changing SR-005."""
    main = _scenario(tmp_path, earlier_commit=earlier_commit, merge=False)
    assert awareness.delta_lines(open_core(main), ["SR-005"])[0].text == LINE


def test_edit_left_uncommitted_after_the_merge_still_shows(tmp_path: Path) -> None:
    """Control: feat-x edits SR-005 again after the merge, uncommitted: in flight."""
    main = _scenario(tmp_path, earlier_commit=False)
    requirement(tmp_path / "wt-x", "SR-005", "relay checks", "A relay pins nothing at all.")
    assert awareness.delta_lines(open_core(main), ["SR-005"])[0].text == LINE
