"""An owner's answer that matches no waiting judge question is said to the agent at once, with
the exact question to ask (benchmark pass of 2026-12-25: numer, autog, dbgf and forge each
asked a waiting question again and again and were never told its answer had not counted)."""

from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from host.test_answer_rejudge import (  # noqa: F401  world: fixture
    SESSION,
    judge_asks,
    logged,
    world,
)

from iaso.api import open_core
from iaso.hosts.claude_code import question_answer
from iaso.understand import files, judge, rewordcheck

pytestmark = pytest.mark.sr("SR-609")

NUMER = ("When you run nlsolve with --analyze on a matrix that is not square, should it still "
         "analyze it as it does today, or refuse it with an error?")
FILED = f'{NUMER}\n\nYou said: "non-square matrices for solver mode"'
ADDED = f"{NUMER} Your words limit the non-square rule to solver mode."
SHOWN = [{"label": "Keep analyze as it is (Recommended)", "description": "No error."},
         {"label": "Refuse it in analyze too", "description": "One error line, exit 1."}]


def _says(root: Path, hook_input: Any, *asked: tuple[str, str],
          options: list[dict[str, str]] = SHOWN) -> str:
    """The question tool returns each ``(question, picked)`` in one call; what the agent reads."""
    payload = hook_input("PostToolUse", tool_name="AskUserQuestion", session_id=SESSION,
                         tool_input={"questions": [
                             {"question": q, "header": "Analyze", "options": options,
                              "multiSelect": False} for q, _ in asked]},
                         tool_response={"answers": dict(asked)})
    out = io.StringIO()
    assert question_answer.main(stdin=io.StringIO(payload), stdout=out, root=root) == 0
    text = out.getvalue()
    return json.loads(text)["hookSpecificOutput"]["additionalContext"] if text.strip() else ""


def _to_ask(said: str) -> dict[str, Any]:
    """The question the agent is told to ask, read back from the line."""
    return json.loads(next(x for x in said.splitlines() if x.startswith("{")))


def test_an_added_sentence_counts_for_nothing_and_the_agent_gets_the_exact_question(
        world: Path, hook_input) -> None:  # noqa: F811
    judge_asks(world, (FILED, ["SR-001"]))
    said = _says(world, hook_input, (ADDED, SHOWN[0]["label"]))
    assert "matches no question" in said
    ask = _to_ask(said)
    assert ask["question"] == FILED
    assert [o["label"] for o in ask["options"]] == ["Public pages (Recommended)", "Every page"]
    (entry,) = logged(world)
    assert "asked" not in entry
    assert len(judge.unanswered(open_core(world), SESSION)) == 1
    # asked as told, the answer counts and nothing more is said
    assert "matches no question" not in _says(
        world, hook_input, (ask["question"], "Every page"), options=ask["options"])
    assert judge.unanswered(open_core(world), SESSION) == []


