"""INT-177 SR-472 EX-8..EX-11: the evaluator runs the guided-check scripts the builder writes and
the builder's own runs are evidence, never a verdict; the owner is added only for what needs
their eyes or hands, judging the evaluator's captures first, and is then given the full command
with its absolute path, what it shows, why it matters and the requirement it proves.
``set_plan(..., owner="ui")`` marks a proof only the owner can judge; ``set_guided(..., why=)``
says why the check matters."""

# ruff: noqa: F811 - fixtures imported from the sibling test modules
from __future__ import annotations

import shlex
from pathlib import Path
from typing import Any

import pytest
from capture.test_guided_check import SCRIPT, _offer, root  # noqa: F401

from iaso.api import open_core
from iaso.capture import proof
from iaso.capture.records import CaptureError
from iaso.evaluate import proofcheck

pytestmark = pytest.mark.sr("SR-472")


def _capture_subject(root: Path, seen: list[str], verdict: str = "verified") -> Any:
    def run(tree: Any, name: str, subject: str, **kw: Any) -> proofcheck.Verdict:
        seen.append(subject)
        report = root / "report.md"
        report.write_text("capture", encoding="utf-8")
        return proofcheck.Verdict(name, verdict, "saw it", report)

    return run


def test_ex8_the_evaluator_runs_the_builders_script_and_the_owner_runs_nothing(
        root: Path) -> None:
    proof.set_plan(open_core(root), "SR-001", None, None, None, True)
    proof.set_guided(open_core(root), "SR-001", SCRIPT, "it prints thing", "nothing prints")
    with pytest.raises(CaptureError, match="evaluator"):
        proof.ask(open_core(root), "SR-001", "s")        # the owner is asked to run nothing
    seen: list[str] = []
    proofcheck.evaluate_proofs(open_core(root), ["SR-001"], run=_capture_subject(root, seen))
    assert SCRIPT in seen[0] and "run" in seen[0].lower()


def test_ex9_a_proof_about_how_it_looks_is_captured_by_the_evaluator_and_judged_by_the_owner(
        root: Path) -> None:
    proof.set_plan(open_core(root), "SR-001", "the pane looks right", "live-session",
                   None, True, owner="ui")
    seen: list[str] = []
    proofcheck.evaluate_proofs(open_core(root), ["SR-001"], run=_capture_subject(root, seen))
    assert "capture" in seen[0].lower()
    question = proof.ask(open_core(root), "SR-001", "s")["questions"][0]   # not "ask nothing"
    assert "capture" in question["question"].lower()


def test_ex10_the_owner_is_given_the_full_command_what_it_shows_why_and_the_requirement(
        root: Path) -> None:
    proof.set_guided(open_core(root), "SR-001", SCRIPT, "it prints thing", "nothing prints",
                     why="only your eyes can tell whether the colours are right")
    question = proof.ask(open_core(root), "SR-001", "s")["questions"][0]["question"]
    assert f"cd {shlex.quote(str(root))} && bash {shlex.quote(str(root / SCRIPT))}" in question
    assert "it prints thing" in question and "nothing prints" in question
    assert "only your eyes can tell whether the colours are right" in question
    assert "SR-001" in question


def test_ex11_the_builders_own_passing_run_is_evidence_not_a_confirmation(root: Path) -> None:
    proof.set_plan(open_core(root), "SR-001", None, None, None, True)
    (root / "out.txt").write_text("it worked\n", encoding="utf-8")
    proof.set_evidence(open_core(root), "SR-001", "out.txt", "the builder ran it", True)
    assert [r["id"] for r in proof.unverified(open_core(root), ["SR-001"])] == ["SR-001"]
