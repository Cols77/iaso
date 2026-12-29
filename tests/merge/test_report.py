"""M1: ``iaso.boundary.merge_report``, ``render`` and ``exit_code`` (sp3 3.1, 9)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from merge_helpers import INT, SR2, commit, git, repin_all, write

from iaso import approvals, cli
from iaso.api import open_core
from iaso.boundary import MergeReport, exit_code, merge_report, render
from iaso.contracts import Target

SR1 = "---\nid: SR-001\ntitle: Links pin both ends\nstatement: Both ends are pinned.\n---\n"
SR3 = "---\nid: SR-003\ntitle: Third\nstatement: A third behaviour.\n---\n"


@pytest.fixture
def base(repo: Path) -> tuple[Path, str]:
    """INT-001, SR-001 (implemented by src/mod.py), SR-002; no tests."""
    write(repo, ".iaso/intents/INT-001.md", INT)
    write(repo, ".iaso/requirements/SR-001.md", SR1)
    write(repo, ".iaso/requirements/SR-002.md", SR2)
    write(repo, "src/mod.py", "x = 1\n")
    core = open_core(repo)
    core.add_link("SR-001", "derives_from", Target(record="INT-001"))
    core.add_link("SR-001", "implemented_by", Target(path="src/mod.py"))
    core.add_link("SR-002", "derives_from", Target(record="INT-001"))
    return repo, commit(repo, "base")


@pytest.mark.sr("SR-260")
def test_touched_unconfirmed_is_listed_and_does_not_hold(base) -> None:
    """SR-047 EX-1, SR-260 EX-8: a branch changes a proposed requirement's implementing
    file: listed as waiting on a judge, counted, and not held on."""
    root, sha = base
    write(root, "src/mod.py", "x = 2\n")
    repin_all(root)
    commit(root, "change mod\n\nSR: SR-001")
    report = merge_report(open_core(root), sha, run_full=False)
    assert isinstance(report, MergeReport)
    assert report.touched == ("SR-001",)
    assert [a["id"] for a in report.awaiting] == ["SR-001", "INT-001"]
    assert exit_code(report) == 0 == report.exit
    text = "\n".join(render(report))
    assert "SR-001 (proposed) Links pin both ends" in text
    assert "iaso: waiting on a judge: 2 records" in text     # counted (SR-267)
    assert "iaso approve" not in text


@pytest.mark.sr("SR-260")
def test_validate_merge_and_merge_check_agree(base, capsys) -> None:
    """SR-047 EX-3: the report-only form and merge-check exit with the same code."""
    root, sha = base
    args = ["--root", str(root)]
    write(root, "src/mod.py", "x = 2\n")  # uncommitted, link stale: exit 1
    assert cli.main(["validate", "--merge", sha, *args]) == 1
    assert cli.main(["merge-check", sha, "--no-run", *args]) == 1
    repin_all(root)  # touched and unconfirmed: listed, exit 0 (SR-260 EX-8)
    assert cli.main(["validate", "--merge", sha, *args]) == 0
    assert cli.main(["merge-check", sha, "--no-run", *args]) == 0
    approvals.approve(open_core(root), ["SR-001", "INT-001"])
    assert cli.main(["validate", "--merge", sha, *args]) == 0
    assert cli.main(["merge-check", sha, "--no-run", *args]) == 0
    capsys.readouterr()
    assert cli.main(["merge-check", sha, "--no-run", "--json", *args]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["exit"] == 0 and data["touched"] == ["SR-001"]


def _escalated(root: Path) -> None:
    write(root, ".iaso/intents/INT-002.md",
          "---\nid: INT-002\ntitle: Escalated spec\nquote: q\nreadback: r\nmode: escalated\n"
          "members: [SR-001, SR-003]\n---\n")
    write(root, ".iaso/requirements/SR-003.md", SR3)


@pytest.mark.sr("SR-260")
def test_set_member_counts_only_with_full_set_approval(base) -> None:
    """A touched member of an escalated set is confirmed only by an approval that pins
    every member's current hash."""
    root, _ = base
    _escalated(root)
    sha = commit(root, "escalated set")
    approvals.approve(open_core(root), ["SR-001", "INT-001"])  # one member alone
    write(root, "src/mod.py", "x = 2\n")
    repin_all(root)
    report = merge_report(open_core(root), sha, run_full=False)
    states = {a["id"]: a["state"] for a in report.awaiting}
    assert states == {"SR-001": "set unconfirmed"}
    assert "INT-002" in "\n".join(render(report))
    approvals.approve(open_core(root), ["SR-001", "SR-003"])  # the whole set
    report = merge_report(open_core(root), sha, run_full=False)
    assert report.awaiting == () and report.unapproved_sets == ()


