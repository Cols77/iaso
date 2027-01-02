"""INT-177 SR-621: every assumption carries the check that settles it and, once run, its result.
``iaso decide --check TEXT`` stores the check on an assumption (a decision deriving from the
intent); ``iaso decide --result DEC-### --saw TEXT`` stores the result later. ``intent done``
refuses while one is unchecked and the evaluator is given the assumptions with their checks and
results beside the requirements."""

# ruff: noqa: F811 - fixtures imported from the sibling test modules
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from iaso.api import open_core
from iaso.capture import cli as capture_cli
from iaso.capture import proof, records
from iaso.evaluate import proofcheck
from understand.fakes import agree_plan, no_design
from understand.test_clarification_stage import SESSION, _run, intent  # noqa: F401

pytestmark = pytest.mark.sr("SR-621")


def _assume(root: Path, question: str, check: str) -> str:
    return records.decide(open_core(root), question, "yes", ["no"], derives_from=["INT-001"],
                          check=check).id


def _result(root: Path, dec: str, saw: str) -> int:
    return capture_cli.cmd_decide("decide", ["--result", dec, "--saw", saw, "--root", str(root)])


def _proven(root: Path, tmp_path: Path) -> None:
    """Every gate passed and both requirements' proofs shown: only assumptions can hold done."""
    findings = tmp_path / "low.json"
    findings.write_text("[]", encoding="utf-8")
    for stage in ("clarify", "plan"):
        if stage == "plan":
            for dec in records.assumptions_of(open_core(root), "INT-001"):
                assert _run(root, "verify", "--intent", "INT-001", "--line", dec.id,
                            "--no-env") == 0
            agree_plan(root, SESSION)
            no_design(root)
        assert _run(root, "gate", stage, "--intent", "INT-001", "--findings", str(findings)) == 0
    (root / "out.txt").write_text("it worked\n", encoding="utf-8")
    for sr in ("SR-040", "SR-041"):
        proof.set_plan(open_core(root), sr, "run it and see it", "command")
        proof.set_evidence(open_core(root), sr, "out.txt", "it printed it", True)


def test_ex1_done_refuses_while_an_assumption_is_unchecked(
        intent: Path, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    dec = _assume(intent, "Does the terminal draw colours?", "draw colours in a real terminal")
    _proven(intent, tmp_path)
    assert _run(intent, "done", "--intent", "INT-001") == 1
    err = capsys.readouterr().err
    assert dec in err and "unchecked" in err
    assert _result(intent, dec, "colours drew in tmux") == 0
    assert _run(intent, "done", "--intent", "INT-001") == 0


def test_ex2_the_evaluator_is_given_the_assumptions_with_checks_and_results(
        intent: Path) -> None:
    done = _assume(intent, "Does the terminal draw colours?", "draw colours in a real terminal")
    _assume(intent, "Is the room open?", "open the room in a browser")
    assert _result(intent, done, "colours drew in tmux") == 0
    proof.set_plan(open_core(intent), "SR-040", "run it", "command", None, True)
    seen: list[str] = []

    def run(tree: Any, name: str, subject: str, **kw: Any) -> proofcheck.Verdict:
        seen.append(subject)
        return proofcheck.Verdict(name, "verified", "saw it", Path())

    proofcheck.evaluate_proofs(open_core(intent), ["INT-001"], run=run)
    told = json.dumps(seen)
    for words in ("SR-040", "Does the terminal draw colours?", "draw colours in a real terminal",
                  "colours drew in tmux", "Is the room open?", "open the room in a browser"):
        assert words in told, words


def test_ex2_a_decisions_result_is_the_one_of_its_check_in_the_plan(intent: Path) -> None:
    from iaso.understand import cmd_intent, verification

    dec = _assume(intent, "Does the terminal draw colours?", "draw colours")
    line = ("verify", "--intent", "INT-001", "--line", dec)

    def told() -> str:
        return proofcheck._assumptions(open_core(intent), "INT-001")

    assert _run(intent, *line, "--saw", "colours drew in the probe") == 0
    assert "check: draw colours; result: colours drew in the probe" in told()
    assert _result(intent, dec, "colours drew in tmux") == 0
    assert _run(intent, *line, "--check", "draw colours in 40 columns") == 0
    assert "check: draw colours in 40 columns; result: not run yet" in told()
    _, data = next(iter(cmd_intent.loops(intent)))
    left = verification.unchecked(open_core(intent), "INT-001", data)
    assert (dec, "draw colours in 40 columns") in left


def test_ex2_the_evaluator_is_given_the_assumptions_the_intent_lists_itself(
        intent: Path) -> None:
    core = open_core(intent)
    records.rewrite(core, core.index()["INT-001"],
                    {"assumptions": [{"id": "A1", "text": "red is legible"}]})
    assert _run(intent, "verify", "--intent", "INT-001", "--line", "INT-001/A1", "--check",
                "read it on a dark terminal", "--saw", "legible in tmux") == 0
    proof.set_plan(open_core(intent), "SR-040", "run it", "command", None, True)
    seen: list[str] = []

    def run(tree: Any, name: str, subject: str, **kw: Any) -> proofcheck.Verdict:
        seen.append(subject)
        return proofcheck.Verdict(name, "verified", "saw it", Path())

    proofcheck.evaluate_proofs(open_core(intent), ["INT-001"], run=run)
    for words in ("INT-001/A1", "red is legible", "read it on a dark terminal", "legible in tmux"):
        assert words in seen[0], words


def test_the_evaluator_hears_what_other_work_decided_since(intent: Path) -> None:
    """SR-413 was refused because its pane followed a newer decision, not the old assumption."""
    def told() -> str:
        return proofcheck._assumptions(open_core(intent), "INT-001")

    assert told() == ""
    _assume(intent, "Is a long title cut?", "draw a long title")
    assert "Also decided" not in told() and "it no longer counts" in told()
    records.decide(open_core(intent), "Does the pane wrap titles?", "yes: it wraps", ["no"],
                   decides=["SR-040"])
    assert "Does the pane wrap titles? yes: it wraps" in told()
