"""IDS: an approval a renumber carried counts in every reader of approvals and trailers at
the merge boundary (sp6 5.4, 5.5; R17; SR-071).

The confirmation states read through ``confirm.carry_renumbers``; what an approval pinned
(its owning ends, a set approval's members) reads through
``confirm.pinned_through_renumbers``; a past commit's ``SR:`` trailer reads through
``claims.claimed_ids``. One test per reader: after a pure renumber the merge report holds
nothing the owner already said "ok" to."""

from __future__ import annotations

import io
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from iaso import approvals, ids
from iaso.api import open_core
from iaso.boundary import merge_report
from iaso.boundary.report import exit_code
from iaso.capture import proof
from iaso.contracts import Target
from iaso.hosts.claude_code import question_answer
from ids.gitrepo import clone, commit_all, make_repo, run_git

pytestmark = pytest.mark.sr("SR-257")


def _requirement(root: Path, title: str, source: str) -> str:
    core = open_core(root)
    record = core.write_record("requirement", {"title": title, "statement": title}, "")
    core.add_link(record.id, "derives_from", Target(record="INT-001"))
    (root / "src").mkdir(exist_ok=True)
    (root / "src" / source).write_text("X = 1\n", encoding="utf-8")
    core.add_link(record.id, "implemented_by", Target(path=f"src/{source}"))
    return record.id


def _proof_confirmed(root: Path, sr: str, hook_input: Any) -> None:
    """SR-260 EX-28: the owner said yes to the proof shown working, as the question-answer
    hook records it; a merge into main delivering ``sr`` waits on nothing else of it."""
    asked = proof.ask(open_core(root), sr, "test-session")
    question = asked["questions"][0]["question"]
    payload = hook_input("PostToolUse", tool_name="AskUserQuestion", tool_input=asked,
                         tool_response={"answers": {question: proof.YES}})
    assert question_answer.main(stdin=io.StringIO(payload), stdout=io.StringIO(),
                                root=root) == 0
    assert proof.owner_confirmed(open_core(root), sr)


def _renumbered(tmp_path: Path, hook_input: Any, *, escalated: bool = False,
                early: bool = False) -> Path:
    """The clone's owner approves its SR-001 "export csv" (with its owning end; with
    ``escalated``, as the one member of the escalated set INT-002), its proof shown working;
    origin adds its own, unapproved SR-001 "relay checks"; origin merges, ``merge-fix``
    renumbers the incoming record to SR-002, the merge is committed, and the owner confirms
    the delivered proof (SR-260: else it alone holds the merge into main)."""
    origin = make_repo(tmp_path / "origin")
    core = open_core(origin)
    core.write_record("intent", {"title": "csv and relays", "quote": "q", "readback": "r"},
                      "")
    approvals.approve(open_core(origin), ["INT-001"])
    commit_all(origin, "base")

    other = clone(origin, tmp_path / "clone")
    sr = _requirement(other, "export csv", "export.py")
    proof.set_plan(open_core(other), sr, "run the export", "command")
    proof.set_evidence(open_core(other), sr, "https://x.test/run", "it wrote the csv",
                       passed=True)
    if early:
        _proof_confirmed(other, sr, hook_input)
    approve = [sr]
    if escalated:
        anchor = open_core(other).write_record("intent", {
            "title": "export spec", "quote": "q", "readback": "r", "mode": "escalated",
            "members": [sr]}, "")
        approve.append(anchor.id)
    approvals.approve(open_core(other), approve)
    commit_all(other, f"export csv\n\nSR: {sr}")

    assert _requirement(origin, "relay checks", "relay.py") == sr
    commit_all(origin, f"relay checks\n\nSR: {sr}")

    run_git(origin, "fetch", "-q", str(other), "main:incoming")
    assert "CONFLICT" in run_git(origin, "merge", "--no-edit", "incoming", check=False)
    result = ids.merge_fix(open_core(origin))
    assert [r["to"] for r in result.renumbered] == ["SR-002"], result.lines
    assert result.renumbered[0]["approvals"]
    run_git(origin, "commit", "-q", "--no-edit", "--no-verify")
    # pushed: the clone's approval, with no proof here, counts from then on (SR-537)
    run_git(origin, "update-ref", "refs/remotes/origin/main", "HEAD")
    # asked after the renumber: a yes given on the clone names SR-001 at its old hash and is
    # not carried to SR-002 (proof.owner_confirmed reads no renumber; open owner question)
    if not early:
        _proof_confirmed(origin, "SR-002", hook_input)
    return origin


