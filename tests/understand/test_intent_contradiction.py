"""report-0ac085dc: the clarify gate judges a new intent and its requirements against every
live intent and requirement, confirmed or not, and refuses while a contradicted one is
neither superseded nor decided; capture lets an intent supersede an intent."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from iaso.api import open_core
from iaso.contracts import Judgment, Target
from iaso.understand import cmd_intent, files

pytestmark = pytest.mark.sr("SR-222")

SESSION = "s1"
DIGEST = "sha256:" + "a" * 64
SAID = {"who": "staff", "situation": "weekly chores", "hurts": "the list is wrong",
        "success": "it is right", "out_of_scope": "reminders"}   # SR-630
RECUR = {"intent": {"problem": SAID, "quote": "tasks can recur every 3 days",
                    "title": "Recurring tasks",
                    "readback": "A task can recur: it comes back every N days."},
         "requirements": [{"title": "A recurring task comes back after N days",
                           "statement": "A recurring task is created again N days after it "
                                        "is done."}]}
NO_RECUR = {"intent": {"quote": "recurring tasks should be removed", "problem": SAID,
                       "title": "Remove recurring tasks",
                       "readback": "Recurring tasks are removed: no task comes back."},
            "requirements": [{"title": "No task recurs",
                              "statement": "A done task is never created again: recurring "
                                           "tasks are removed."}]}


class _Opposed:
    """A judge that finds every pair it is given contradicting."""

    name = "judge"

    def contradiction(self, prompt: str, record: Any) -> Judgment:
        return Judgment(action="contradiction", subject=record.id, verdict="contradicts",
                        confidence=0.9, tier="act", backend="judge", fingerprint="f")


def _run(repo: Path, *argv: str) -> int:
    return cmd_intent.run("intent", [*argv, "--root", str(repo), "--session", SESSION])


def _clean_findings(tmp_path: Path) -> str:
    path = tmp_path / "findings.json"
    path.write_text(json.dumps([]), encoding="utf-8")
    return str(path)


def _loop(repo: Path) -> dict[str, Any]:
    return files.read_json(cmd_intent.loop_path(repo, SESSION, DIGEST))


def _two_intents(repo: Path, monkeypatch: pytest.MonkeyPatch, second: dict) -> tuple[str, ...]:
    """An unconfirmed intent with its requirement, then ``second`` captured after it, with a
    judge that says they contradict; the loop is open."""
    from iaso.awareness import early
    from iaso.capture.capture import capture

    old_int, old_sr = capture(open_core(repo), RECUR).written[:2]
    new_int, new_sr = capture(open_core(repo), second).written[:2]
    monkeypatch.setattr(early, "_backend", lambda core, backend: _Opposed())
    cmd_intent.open_loop(repo, SESSION, DIGEST)
    return old_int, old_sr, new_int, new_sr


def test_an_intent_contradicting_an_unconfirmed_one_does_not_pass_the_clarify_gate(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture) -> None:
    """The gate judges the records itself: the agent's clean findings file does not let a
    contradicting intent through, and the earlier records are named with the way out."""
    old_int, old_sr, new_int, new_sr = _two_intents(repo, monkeypatch, NO_RECUR)
    gate_args = ("gate", "clarify", "--intent", new_int,
                 "--findings", _clean_findings(tmp_path))
    capsys.readouterr()
    assert _run(repo, *gate_args) == 1
    err = capsys.readouterr().err
    assert f"{new_int} contradicts {old_int}" in err and old_sr in err
    assert f'"supersedes": ["{old_int}"]' in err and "Ask the owner" in err
    loop = _loop(repo)
    assert loop["stages"]["clarify"]["state"] == "open" and "contradicted" in loop["stopped"]
    # superseding the earlier intent and its requirement settles it
    core = open_core(repo)
    core.add_link(new_int, "supersedes", Target(record=old_int))
    core.add_link(new_sr, "supersedes", Target(record=old_sr))
    assert _run(repo, *gate_args) == 0
    assert _loop(repo)["stages"]["clarify"]["state"] == "passed"


def test_a_decision_of_the_new_intent_on_the_earlier_records_settles_the_contradiction(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The owner was asked and answered: the decision names the records it decides."""
    old_int, old_sr, new_int, _ = _two_intents(repo, monkeypatch, {
        **NO_RECUR, "decisions": [{"question": "Do recurring tasks go?", "chosen": "yes",
                                   "alternatives": ["no"], "decides": ["INT-001", "SR-001"]}]})
    assert (old_int, old_sr) == ("INT-001", "SR-001")
    assert _run(repo, "gate", "clarify", "--intent", new_int,
                "--findings", _clean_findings(tmp_path)) == 0


