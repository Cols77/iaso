"""A4: the brief, delta and status-card wording of overlaps (SR-078)."""

from __future__ import annotations

from pathlib import Path

import pytest

from awareness.gitrepo import add_worktree, commit_all, make_repo, requirement
from iaso import awareness
from iaso.api import open_core
from iaso.awareness import publish as pub
from iaso.present.render import status_card

pytestmark = pytest.mark.sr("SR-258")


def _many(tmp_path: Path, n: int) -> Path:
    main = make_repo(tmp_path / "main")
    for i in range(1, n + 1):
        requirement(main, f"SR-0{i:02d}", f"thing {i}")
    commit_all(main, "records")
    other = add_worktree(main, tmp_path / "wt-x", "feat-x")
    changed = []
    for i in range(1, n + 1):
        for root in (main, other):
            requirement(root, f"SR-0{i:02d}", f"thing {i}", f"{root.name} version")
        changed.append(f".iaso/requirements/SR-0{i:02d}.md")
    pub.publish(open_core(other), changed)
    pub.publish(open_core(main), changed)
    return main


def test_brief_cap_and_more_line(tmp_path: Path) -> None:
    main = _many(tmp_path, 5)
    lines = awareness.brief_lines(open_core(main))
    assert len(lines) == 4
    assert lines[:3] == [f'iaso: SR-0{i:02d} "thing {i}" is also being changed on branch '
                         "feat-x" for i in (1, 2, 3)]
    assert lines[3] == "iaso: +2 more also being changed elsewhere (/iaso status)"


def test_wording_matches_spec(tmp_path: Path) -> None:
    """sp6 9.4: iaso: SR-005 "relay checks" is also being changed on branch feat-x."""
    from iaso.awareness.lines import overlap_line
    from iaso.contracts import Overlap

    item = Overlap(record="SR-005", title="relay checks", branch="feat-x",
                   worktree="C:/wt/feat-x")
    assert overlap_line(item) == 'iaso: SR-005 "relay checks" is also being changed on ' \
                                 "branch feat-x"
    assert overlap_line(item, worktree=True).endswith("(worktree C:/wt/feat-x)")
    claimed = Overlap(record="SR-005", title="relay checks", branch="feat-x", how="claimed",
                      summary="pin the stated group")
    assert overlap_line(claimed).endswith('(intent in flight there: "pin the stated group")')


def test_snapshot_fields_and_status_card_text(tmp_path: Path) -> None:
    main = _many(tmp_path, 2)
    fields = awareness.snapshot_fields(open_core(main))
    assert fields == {"overlaps": 2, "overlap_labels": ("feat-x",)}
    from iaso.hosts.claude_code.snapshot import build_snapshot

    snapshot = build_snapshot(open_core(main), tests_summary=("ok", (), ()))
    assert snapshot.overlaps == 2 and snapshot.overlap_labels == ("feat-x",)
    assert status_card(snapshot).endswith("· 2 also changed on feat-x")
    assert status_card(snapshot, ascii=True).endswith("| overlap 2 (feat-x)")
    data = {"requirements_total": 1, "proposed": 0, "conflicts": 1, "overlaps": 0}
    assert status_card(data).endswith("· 1 conflict awaits you")
    assert "overlap" not in status_card({"requirements_total": 1})


def test_many_branches_on_one_record_are_one_line() -> None:
    """54 old branches each carrying the same records once made a prompt 508 lines."""
    from iaso.awareness.lines import grouped_lines
    from iaso.contracts import Overlap

    found = [Overlap(record="SR-267", title="A question stands alone", branch=f"debug/b{n}",
                     other_hash=f"h{n}") for n in range(25)]
    found.append(Overlap(record="SR-300", title="Debug cases", branch="feat/x"))
    lines = grouped_lines(found)
    assert [line.text for line in lines] == [
        'iaso: SR-267 "A question stands alone" is also being changed on 25 branches: '
        "debug/b0, debug/b1, debug/b2 and 22 more (/iaso status)",
        'iaso: SR-300 "Debug cases" is also being changed on branch feat/x']
    assert lines[0].subject == "overlap:SR-267" and lines[1].subject == "overlap:SR-300:feat/x"


def test_a_prompt_names_ten_records_then_more(monkeypatch) -> None:
    from types import SimpleNamespace

    from iaso.awareness import lines as mod
    from iaso.contracts import Overlap

    found = [Overlap(record=f"SR-{n}", title="t", branch="b") for n in range(14)]
    monkeypatch.setattr(mod, "overlaps", lambda core, ids: found)
    monkeypatch.setattr(mod, "raised_lines", lambda core: [])
    monkeypatch.setattr(mod, "superseded_lines", lambda core: [])
    core = SimpleNamespace(config=SimpleNamespace(awareness=None))
    texts = [line.text for line in mod.delta_lines(core, [])]
    assert len(texts) == 11 and texts[-1] == ("iaso: +4 more also being changed elsewhere "
                                              "(/iaso status)")


def test_a_branch_that_only_shares_code_is_not_said_to_change_the_record() -> None:
    """Case report-d040de30 (IASO-029): feat-b changed only files SR-001 is linked to, and
    the line said SR-001 "is also being changed on branch feat-b"."""
    from iaso.awareness.lines import grouped_lines, overlap_line
    from iaso.contracts import Overlap

    shared = Overlap(record="SR-001", title="delete", branch="feat-b", how="ends")
    line = overlap_line(shared)
    assert "being changed" not in line
    assert line == ('iaso: SR-001 "delete" is linked to code that branch feat-b also changes '
                    "(the record itself is not changed there)")
    (only,) = grouped_lines([shared])
    assert only.text == line and only.subject == "overlap:SR-001:feat-b"
    two = grouped_lines([shared, Overlap(record="SR-001", title="delete", branch="feat-c",
                                         how="ends")])
    assert [t.text for t in two] == [
        'iaso: SR-001 "delete" is linked to code that 2 branches also change (the record '
        "itself is not changed there): feat-b, feat-c"]


def test_edited_and_shared_branches_of_one_record_stay_one_line() -> None:
    """SR-446 holds with the shared-code wording: one line per record, at most three
    branches named in all, the rest counted."""
    from iaso.awareness.lines import TOLD_BRANCHES, grouped_lines
    from iaso.contracts import Overlap

    def one(edited: int, shared: int) -> str:
        found = ([Overlap(record="SR-001", title="delete", branch=f"ed{n}")
                  for n in range(edited)]
                 + [Overlap(record="SR-001", title="delete", branch=f"sh{n}", how="ends")
                    for n in range(shared)])
        (line,) = grouped_lines(found)
        assert line.subject == "overlap:SR-001" and line.record == "SR-001"
        named = [item.branch for item in found if item.branch in line.text]
        assert len(named) == min(edited + shared, TOLD_BRANCHES)
        return line.text

    assert one(1, 1) == ('iaso: SR-001 "delete" is also being changed on branch ed0; its '
                         "linked code (not the record) also changes on sh0")
    assert one(2, 3) == ('iaso: SR-001 "delete" is also being changed on 2 branches: ed0, ed1'
                         "; its linked code (not the record) also changes on sh0 and 2 more "
                         "(/iaso status)")
    assert one(4, 2) == ('iaso: SR-001 "delete" is also being changed on 4 branches: ed0, ed1, '
                         "ed2 and 1 more (/iaso status); its linked code (not the record) "
                         "also changes on 2 more (/iaso status)")
