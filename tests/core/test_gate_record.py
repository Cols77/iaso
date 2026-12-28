"""INT-170 plan item P14 (SR-608): each stage change keeps the record of the gate check that
allowed it (what it checked, by which models and versions, their verdicts and findings); a
change to anything it checked marks the gate stale and the next stage change re-runs it first;
two models that disagree hold the gate and become one owner question. Acceptance tests: they
fail until the gates keep their check record."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from core.test_stage_wiring import SESSION, _edit, _low, _run, loop  # noqa: F401  loop: fixture
from understand.test_read_job import record_text

from iaso.api import open_core
from iaso.capture import proof
from iaso.contracts import Judgment

pytestmark = pytest.mark.sr("SR-608")

RECORD = ".iaso/requirements/SR-040.md"


def _status(root: Path, capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    capsys.readouterr()
    assert _run(root, "status", "--json") == 0
    (data,) = json.loads(capsys.readouterr().out)
    return data


def _check(data: dict[str, Any], stage: str) -> dict[str, Any]:
    check = (data["stages"].get(stage) or {}).get("check")
    assert isinstance(check, dict), f"the {stage} gate kept no record of its check: " \
        f"{data['stages'].get(stage)}"
    return check


def _stale(data: dict[str, Any], stage: str) -> bool:
    held = data["stages"].get(stage) or {}
    return bool(held.get("stale") or held.get("state") == "stale"
                or (held.get("check") or {}).get("stale"))


class _Judge:
    """A judge reachable at model ``model-x``, version ``model-x-2026-12``: every pair benign."""

    name = "judge"
    version = "model-x-2026-12"

    def contradiction(self, _prompt: str, record: Any) -> Judgment:
        return Judgment(action="contradiction", subject=record.id, verdict="benign",
                        confidence=0.95, tier="accept", backend=f"judge:{self.version}",
                        fingerprint="f", reasons=("benign",), probability=0.95,
                        confidence_label="high")


@pytest.mark.sr("SR-608")
def test_608_ex1_a_reworded_requirement_marks_the_plan_gate_stale_and_proven_reruns_it(
        loop: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:  # noqa: F811
    from iaso import stages

    assert _run(loop, "gate", "clarify", "--intent", "INT-001", "--findings", _low(tmp_path)) == 0
    proof.set_evidence(open_core(loop), "SR-040", "README.md", "the command printed it", True)
    assert _run(loop, "gate", "plan", "--intent", "INT-001", "--findings", _low(tmp_path)) == 0
    assert stages.active(loop) == ("INT-001", "build")
    _check(_status(loop, capsys), "plan")
    assert not _stale(_status(loop, capsys), "plan")
    path = loop / RECORD                       # iaso's own write rewords SR-040 at build
    text = path.read_text(encoding="utf-8").replace("statement 40", "statement 40, reworded")
    stages.own_write(loop, path, text.encode("utf-8"))
    assert _stale(_status(loop, capsys), "plan"), \
        "a reworded requirement of the intent left the plan gate's check current"
    assert _edit(loop, "src/x.py") == {}, "a stale gate held an edit"
    capsys.readouterr()
    code = _run(loop, "done", "--intent", "INT-001")
    said = capsys.readouterr()
    text = said.out + said.err
    assert re.search(r"plan gate.*(stale|re-?ran|again)", text, re.I | re.S), \
        f"moving to proven did not first re-run the stale plan gate: {text}"
    assert code == 0 and stages.active(loop) == ("INT-001", "proven"), \
        f"the re-run plan gate passed, yet the loop did not reach proven: {text}"


@pytest.mark.sr("SR-608")
def test_608_ex2_the_gate_record_shows_what_was_checked_by_which_models_and_the_findings(
        loop: Path, write_record: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
        capsys: pytest.CaptureFixture[str]) -> None:  # noqa: F811
    from iaso.awareness import early

    write_record(loop, record_text(41, "Intent body totals"))   # a live record to judge against
    monkeypatch.setattr(early, "_backend", lambda core, backend: _Judge())
    assert _run(loop, "gate", "clarify", "--intent", "INT-001", "--findings", _low(tmp_path)) == 0
    check = _check(_status(loop, capsys), "clarify")
    hash_040 = open_core(loop).index()["SR-040"].hash
    assert "SR-040" in json.dumps(check.get("checked")) and hash_040 in json.dumps(check), \
        f"the record does not name the records it checked at their version: {check}"
    assert check.get("fingerprint"), f"no fingerprint of what the gate checked: {check}"
    verdicts = check.get("verdicts") or []
    assert verdicts and "model-x-2026-12" in json.dumps(verdicts), \
        f"the record does not name the judge's model version: {verdicts}"
    assert any(str(v.get("verdict")) == "benign" for v in verdicts if isinstance(v, dict)), \
        f"the judge's verdict is not kept: {verdicts}"
    assert "a low finding" in json.dumps(check.get("findings")), \
        f"the gate's findings are not kept: {check}"


@pytest.mark.sr("SR-608")
def test_608_ex3_judge_and_fallback_disagreeing_hold_the_gate_as_one_owner_question(
        loop: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:  # noqa: F811
    from iaso import questions, stages

    core = open_core(loop)
    for backend, verdict in (("judge:model-a-1", "benign"), ("judge:model-b-1", "contradicts")):
        # the judge's verdict and its fallback model's on SR-040, as the judge logs them
        core.log_append("events", "judgment", {
            "subject": "SR-040", "action": "approval", "verdict": verdict, "confidence": 0.9,
            "tier": "accept", "backend": backend, "fingerprint": "f",
            "model_version": backend.removeprefix("judge:"), "version_drift": False,
            "probability": 0.9, "confidence_label": "high"})
    capsys.readouterr()
    code = _run(loop, "gate", "clarify", "--intent", "INT-001", "--findings", _low(tmp_path))
    err = capsys.readouterr().err
    assert code == 1, "the gate passed while two models disagree on SR-040"
    assert stages.active(loop)[1] == "clarify"
    asked = [q for q in questions.open_(loop) if "SR-040" in json.dumps(q.get("records"))]
    assert len(asked) == 1, f"not one owner question on the disagreement: {asked}"
    assert "model-a-1" in json.dumps(asked) and "model-b-1" in json.dumps(asked), \
        f"the owner question does not name the two models: {asked}"
    assert "disagree" in err.lower(), f"the refusal does not name the disagreement: {err}"
    assert _edit(loop, ".plan-INT-001.md") == {}, "a model disagreement held an edit"
    capsys.readouterr()
    _run(loop, "gate", "clarify", "--intent", "INT-001", "--findings", _low(tmp_path))
    assert len([q for q in questions.open_(loop)
                if "SR-040" in json.dumps(q.get("records"))]) == 1, \
        "running the gate again asked the disagreement twice"


@pytest.mark.sr("SR-608")
@pytest.mark.parametrize("action, first, second", [
    ("ownership", "yes", "no"), ("intent-change", "change", "no-change"),
    ("dependency", "yes", "no"), ("contradiction", "extends", "benign")])
def test_608_ex3_verdicts_about_something_else_are_no_disagreement(
        loop: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],  # noqa: F811
        action: str, first: str, second: str) -> None:
    """report-908338b2: "does this diff serve SR-040?", asked of two commits, got two answers and
    held the gate. Entries as logged before today name nothing but the record and the action."""
    from iaso import questions

    core = open_core(loop)
    for backend, verdict in (("judge:model-a-1", first), ("judge:model-b-1", second)):
        core.log_append("events", "judgment", {
            "subject": "SR-040", "action": action, "verdict": verdict, "confidence": 0.9,
            "tier": "accept", "backend": backend, "fingerprint": "f",
            "model_version": backend.removeprefix("judge:"), "version_drift": False,
            "probability": 0.9, "confidence_label": "high"})
    capsys.readouterr()
    assert _run(loop, "gate", "clarify", "--intent", "INT-001", "--findings", _low(tmp_path)) == 0
    assert not questions.open_(loop)
    kept = [v for v in _check(_status(loop, capsys), "clarify")["verdicts"]
            if v.get("action") == action]
    assert kept and kept[-1]["verdict"] == second      # still in the gate's record (EX-2)


def test_608_ex3_the_owners_answer_settles_the_disagreement(
        loop: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:  # noqa: F811
    """Review 2026-12-22: the disagreement question is asked like the judge's and, once
    answered, holds the gate no more."""
    from iaso import questions
    from iaso.understand import judge

    core = open_core(loop)
    for backend, verdict in (("judge:model-a-1", "benign"), ("judge:model-b-1", "contradicts")):
        core.log_append("events", "judgment", {
            "subject": "SR-040", "action": "approval", "verdict": verdict, "confidence": 0.9,
            "tier": "accept", "backend": backend, "fingerprint": "f",
            "model_version": backend.removeprefix("judge:"), "version_drift": False,
            "probability": 0.9, "confidence_label": "high"})
    _run(loop, "gate", "clarify", "--intent", "INT-001", "--findings", _low(tmp_path))
    [asked] = [q for q in judge.unanswered(open_core(loop), SESSION)
               if "SR-040" in json.dumps(q.get("records"))]
    assert asked["options"], "the disagreement cannot be answered with the question tool"
    open_core(loop).log_append("events", "question-answer", {
        "session": SESSION, "question": asked["question"], "via": "question-tool",
        "answer": asked["options"][0]["label"], "options": asked["options"],
        "asked": {"job": asked.get("job"), "key": asked["key"], "principle": ""}})
    questions.answer(loop, asked["key"])     # as the question-answer hook closes it
    capsys.readouterr()
    _run(loop, "gate", "clarify", "--intent", "INT-001", "--findings", _low(tmp_path))
    assert "disagree" not in capsys.readouterr().err.lower(), "an answered disagreement held"
    assert not [q for q in questions.open_(loop) if "SR-040" in json.dumps(q.get("records"))
                and "disagree" in str(q.get("question"))]
