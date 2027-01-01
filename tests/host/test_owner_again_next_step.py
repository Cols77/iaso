"""An edit of a confirmed requirement says how the agent gets the owner's yes counted: a
benchmark run got four yeses to its own questions, none counted, and gave up."""

from __future__ import annotations

import importlib
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from host.test_answer_always_judged import _branch, _notes
from host.test_answer_rejudge import MESSAGE, judge_jobs
from understand.fakes import FakeDispatcher
from understand.test_cascade_fast_track import judged, write
from understand.test_judge_job import SESSION, log_prompt

from iaso.api import open_core
from iaso.approvals import approve
from iaso.hosts.claude_code import pretool, question_answer
from iaso.understand import files, judge

world = importlib.import_module("host.test_answer_rejudge").world

NEW = "Public pages load within one second"
UNASKED = {"verdicts": [{"id": "SR-001", "verdict": "beyond", "confidence": 0.5,
                         "beyond": ["one second"], "contradicts": [], "clear": False}],
           "questions": []}
OWN = f"SR-001 would now say: '{NEW}'. Do you confirm this wording?"


def _iaso(root: Path, script: str) -> str:
    """What ``script`` prints, run by a shell in ``root`` as the agent's session runs it."""
    env = {**os.environ, "CLAUDE_CODE_SESSION_ID": SESSION}
    shell = f'iaso() {{ "{sys.executable}" -m iaso "$@"; }}\n{script}'
    # by its path: on Windows a bare "bash" starts the Linux subsystem's, not the agent's Git Bash
    done = subprocess.run([shutil.which("bash") or "bash", "-c", shell], cwd=root, env=env,
                          capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stderr
    return done.stdout


def _reworded(world: Path, tmp_path: Path) -> tuple[Path, str]:
    """The confirmed SR-001 reworded in a work copy, no message named; what iaso printed."""
    approve(open_core(world), ["SR-001"])
    files.write_json_atomic(files.session_dir(world, SESSION) / "turn.json", {
        "turn_id": "t1", "prompt_digest": log_prompt(world, MESSAGE)})
    files.write_json_atomic(files.session_dir(world, SESSION) / "host.json", {})
    tree = _branch(world, tmp_path)
    (tree / "doc.json").write_text(json.dumps({"updates": [{"id": "SR-001", "statement": NEW}]}))
    return tree, _iaso(tree, "iaso capture --file doc.json")


def _asks(world: Path, hook_input: Any, question: str = OWN, said: str = "Yes") -> str:
    """What the hook, run in main, tells the agent about the owner's answer."""
    out = io.StringIO()
    question_answer.main(stdin=io.StringIO(hook_input(
        "PostToolUse", tool_name="AskUserQuestion", session_id=SESSION,
        tool_input={"questions": [{"question": question, "header": "Wording", "options": [
            {"label": "Yes", "description": ""}, {"label": "No", "description": ""}]}]},
        tool_response={"answers": {question: said}})), stdout=out, root=world)
    return json.loads(out.getvalue() or "{}").get("hookSpecificOutput", {}).get(
        "additionalContext", "")


@pytest.mark.main_guard
@pytest.mark.sr("SR-702")
def test_from_the_refusal_to_the_confirmed_wording_with_what_iaso_prints(
        world: Path, tmp_path: Path, hook_input: Any) -> None:
    tree, said = _reworded(world, tmp_path)
    [line] = [x for x in said.splitlines() if "needs the owner again" in x]
    assert "clarify --wait" in line and "naming SR-001" in line and "No terminal" in line
    [job] = judge_jobs(tree)                    # the session's own job, so it hears what comes
    judge.apply(open_core(tree), job, UNASKED)
    assert "naming SR-001" in _notes(world)     # the judge asked nothing: still a next step

    told = _asks(world, hook_input)
    assert "does not count for SR-001 yet" in told
    command = told.splitlines()[-1]
    out = io.StringIO()
    pretool.main(stdin=io.StringIO(hook_input("PreToolUse", tool_name="Bash", session_id=SESSION,
                                              tool_input={"command": command})),
                 stdout=out, root=world)
    assert "refused" not in out.getvalue(), out.getvalue()
    _iaso(world, command)                       # as printed, from main's checkout
    core = open_core(tree)
    [entry] = judge.entries_for(core, ["SR-001"])
    assert [a["answer"] for a in entry["premise"]["answers"]] == ["Yes"]
    assert core.index()["SR-001"].fields["statement"] == NEW
    _, _, applied = judged(core, ["SR-001"], None, FakeDispatcher({"judge": {"verdicts": [
        {"id": "SR-001", "verdict": "supported", "confidence": 0.95, "beyond": [],
         "contradicts": [], "clear": True, "reason": "they said yes to it"}]}}))
    write(tree, applied)
    assert open_core(tree).status(["SR-001"])["SR-001"].confirmation == "confirmed"
    assert "does not count" not in _asks(world, hook_input)     # nothing waits any more


@pytest.mark.sr("SR-613")
def test_iaso_ties_no_answer_itself(world: Path, tmp_path: Path, hook_input: Any) -> None:
    tree, _ = _reworded(world, tmp_path)
    bare = files.make_job("judge", SESSION, "judge.v1", {"records": ["SR-002"]})
    files.write_json_atomic(files.jobs_dir(tree, SESSION) / f"{bare.id}.json",
                            files.job_to_json(bare))    # as the question hook queues one
    assert "does not count" in _asks(world, hook_input)
    [entry] = judge.entries_for(open_core(tree), ["SR-001"])
    assert not entry["premise"].get("answers")
    assert "does not count" not in _asks(world, hook_input, "Shall I run the slow tests?")


@pytest.mark.sr("SR-706")
def test_where_the_owner_is_asked_nothing_the_line_sends_nobody_to_them(
        world: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    (home / ".config" / "iaso").mkdir(parents=True)
    (home / ".config" / "iaso" / "levels").write_text("preset: trial\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))    # the home folder on Windows
    tree, said = _reworded(world, tmp_path)
    assert "needs the owner again" in said and "clarify --wait" not in said
    judge.apply(open_core(tree), judge_jobs(tree)[0], UNASKED)
    assert "asked no question" in _notes(world) and "naming SR-001" not in _notes(world)


def test_an_update_that_changes_and_ties_nothing_is_still_refused(world: Path) -> None:
    (world / "doc.json").write_text(json.dumps({"updates": [{"id": "SR-001"}]}))
    with pytest.raises(AssertionError, match="takes"):
        _iaso(world, "iaso capture --file doc.json")