def _report(origin: Path):
    # iaso commits what it writes in main (DEC-634), so the merge need not be the tip
    merged = run_git(origin, "rev-list", "--merges", "-1", "HEAD").strip()
    report = merge_report(open_core(origin), f"{merged}^1", run_full=False)
    assert report.error is None or report.error == "", report.error
    # the fixture approves without the owner's hook, so SR-539 names its entries: that hold is
    # tested in tests/boundary/test_commit_check.py; every other hold still counts here
    report = replace(report, owner_holds=())
    return replace(report, exit=exit_code(report))


def test_carried_approval_covers_the_owning_ends(tmp_path: Path, hook_input: Any) -> None:
    from iaso.merge import approved_ends

    origin = _renumbered(tmp_path, hook_input)
    core = open_core(origin)
    assert core.status(["SR-002"])["SR-002"].carried_from == "SR-001"
    assert approved_ends(core).get("SR-002") == {"implemented_by src/export.py"}
    report = _report(origin)
    assert "SR-002" in report.touched
    assert report.awaiting == (), report.awaiting
    assert report.exit == 0, report
    # with neither this machine's proof nor the remote's, the approval covers nothing (SR-537)
    run_git(origin, "update-ref", "-d", "refs/remotes/origin/main")
    assert approved_ends(open_core(origin)).get("SR-002") is None


def test_incoming_trailers_name_the_renumbered_record(tmp_path: Path, hook_input: Any) -> None:
    origin = _renumbered(tmp_path, hook_input)
    # origin's own SR-001 is unapproved and untouched by the incoming commits, whose
    # "SR: SR-001" now means SR-002
    assert open_core(origin).status(["SR-001"])["SR-001"].confirmation == "proposed"
    report = _report(origin)
    assert report.touched == ("SR-002",)
    assert report.exit == 0, report


def test_carried_approval_confirms_the_escalated_set(tmp_path: Path, hook_input: Any) -> None:
    from iaso.boundary.report import _set_confirmed

    origin = _renumbered(tmp_path, hook_input, escalated=True)
    core = open_core(origin)
    anchor = next(r for r in core.index().values() if r.fields.get("mode") == "escalated")
    assert anchor.fields["members"] == ["SR-002"]
    assert _set_confirmed(core, ["SR-002"])
    report = _report(origin)
    assert report.awaiting == (), report.awaiting
    assert report.exit == 0, report


@pytest.mark.sr("SR-260")
def test_proof_confirmed_before_the_renumber_follows_the_record(
        tmp_path: Path, hook_input: Any) -> None:
    # DEC-116 (owner, 2026-11-01): the words of a record are validated once, before the merge,
    # and never re-checked; the yes (the outcome) is committed and follows the record through
    # a renumber, only the owner's words stay on the machine that heard them
    origin = _renumbered(tmp_path, hook_input, early=True)
    core = open_core(origin)
    assert proof.owner_confirmed(core, "SR-002")
    assert not proof.owner_confirmed(core, "SR-001")
    assert proof.unconfirmed_proofs(core, ["SR-002"]) == []
    (shared,) = [e for e in core.events() if e.kind == "proof-confirmed"]
    assert shared.payload["record"] == "SR-001" and shared.payload["answer"] == proof.YES

