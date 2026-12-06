"""report-ab5528c0: the owner's proof answers and what a proof counts as. A yes iaso cannot
bind is said, a missing record does not crash the hook, the evaluator pick survives a
suggestion marker, evidence outside the repository is not shown working, and a guided check
nobody ran does not read as failed."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from iaso.api import open_core
from iaso.boundary.report import NOT_SHOWN_WHY
from iaso.capture import proof
from iaso.capture.records import CaptureError
from iaso.hosts.claude_code import question_answer
from iaso.present import owner_text
from iaso.understand import files
from iaso.verify.policy import WAIVE

pytestmark = pytest.mark.sr("SR-253")

SR = "---\nid: SR-001\ntitle: Thing\nstatement: The thing works.\n---\n"
YES_NO = [{"label": proof.YES, "description": "d"}, {"label": proof.NO, "description": "d"}]


@pytest.fixture
def root(repo: Path, write_record) -> Path:
    write_record(repo, SR)
    proof.set_plan(open_core(repo), "SR-001", "run the thing", "command")
    (repo / "proof").mkdir()
    (repo / "proof" / "run.txt").write_text("thing\n", encoding="utf-8")
    return repo


def _answer(root: Path, question: dict, label: str) -> str:
    """The hook's output for the answer as Claude Code hands it over."""
    asked = {"questions": [question]}
    payload = {"session_id": "s", "cwd": str(root), "hook_event_name": "PostToolUse",
               "tool_name": "AskUserQuestion", "tool_input": asked,
               "tool_response": {**asked, "answers": {question["question"]: label}}}
    out = io.StringIO()
    question_answer.main(stdin=io.StringIO(json.dumps(payload)), stdout=out, root=root)
    return out.getvalue()


def _answers(root: Path) -> list[dict]:
    return [e.payload for e in open_core(root).events() if e.kind == "question-answer"]


def test_a_yes_to_the_agents_own_wording_is_said_not_counted(root: Path) -> None:
    """IASO-004: the yes is logged, binds no proof, and the hook says so."""
    proof.set_evidence(open_core(root), "SR-001", "proof/run.txt", "it printed thing", True)
    own = {"question": "Did you see the thing working?", "header": "Proof",
           "multiSelect": False, "options": YES_NO}
    out = _answer(root, own, proof.YES)
    assert "not counted as a proof answer" in out and "--ask" in out
    assert not proof.owner_confirmed(open_core(root), "SR-001")
    # iaso's own question still counts, and says nothing of the kind
    filed = proof.ask(open_core(root), "SR-001", "s")["questions"][0]
    assert "not counted" not in _answer(root, filed, proof.YES)
    assert proof.owner_confirmed(open_core(root), "SR-001")
    assert "iaso's own proof question" in owner_text.PREMERGE_PROOF_NOT_CONFIRMED


def test_a_waiver_pick_iaso_did_not_file_is_said_not_counted(root: Path) -> None:
    own = {"question": "Run the full tests or waive?", "header": "Tests", "multiSelect": False,
           "options": [{"label": "Run it", "description": "d"},
                       {"label": WAIVE, "description": "d"}]}
    assert "not counted as a waiver" in _answer(root, own, WAIVE)
    assert not [e for e in open_core(root).events() if e.kind == "waiver"]


def test_a_pending_question_on_a_missing_record_loses_no_answer(root: Path) -> None:
    """IASO-005: the pending file names a record this checkout does not hold."""
    files.write_json_atomic(proof.questions_path(root, "s"), [
        {"key": "another question", "record": "SR-099", "hash": "h", "evidence_at": "t"}])
    own = {"question": "Did you see the sort working?", "header": "Proof",
           "multiSelect": False, "options": YES_NO}
    out = _answer(root, own, proof.YES)
    assert [a["answer"] for a in _answers(root)] == [proof.YES]
    assert "not counted as a proof answer" in out
    assert proof.question_of(None) is None


@pytest.mark.parametrize("label, picked", [
    (proof.EVALUATOR_OPTION + " (Suggested)", True),
    (proof.EVALUATOR_OPTION + " (Recommended)", True),
    (proof.EVALUATOR_OPTION, True),
    ("No, I check it myself", False)])
def test_the_evaluator_pick_is_read_with_a_suggestion_marker(root: Path, monkeypatch,
                                                           label: str, picked: bool) -> None:
    """IASO-006: the skill has the first option marked as the suggestion."""
    monkeypatch.setattr("iaso.understand.cmd_intent.own_session", lambda: "s")
    first = proof.EVALUATOR_OPTION + " (Suggested)" if picked else proof.EVALUATOR_OPTION
    open_core(root).log_append("events", "question-answer", {
        "session": "s", "via": "question-tool", "answer": label,
        "options": [{"label": label if picked else first},
                    {"label": "No, I check it myself"}]})
    if picked:
        proof.require_pick(open_core(root))
    else:
        with pytest.raises(CaptureError):
            proof.require_pick(open_core(root))


def test_passing_evidence_outside_the_repository_is_refused_when_recorded(
        root: Path, tmp_path_factory) -> None:
    """IASO-007: a scratch file shows the owner nothing; it never reads as shown working."""
    outside = tmp_path_factory.mktemp("scratch") / "proof-run.txt"
    outside.write_text("ok\n", encoding="utf-8")
    with pytest.raises(CaptureError, match="outside the repository"):
        proof.set_evidence(open_core(root), "SR-001", str(outside), "it ran", True)
    core = open_core(root)
    assert proof.evidence_of(core.index()["SR-001"]) is None
    assert [r["why"] for r in proof.not_shown(core, ["SR-001"])] == ["not run"]
    # a failed run is still named without its machine path
    proof.set_evidence(core, "SR-001", str(outside), "it broke", False)
    assert open_core(root).index()["SR-001"].fields["evidence"]["where"] == \
        "proof-run.txt (not kept)"


def test_a_guided_check_nobody_ran_waits_and_did_not_fail(root: Path) -> None:
    """IASO-026."""
    (root / "check.sh").write_text("echo thing\n", encoding="utf-8")
    record = proof.set_guided(open_core(root), "SR-001", "check.sh", "it prints thing",
                              "FAILED: is printed")
    rows = proof.not_shown(open_core(root), ["SR-001"])
    assert [r["why"] for r in rows] == [proof.WAITING] and proof.WAITING in NOT_SHOWN_WHY
    summary = record.fields["evidence"]["summary"]
    assert "not run yet" in summary and "Failed: FAILED:" not in summary