@pytest.mark.sr("SR-516")
def test_ex1_a_landing_that_rewords_an_unapproved_member_is_held_on_it(base) -> None:
    root, _ = base
    _escalated(root)
    sha = commit(root, "escalated set")
    write(root, ".iaso/requirements/SR-003.md", SR3 + "\nReworded.\n")
    report = merge_report(open_core(root), sha, run_full=False)
    (held,) = report.unapproved_sets
    assert held["set"] == "INT-002" and held["waiting"] == ["SR-003"]   # not SR-001
    assert report.exit == 4
    text = "\n".join(render(report))
    assert "Escalated spec" in text and "SR-003" in text
    approvals.approve(open_core(root), ["SR-003"])      # its own approval is enough
    assert merge_report(open_core(root), sha, run_full=False).unapproved_sets == ()


@pytest.mark.sr("SR-516")
def test_ex5_refreshed_links_and_covered_code_in_an_unapproved_set_do_not_hold(base) -> None:
    root, _ = base
    _escalated(root)
    sha = commit(root, "escalated set")
    write(root, "src/mod.py", "x = 2\n")          # SR-001 covers it; both members wait
    repin_all(root)
    report = merge_report(open_core(root), sha, run_full=False)
    assert ".iaso/requirements/SR-001.md" in report.changed
    assert report.unapproved_sets == () and report.exit == 0


@pytest.mark.sr("SR-516")
def test_ex6_a_record_the_landing_adds_to_a_set_holds_until_approved(base) -> None:
    root, _ = base
    _escalated(root)
    sha = commit(root, "escalated set")
    write(root, ".iaso/decisions/DEC-002.md",
          "---\nid: DEC-002\ntitle: A choice\nquestion: Which choice?\nchosen: This one.\n"
          "matters: true\n---\n")
    open_core(root).add_link("DEC-002", "derives_from", Target(record="INT-002"))
    report = merge_report(open_core(root), sha, run_full=False)
    (held,) = report.unapproved_sets
    assert held["waiting"] == ["DEC-002"] and report.exit == 4


@pytest.mark.sr("SR-516")
def test_a_replaced_member_holds_only_until_its_replacement_is_approved(base) -> None:
    """report-5bc0be98: the judge reads no replaced record, so it could never be approved and
    held the landing for ever. An attempt to slip one past, an unapproved record that says it
    replaces it, or two that replace each other, still holds."""
    root, _ = base
    _escalated(root)
    sha = commit(root, "escalated set")
    for n in (2, 3):
        write(root, f".iaso/decisions/DEC-00{n}.md",
              f"---\nid: DEC-00{n}\ntitle: Choice {n}\nquestion: Which choice?\n"
              f"chosen: Option {n}.\nmatters: true\n---\n")
    open_core(root).add_link("DEC-002", "derives_from", Target(record="INT-002"))
    open_core(root).add_link("DEC-003", "supersedes", Target(record="DEC-002"))

    def waiting() -> list[str]:
        return [m for s in merge_report(open_core(root), sha, run_full=False).unapproved_sets
                for m in s["waiting"]]

    assert "DEC-002" in waiting()
    approvals.approve(open_core(root), ["DEC-003"])
    assert waiting() == []
    write(root, ".iaso/decisions/DEC-003.md", (root / ".iaso/decisions/DEC-003.md").read_text()
          .replace("Option 3.", "Option 4."))
    assert "DEC-002" in waiting()                       # reworded: its approval is gone
    open_core(root).add_link("DEC-002", "supersedes", Target(record="DEC-003"))
    assert "DEC-002" in waiting()


@pytest.mark.sr("SR-516")
def test_ex1_attempt_changing_only_the_set_is_held_too(base) -> None:
    """An attempt to get past the hold: touch no member's code, only the set's own intent."""
    root, _ = base
    _escalated(root)
    sha = commit(root, "escalated set")
    write(root, ".iaso/intents/INT-002.md",
          "---\nid: INT-002\ntitle: Escalated spec\nquote: q\nreadback: r2\nmode: escalated\n"
          "members: [SR-001, SR-003]\n---\n")
    report = merge_report(open_core(root), sha, run_full=False)
    assert [s["set"] for s in report.unapproved_sets] == ["INT-002"] and report.exit == 4
    # EX-7: each member on its own approval, one at a time
    approvals.approve(open_core(root), ["SR-001"])
    (held,) = merge_report(open_core(root), sha, run_full=False).unapproved_sets
    assert held["waiting"] == ["SR-003"]
    approvals.approve(open_core(root), ["SR-003"])
    assert merge_report(open_core(root), sha, run_full=False).unapproved_sets == ()


