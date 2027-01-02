"""M1: ``iaso.boundary.merge_report``, ``render`` and ``exit_code`` (sp3 3.1, 9)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from merge_helpers import INT, SR2, commit, git, repin_all, write

from iaso import approvals, cli, links, unread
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


@pytest.mark.sr("SR-747")
@pytest.mark.parametrize("noted", [True, False])
def test_a_link_added_to_an_approved_record_replaces_nothing(
        base, monkeypatch, noted: bool) -> None:
    """An attempt to slip a decision past the landing: say in an older, approved record that it
    replaces the new one. Nobody read that sentence, so it frees nothing."""
    root, _ = base
    _escalated(root)
    for n in (2, 3):
        write(root, f".iaso/decisions/DEC-00{n}.md",
              f"---\nid: DEC-00{n}\ntitle: Choice {n}\nquestion: Which choice?\n"
              f"chosen: Option {n}.\nmatters: true\n---\n")
    (root / ".iaso/decisions/DEC-002.md").rename(root / "later.md")
    with monkeypatch.context() as older:
        if not noted:       # an approval from before they noted the links
            older.setattr(approvals, "record_links", lambda record: None)
        approvals.approve(open_core(root), ["DEC-003"])
    sha = commit(root, "escalated set")
    (root / "later.md").rename(root / ".iaso/decisions/DEC-002.md")
    open_core(root).add_link("DEC-002", "derives_from", Target(record="INT-002"))
    open_core(root).add_link("DEC-003", "supersedes", Target(record="DEC-002"))

    def waiting(base: str = sha) -> list[str]:
        return [m for s in merge_report(open_core(root), base, run_full=False).unapproved_sets
                for m in s["waiting"]]

    # what is missing is named: an older approval's record, or the new decision itself
    missing = ["DEC-002"] if noted else ["DEC-003"]
    assert waiting() == missing
    old = root / ".iaso/decisions/DEC-003.md"
    old.rename(old.with_name("DEC-003-moved.md"))       # another file name hides nothing
    assert waiting() == missing
    old.with_name("DEC-003-moved.md").rename(old)
    first = commit(root, "the link alone, one landing earlier")
    later = root / ".iaso/decisions/DEC-002.md"
    later.write_text(later.read_text().replace("Option 2", "Option 5"))
    assert waiting(first) == missing
    approvals.approve(open_core(root), ["DEC-003"])
    assert waiting() == waiting(first) == []


@pytest.mark.sr("SR-747")
def test_an_older_approval_covers_a_link_the_record_had_by_then(base, monkeypatch) -> None:
    root, _ = base
    _escalated(root)
    for n in (2, 3):
        write(root, f".iaso/decisions/DEC-00{n}.md",
              f"---\nid: DEC-00{n}\ntitle: Choice {n}\nquestion: Which choice?\n"
              f"chosen: Option {n}.\nmatters: true\n---\n")
    open_core(root).add_link("DEC-002", "derives_from", Target(record="INT-002"))
    open_core(root).add_link("DEC-003", "supersedes", Target(record="DEC-002"))
    with monkeypatch.context() as older:
        older.setattr(approvals, "record_links", lambda record: None)
        approvals.approve(open_core(root), ["DEC-003"])
    git(root, "add", "-f", ".iaso")
    sha = commit(root, "approved with its link")
    later = root / ".iaso/decisions/DEC-002.md"
    later.write_text(later.read_text().replace("Option 2", "Option 5"))
    assert merge_report(open_core(root), sha, run_full=False).unapproved_sets == ()


@pytest.mark.sr("SR-747")
def test_an_approval_covers_the_links_to_other_records_as_they_stood(base) -> None:
    root, _ = base

    def state() -> str:
        return open_core(root).status(["SR-001"])["SR-001"].confirmation

    approvals.approve(open_core(root), ["SR-001"])
    open_core(root).add_link("SR-001", "verified_by", Target(path="src/mod.py"))
    assert state() == "confirmed"                       # code and tests: as before
    added = open_core(root).add_link("SR-001", "relates_to", Target(record="SR-002"))
    assert state() == "unconfirmed-edit"
    links.unlink(open_core(root), added.id, "taken back")
    assert state() == "confirmed"
    derived = next(k for k in open_core(root).index()["SR-001"].links if k.kind == "derives_from")
    links.unlink(open_core(root), derived.id, "one fewer says nothing new")
    assert state() == "confirmed"


NOTED = """---
id: SR-004
title: Fourth
statement: >- # one
  A fourth # behaviour.
examples:
- id: EX-1
  given: "# not a comment"
  when: it runs   # two
  then: it works
  then: it fails
---
Text. # no comment

<!-- derived -->
The owner said yes.
<!-- end derived -->
"""


@pytest.mark.sr("SR-747")
def test_what_iaso_does_not_read_in_a_record_is_named_with_its_line() -> None:
    found = unread.unread(NOTED)
    assert [(line, NOTED.splitlines()[line - 1].strip()) for line, _ in found] == [
        (4, "statement: >- # one"), (9, "when: it runs   # two"), (11, "then: it fails"),
        (15, "<!-- derived -->")]
    assert "then is written twice" in found[2][1] and "take out" in found[3][1]
    assert unread.unread("---\n# a\nid: SR-004\n# b\n---\n") == [
        (2, unread.COMMENT), (4, unread.COMMENT)]
    assert unread.unread("---\nid: &a SR-004\ntitle: *a\n---\n") == [(2, unread.NAME)]
    for hidden in ("<<: {title: agreed}", 'agreed: !!null "the owner agreed"'):
        assert unread.unread(f"---\nid: SR-004\n{hidden}\ntitle: a << b\n---\n") == [
            (3, unread.NAME)], hidden
    for hidden, key in (("links:\n- kind: decides\n  to: SR-1\n  note: agreed", "note"),
                        ("links:\n- kind: decides\n  pin:\n    said: agreed", "said"),
                        ("proof:\n  plan: a\n  owner_says: agreed", "owner_says"),
                        ("evidence:\n  passed: true\n  owner: agreed", "owner"),
                        ("frozen: the owner agreed", "what frozen says")):
        text = f"---\nid: SR-004\n{hidden}\n---\n"
        assert unread.unread(text) == [
            (text.count("\n") - 1, unread.UNKNOWN.format(key=key))], hidden
    assert unread.unread(SR3) == []


@pytest.mark.sr("SR-747")
def test_a_record_with_a_comment_is_refused_only_once_it_changes(base) -> None:
    root, _ = base
    path = ".iaso/requirements/SR-001.md"
    text = (root / path).read_text()
    write(root, path, text.replace("title:", "# the owner agreed\ntitle:"))
    sha = commit(root, "an older project's record")
    approvals.approve(open_core(root), ["SR-001"])

    def refused() -> list[str]:
        report = merge_report(open_core(root), sha, run_full=False)
        return [line for line in report.integrity if path in line]

    write(root, "src/mod.py", "x = 2\n")
    write(root, path, (root / path).read_text().replace("sha256:0", "sha256:1"))    # a new pin
    assert refused() == []
    assert open_core(root).status(["SR-001"])["SR-001"].confirmation == "confirmed"
    write(root, path, (root / path).read_text().replace("owner agreed", "owner said yes"))
    (line,) = refused()
    assert f"{path}:3: a comment" in line and "write its words" in line
    write(root, path, (root / path).read_text().replace("# the owner said yes\n", ""))
    assert refused() == []
    write(root, ".iaso/requirements/SR-004.md", NOTED)
    path = ".iaso/requirements/SR-004.md"
    assert len(refused()) == 4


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
