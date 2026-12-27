"""An answer of the owner is never lost on its way to the judge: one attached to a record whose
text did not change is judged, one given about a branch's version is judged in that branch's work
copy, and "supported but not clear" with an answer on file never ends in silence. The judge model
is a stub."""

from __future__ import annotations

import importlib
import json
import subprocess
from pathlib import Path
from typing import Any

from host.test_answer_rejudge import ASK, answer, judge_jobs
from understand.fakes import FakeDispatcher
from understand.test_cascade_fast_track import approvals, judged, write
from understand.test_judge_job import MESSAGE, SESSION, log_prompt, requirement_text

from iaso.api import open_core
from iaso.capture.capture import capture
from iaso.understand import files, judge

world = importlib.import_module("host.test_answer_rejudge").world

DOUBT = "Whether the two seconds count on a phone."


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def _statement(root: Path, text: str, write_record: Any) -> None:
    write_record(root, requirement_text(
        1, "Pages load in two seconds", text, intent=1,
        examples=(("a public page", "it is requested", "it loads within 2 seconds"),)))


def _branch(world: Path, tmp_path: Path) -> Path:
    _git(world, "add", "-A")
    _git(world, "commit", "-q", "--no-verify", "-m", "records")
    tree = tmp_path / "branch"
    _git(world, "worktree", "add", "-q", "-b", "feat", str(tree))
    return tree


def _asked_on(root: Path, hash_: str, branch: str = "feat") -> None:
    """The open question ``root`` holds about SR-001 at ``hash_``, asked on ``branch``."""
    files.write_json_atomic(judge.questions_path(root, SESSION), [
        {"key": judge.question_key(ASK), "job": "judge-0000000000000000", "scope": "targeted",
         "branch": branch, "records": [{"id": "SR-001", "hash": hash_}], "question": ASK,
         "header": "Pages",
         "options": [{"label": "Public pages (Recommended)", "description": "Only those."},
                     {"label": "Every page", "description": "All of them."}]}])


def _notes(root: Path) -> str:
    path = files.session_dir(root, SESSION) / "agent_notes.json"
    return json.dumps(files.read_json(path) or [])


def _says(clear: bool = False, reason: str = DOUBT) -> FakeDispatcher:
    return FakeDispatcher({"judge": {"verdicts": [
        {"id": "SR-001", "verdict": "supported", "confidence": 0.6, "beyond": [],
         "contradicts": [], "clear": clear, "reason": reason}]}})


def _round(root: Path, **said: Any) -> Any:
    _, _, applied = judged(open_core(root), ["SR-001"], None, _says(**said))
    write(root, applied)
    return applied


def _plain(root: Path, text: str = "Public pages, as written") -> str:
    """The owner's answer to a question of the agent's own, tied to no record."""
    return open_core(root).log_append("events", "question-answer", {
        "session": SESSION, "via": "question-tool", "lineage": 1,
        "request": log_prompt(root, MESSAGE), "point": "pages", "question_id": "own-q",
        "question": "Is the rule right as written?", "answer": text, "purpose": "intent",
        "asked": {"key": "own-q", "scope": "unresolved", "records": []}}).digest


def _attach(root: Path, source: str) -> Any:
    core = open_core(root)
    same = core.index()["SR-001"].fields["statement"]
    return capture(core, {
        "intent": "INT-001", "updates": [{"id": "SR-001", "statement": same}],
        "answer_links": [{"source": source, "target": "SR-001", "point": "pages"}],
    }, prompt_digest=log_prompt(root, MESSAGE))


# ---- 1. an answer attached to an unchanged record ------------------------------------------


def test_a_newly_attached_answer_sends_the_unchanged_record_to_the_judge(world: Path) -> None:
    source = _plain(world)
    result = _attach(world, source)
    assert result.updated == ()                       # the record's text did not change
    [job] = judge_jobs(world)
    [entry] = job.inputs["records"]
    assert entry["id"] == "SR-001"
    assert source in [a["digest"] for a in entry["premise"]["answers"]]
    _attach(world, source)                            # the same answer again: judged once
    assert len(judge_jobs(world)) == 1