def test_capture_lets_a_new_intent_supersede_an_earlier_one(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``supersedes`` in the intent links it over the earlier intent, which is live no more."""
    from iaso.awareness import early
    from iaso.capture.capture import CaptureError, capture
    from iaso.query import superseded_ids

    old_int, old_sr = capture(open_core(repo), RECUR).written[:2]
    with pytest.raises(CaptureError):
        capture(open_core(repo), {"intent": {**NO_RECUR["intent"], "supersedes": [old_sr]}})
    doc = {"intent": {**NO_RECUR["intent"], "supersedes": [old_int]},
           "requirements": [{**NO_RECUR["requirements"][0], "supersedes": [old_sr]}]}
    new_int = capture(open_core(repo), doc).written[0]
    assert {old_int, old_sr} <= superseded_ids(open_core(repo).index())
    monkeypatch.setattr(early, "_backend", lambda core, backend: _Opposed())
    assert early.intent_conflicts(open_core(repo), new_int) == ([], [])


@pytest.mark.sr("SR-594")
def test_a_judge_that_cannot_run_is_said_and_holds_the_gate(
        repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """INT-029: no rule stands in for the judge; the gate says what it did not check and, by
    SR-594 EX-5, leaves the change pending at once: waiting does not set up a judge."""
    from iaso.capture.capture import capture

    capture(open_core(repo), RECUR)
    new_int = capture(open_core(repo), NO_RECUR).written[0]
    cmd_intent.open_loop(repo, SESSION, DIGEST)
    capsys.readouterr()
    assert _run(repo, "gate", "clarify", "--intent", new_int,
                "--findings", _clean_findings(tmp_path)) == 1
    err = capsys.readouterr().err
    assert f"{new_int} not checked against" in err and "INT-001" in err
    assert "retry" in err and "/iaso go" in err


@pytest.mark.parametrize("named", ["old", "new"])
def test_the_gate_follows_the_intent_that_replaced_the_loops_own(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture, named: str) -> None:
    """Benchmark numer-j: the loop's own intent was captured a second time, the second replaced
    the first, and the gate went on judging the first against the second."""
    first, _, second, _ = _two_intents(repo, monkeypatch, {
        **RECUR, "intent": {**RECUR["intent"], "title": "Tasks that recur"}})
    gate = ("gate", "clarify", "--findings", _clean_findings(tmp_path), "--intent")
    assert _run(repo, *gate, first) == 1        # the loop is on the first
    assert f"iaso link {second} supersedes {first}" in capsys.readouterr().err
    open_core(repo).add_link(second, "supersedes", Target(record=first))
    assert _run(repo, *gate, first if named == "old" else second) == 0
    assert _loop(repo)["intent"] == second
    assert f"goes on with {second}" in capsys.readouterr().err


def test_keep_both_said_by_the_other_intents_decision_settles_it(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.capture.capture import capture

    first, sr, second, _ = _two_intents(repo, monkeypatch, NO_RECUR)
    gate = ("gate", "clarify", "--findings", _clean_findings(tmp_path), "--intent", first)
    assert _run(repo, *gate) == 1
    capture(open_core(repo), {"intent": second, "decisions": [
        {"question": "Keep both?", "chosen": "both", "alternatives": ["one"],
         "decides": [first, sr]}]})
    assert _run(repo, *gate) == 0