@pytest.mark.sr("SR-516")
def test_ex2_an_ordinary_proposed_record_outside_every_set_does_not_hold(base) -> None:
    root, sha = base                               # SR-001 proposed, in no escalated set
    write(root, "src/mod.py", "x = 2\n")
    repin_all(root)
    report = merge_report(open_core(root), sha, run_full=False)
    assert report.awaiting and report.unapproved_sets == () and report.exit == 0


@pytest.mark.sr("SR-516")
def test_related_decision_does_not_trigger_an_untouched_set(base) -> None:
    root, _ = base
    _escalated(root)
    anchor = ".iaso/intents/INT-002.md"
    text = (root / anchor).read_text()
    write(root, anchor, text.replace("SR-003]", "SR-003, DEC-002]"))
    write(root, ".iaso/decisions/DEC-002.md",
          "---\nid: DEC-002\ntitle: A related choice\nquestion: Which choice?\n"
          "chosen: Keep the existing behavior.\nmatters: true\n---\n")
    write(root, "src/outside.py", "value = 1\n")
    core = open_core(root)
    core.add_link("DEC-002", "decides", Target(record="SR-002"))
    core.add_link("SR-002", "implemented_by", Target(path="src/outside.py"))
    sha = commit(root, "record the escalated set")
    write(root, "src/outside.py", "value = 2\n")
    repin_all(root)

    report = merge_report(open_core(root), sha, run_full=False)

    assert report.touched == ("SR-002",)
    assert "DEC-002" in report.required
    assert ".iaso/decisions/DEC-002.md" not in report.changed
    assert report.unapproved_sets == ()
    assert report.exit == 0


@pytest.mark.sr("SR-516")
def test_a_directly_touched_linked_member_requires_its_approval(base) -> None:
    root, _ = base
    _escalated(root)
    open_core(root).add_link("SR-002", "derives_from", Target(record="INT-002"))
    sha = commit(root, "record the escalated set with a linked member")
    approvals.approve(open_core(root), ["SR-001", "SR-003"])
    requirement = ".iaso/requirements/SR-002.md"
    write(root, requirement, (root / requirement).read_text() + "\nUpdated detail.\n")
    repin_all(root)

    report = merge_report(open_core(root), sha, run_full=False)

    (held,) = report.unapproved_sets
    assert held["set"] == "INT-002"
    assert "SR-002" in held["waiting"]
    assert report.exit == 4


@pytest.mark.sr("SR-516")
def test_ex3_a_work_branch_merge_is_not_held_by_the_set(base) -> None:
    root, _ = base
    _escalated(root)
    sha = commit(root, "escalated set")
    git(root, "checkout", "-q", "-b", "work")
    write(root, "src/mod.py", "x = 2\n")
    repin_all(root)
    report = merge_report(open_core(root), sha, run_full=False)
    assert not report.into_default and report.unapproved_sets == () and report.exit == 0


@pytest.mark.sr("SR-516")
def test_ex4_a_fully_approved_set_does_not_hold(base) -> None:
    root, _ = base
    _escalated(root)
    sha = commit(root, "escalated set")
    write(root, "src/mod.py", "x = 2\n")
    repin_all(root)
    approvals.approve(open_core(root), ["SR-001", "SR-003"])
    report = merge_report(open_core(root), sha, run_full=False)
    assert report.unapproved_sets == () and report.exit == 0


@pytest.mark.sr("SR-260")
def test_range_error_exits_2(base) -> None:
    root, _ = base
    report = merge_report(open_core(root), "no-such-ref", run_full=False)
    assert report.exit == 2 and report.error
    assert "cannot read the range" in render(report)[0]


@pytest.mark.sr("SR-260")
def test_report_covers_uncommitted_and_branch(base) -> None:
    root, _ = base
    git(root, "checkout", "-q", "-b", "feat")
    write(root, "notes.txt", "n\n")
    commit(root, "notes\n\nSR: SR-002")
    report = merge_report(open_core(root), "main", run_full=False)
    assert report.touched == ("SR-002",) and report.fork
