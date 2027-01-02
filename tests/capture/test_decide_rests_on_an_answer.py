"""numer-u, 2027-01-02: four decisions the owner had answered were written with ``iaso decide``,
which took no answer: the judge never saw it, so none was approved."""

from __future__ import annotations

import pytest
from capture_helpers import log_prompt, run
from test_capture import DOC, PROMPT, calc, capture  # noqa: F401

from iaso.api import open_core
from iaso.understand import cmd_intent, files

SESSION = "s1"
ASK = ("decide", "--question", "Floats too?", "--chosen", "integers only", "--alt", "floats too")


def _jobs(repo) -> list[str]:
    return [p.read_text("utf-8") for p in files.jobs_dir(repo, SESSION).glob("judge*.json")]


@pytest.fixture
def asked(calc, monkeypatch):  # noqa: F811
    """A loop open on the owner's request, and their answer to one question in it."""
    monkeypatch.setenv("IASO_SESSION_ID", SESSION)
    request = log_prompt(calc, PROMPT, session=SESSION)
    cmd_intent.open_loop(calc, SESSION, request)
    answer = open_core(calc).log_append("events", "question-answer", {
        "session": SESSION, "question": "Floats too?", "options": ["integers only", "floats too"],
        "answer": "integers only", "via": "question-tool", "request": request}).digest
    return calc, answer


@pytest.mark.sr("SR-702")
def test_a_decision_takes_the_answer_it_rests_on_and_the_judge_reads_it(asked, capsys) -> None:
    repo, answer = asked
    assert run(repo, *ASK, "--answer", answer) == 0
    core = open_core(repo)
    bound, = [e.payload for e in core.events() if e.kind == "answer-bound"]
    assert bound["answer"] == answer and bound["asked"]["records"][0]["id"] == "DEC-001"
    job, = _jobs(repo)
    assert "DEC-001" in job
    assert "does not see these answers" not in capsys.readouterr().out


@pytest.mark.sr("SR-702")
def test_a_decision_without_it_names_the_answer_once_and_asks_for_no_reading(
        asked, capsys) -> None:
    repo, answer = asked
    assert run(repo, *ASK) == 0
    assert answer in capsys.readouterr().out and not _jobs(repo)
    assert run(repo, *ASK[:2], "Negative numbers?", *ASK[3:]) == 0
    assert answer not in capsys.readouterr().out


@pytest.mark.sr("SR-702")
def test_an_unknown_answer_is_refused_and_no_decision_is_written(asked, capsys) -> None:
    repo, _ = asked
    assert run(repo, *ASK, "--answer", "sha256:" + "0" * 64) == 2
    assert "no reply of the owner" in capsys.readouterr().err
    assert "DEC-001" not in open_core(repo).index()


@pytest.mark.sr("SR-250")
def test_a_capture_says_once_that_the_owner_never_switched_approval_on(calc, capsys,  # noqa: F811
                                                                       monkeypatch) -> None:
    monkeypatch.setenv("IASO_SESSION_ID", SESSION)
    assert capture(calc, DOC) == 0
    assert "/iaso auto-approve on" in capsys.readouterr().out
    assert capture(calc, {"updates": [{"id": "INT-001", "will": ["another thing"]}]}) == 0
    assert "/iaso auto-approve on" not in capsys.readouterr().out