# ---- 2. the version the owner was asked about ----------------------------------------------


def test_an_answer_about_a_branchs_version_is_judged_in_that_work_copy(
        world: Path, hook_input: Any, write_record: Any, tmp_path: Path) -> None:
    tree = _branch(world, tmp_path)
    _statement(tree, "Public pages load within two seconds on a phone too", write_record)
    _asked_on(tree, open_core(tree).index()["SR-001"].hash)
    answer(world, hook_input, ASK, "Every page")       # the session's hooks run in main
    assert judge_jobs(world) == []
    [job] = judge_jobs(tree)
    [entry] = judge.recompute(open_core(tree), job)["records"]
    assert entry["hash"] == open_core(tree).index()["SR-001"].hash
    assert [a["answer"] for a in entry["premise"]["answers"]] == ["Every page"]


def test_an_answer_whose_work_copy_is_gone_is_said_and_judges_no_other_version(
        world: Path, hook_input: Any, tmp_path: Path) -> None:
    tree = _branch(world, tmp_path)
    _git(world, "worktree", "remove", "--force", str(tree))     # the branch is kept
    _asked_on(world, "sha256:" + "0" * 64)
    answer(world, hook_input, ASK, "Every page")
    assert judge_jobs(world) == []
    assert "SR-001" in _notes(world) and "feat" in _notes(world)


def test_an_answer_about_a_version_this_checkout_holds_too_is_judged_here(
        world: Path, hook_input: Any, tmp_path: Path) -> None:
    tree = _branch(world, tmp_path)
    _asked_on(world, open_core(world).index()["SR-001"].hash)
    answer(world, hook_input, ASK, "Every page")
    assert len(judge_jobs(world)) == 1 and judge_jobs(tree) == []


# ---- 3. supported, not clear, with an answer on file ---------------------------------------


def test_supported_but_not_clear_asks_once_with_the_answer_and_the_doubt(
        world: Path, hook_input: Any) -> None:
    _attach(world, _plain(world))
    assert approvals(_round(world)) == []
    [question] = judge.open_questions(open_core(world), SESSION)
    assert "Public pages, as written" in question["question"] and DOUBT in question["question"]
    assert "SR-001" not in question["question"]
    yes = question["options"][0]["label"]
    answer(world, hook_input, question["question"], yes, options=question["options"])
    # the same version again: iaso's own question is answered, so it is not asked twice
    applied = _round(world)
    assert approvals(applied) == []
    assert judge.open_questions(open_core(world), SESSION) == []
    assert "SR-001" in _notes(world) and DOUBT in _notes(world)    # and never silent


def test_a_doubt_the_judge_does_not_name_goes_to_the_agent_first(world: Path) -> None:
    _attach(world, _plain(world))
    _round(world, reason="")
    assert judge.open_questions(open_core(world), SESSION) == []
    assert "SR-001" in _notes(world)
    _round(world, reason="")                                       # then to the owner
    assert len(judge.open_questions(open_core(world), SESSION)) == 1


def test_a_reworded_version_still_not_clear_is_asked_about_again(
        world: Path, hook_input: Any, write_record: Any) -> None:
    _attach(world, _plain(world))
    _round(world)
    [question] = judge.open_questions(open_core(world), SESSION)
    answer(world, hook_input, question["question"], question["options"][0]["label"],
           options=question["options"])
    _statement(world, "Public pages load within two seconds, phones included", write_record)
    _round(world)
    [again] = judge.open_questions(open_core(world), SESSION)
    assert again["records"][0]["hash"] == open_core(world).index()["SR-001"].hash


def test_a_yes_an_agent_attached_never_approves_by_itself(world: Path) -> None:
    _attach(world, _plain(world, "Yes, as written"))
    assert approvals(_round(world)) == []
    assert open_core(world).status(["SR-001"])["SR-001"].confirmation == "proposed"
    assert [a["answers"] for a in approvals(_round(world, clear=True))]   # the judge decides