def test_a_wording_the_agent_registered_is_the_one_it_is_told_to_ask(
        world: Path, hook_input, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    judge_asks(world, (FILED, ["SR-001"]))
    monkeypatch.setattr(rewordcheck, "check_now", lambda core, job: True)   # same meaning
    judge.reword(open_core(world), SESSION, [judge.question_key(FILED)], NUMER, "Analyze", SHOWN)
    ask = _to_ask(_says(world, hook_input, (ADDED, SHOWN[0]["label"])))
    assert ask == {"question": NUMER, "header": "Analyze", "options": SHOWN}


def test_a_question_waiting_in_the_loops_work_copy_is_named(
        world: Path, hook_input, tmp_path: Path) -> None:  # noqa: F811
    wt = tmp_path / "wt"
    subprocess.run(["git", "worktree", "add", "-b", "side", str(wt)], cwd=world, check=True,
                   capture_output=True)
    files.write_json_atomic(judge.questions_path(wt, SESSION), [{
        "key": judge.question_key(FILED), "question": FILED, "job": "j", "header": "Analyze",
        "options": SHOWN, "records": [{"id": "SR-001", "hash": "h"}]}])
    assert _to_ask(_says(world, hook_input, (ADDED, SHOWN[0]["label"])))["question"] == FILED


def test_nothing_is_said_when_no_question_waits_or_the_answer_matched(
        world: Path, hook_input) -> None:  # noqa: F811
    assert "matches no question" not in _says(world, hook_input, (ADDED, SHOWN[0]["label"]))
    judge_asks(world, (FILED, ["SR-001"]))
    # the waiting question is answered in the same call as one of the agent's own
    assert "matches no question" not in _says(
        world, hook_input, ("Run the slow tests now?", SHOWN[1]["label"]),
        (FILED, SHOWN[0]["label"]))


# --- the line iaso adds ("You said ...") left out by the agent: the saved autog and dbgf cases

AUTOG = "Should flowr get a validate command, or does validation happen inside run and inspect?"
DBGF = ("Where should --ttl go on a PUT, TX_PUT or BATCH put line: at the end of the line after "
        "the value, or right after the key?")


def _filed(world: Path, *asked: tuple[str, str, str]) -> None:  # noqa: F811
    """The judge's waiting questions: ``(text, iaso's added line, first option)`` each."""
    index = open_core(world).index()
    files.write_json_atomic(judge.questions_path(world, SESSION), [
        {"key": judge.question_key(f"{text}\n\n{line}"), "question": f"{text}\n\n{line}",
         "bare": text, "job": f"judge-{n:016d}", "header": "Point",
         "records": [{"id": "SR-001", "hash": index["SR-001"].hash}],
         "options": [{"label": first, "description": "One."},
                     {"label": "Right after the key", "description": "Two."}]}
        for n, (text, line, first) in enumerate(asked)])


@pytest.mark.parametrize(("text", "filed", "shown"), [
    (AUTOG, "No separate validate command; validation happens inside run and inspect",
     "Inside run and inspect (recommended)"),
    (DBGF, "At the end of the line", "End of line, after the value (recommended)")])
def test_the_question_without_iasos_line_counts_whatever_the_options_say(
        world: Path, hook_input, text: str, filed: str, shown: str) -> None:  # noqa: F811
    _filed(world, (text, 'You said on 2026-12-25T08:00:38Z: "Add a flag"', filed))
    options = [{"label": shown, "description": "x"}, {"label": "The other", "description": "y"}]
    assert "matches no question" not in _says(world, hook_input, (text, shown), options=options)
    assert judge.unanswered(open_core(world), SESSION) == []
    (entry,) = logged(world)
    # the judge reads the options the owner saw, not the ones it had written
    assert [o["label"] for o in entry["options"]] == [shown, "The other"]
    assert entry["answer"] == shown and "free_text" not in entry


def test_an_unrelated_answer_never_brings_back_a_question_the_owner_dismissed(
        world: Path, hook_input) -> None:  # noqa: F811
    """A dismissed question still waits and is logged nowhere (SR-361 EX-4, report-d68541b7)."""
    judge_asks(world, (FILED, ["SR-001"]))
    assert "matches no question" not in _says(
        world, hook_input, ("Which editor theme do you want for the docs site?", "Dark"))


def test_a_question_reworded_in_full_is_still_recognised(
        world: Path, hook_input) -> None:  # noqa: F811
    judge_asks(world, (FILED, ["SR-001"]))
    said = _says(world, hook_input, (
        "When you run --analyze on a matrix that is not square, should nlsolve analyze it as "
        "it does today, or refuse it?", SHOWN[0]["label"]))
    assert _to_ask(said)["question"] == FILED


def test_the_same_text_under_two_quotes_counts_for_neither(
        world: Path, hook_input) -> None:  # noqa: F811
    _filed(world, (DBGF, 'You said: "Add a flag"', "End"), (DBGF, 'You said: "On BATCH"', "End"))
    said = _says(world, hook_input, (DBGF, SHOWN[0]["label"]))
    assert "matches no question" in said
    assert len([x for x in said.splitlines() if x.startswith("{")]) == 2
    assert len(judge.unanswered(open_core(world), SESSION)) == 2
