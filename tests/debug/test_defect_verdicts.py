# ruff: noqa: F811
"""SR-654 (INT-184): the diagnosis gives a verdict, and only ``fixable`` starts a fixer."""

from __future__ import annotations

from pathlib import Path

import pytest
from debug.flow import Flow, owner_asked
from debug.staged import diagnosis
from debug.test_selffix import (  # noqa: F401 - fixtures
    CASE,
    _git,
    fixes_add,
    iaso_repo,
    no_real_models,
)

from iaso import debug
from iaso.understand import selfdebug as kind

pytestmark = pytest.mark.sr("SR-654")


def verdict(name: str, **more) -> dict:
    return {"cause": "c", "path": "p", "verdict": name, **more}


def _queued(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    ids: list[str] = []
    monkeypatch.setattr(debug, "_queue_fix", lambda root, case_id, **_: ids.append(case_id))
    return ids


def _answer(repo: Path, label: str) -> None:
    from iaso.api import open_core

    core = open_core(repo)
    ask = next(c for c in debug.open_cases(repo) if c["id"] == CASE)["asked"]
    core.log_append_many("events", [("question-answer", {
        "session": "s", "question": ask["question"], "options": ask["options"],
        "answer": label, "via": "question-tool"})])
    kind.resume_picked(core, "s")


def test_ex1_a_cause_in_an_unlanded_branch_waits_on_it_and_goes_on_when_it_lands(
        iaso_repo: Path, monkeypatch) -> None:
    _git(iaso_repo, "checkout", "-q", "-b", "intent/sums")
    (iaso_repo / "sums.txt").write_text("x", "utf-8")
    _git(iaso_repo, "add", "sums.txt")
    _git(iaso_repo, "commit", "-q", "-m", "sums")
    _git(iaso_repo, "checkout", "-q", "main")
    flow = Flow(iaso_repo, fixes_add, diagnoses=[
        verdict("elsewhere", waits_on="intent/sums"), diagnosis()])
    out = flow.run()
    assert out.state == "aside" and "fix" not in flow.ran
    assert debug.state(flow.row) == "waiting" and flow.row["waiting"] == "intent/sums"
    queued = _queued(monkeypatch)
    debug.landed(iaso_repo, "HEAD")                 # a landing of something else
    assert queued == [] and flow.run().state == "aside"
    _git(iaso_repo, "merge", "-q", "--no-edit", "intent/sums")
    debug.landed(iaso_repo, "HEAD")
    assert queued == [CASE] and debug.state(flow.row) == "found"
    flow.diagnoser.answers = [diagnosis()]
    assert flow.run().state == "fixed"


def test_ex1_a_cause_that_is_another_case_goes_on_when_that_one_ends(
        iaso_repo: Path, monkeypatch) -> None:
    debug.open_case(iaso_repo, id="hook-other", kind="hook-error", target="x", detail="KeyError: y")
    flow = Flow(iaso_repo, fixes_add, diagnoses=[verdict("elsewhere", waits_on="hook-other")])
    assert flow.run().state == "aside" and flow.row["on"]["kind"] == "case"
    queued = _queued(monkeypatch)
    debug.finish(iaso_repo, "hook-other", proven="2026-12-24")
    assert queued == [CASE] and debug.state(flow.row) == "found"


def test_ex2_three_problems_become_three_cases_and_the_report_ends_with_them(
        iaso_repo: Path) -> None:
    parts = ["the total is wrong", "the line is said twice", "the file is never closed"]
    flow = Flow(iaso_repo, fixes_add, diagnoses=[verdict("several", parts=parts)])
    out = flow.run()
    assert out.state == "aside" and "fix" not in flow.ran
    made = [c for c in debug.open_cases(iaso_repo) if c["target"] == CASE]
    assert sorted(c["detail"] for c in made) == sorted(parts)
    assert sorted(flow.row["on"]["what"]) == sorted(c["id"] for c in made)
    for part in made[:2]:
        debug.finish(iaso_repo, part["id"], proven="2026-12-24")
    assert debug.state(flow.row) == "waiting"
    debug.finish(iaso_repo, made[2]["id"], closed="no longer fails")
    assert debug.state(flow.row) == "closed" and "parts" in flow.row["closed"]


@pytest.mark.parametrize("label, then", [
    ("Keep the behaviour (Recommended)", "left it parked"),
    ("Open an intent loop on it", "own change of the behaviour")])
def test_ex3_a_requirement_that_must_change_is_one_question_and_the_answer_ends_the_wait(
        iaso_repo: Path, label: str, then: str) -> None:
    flow = Flow(iaso_repo, fixes_add, diagnoses=[
        verdict("requirement", behaviour="sums are rounded to two decimals")])
    out = flow.run()
    assert out.state == "owner" and "fix" not in flow.ran
    assert debug.state(flow.row) == "needs the owner"
    (iaso_repo / ".iaso" / "session" / "s1").mkdir(parents=True, exist_ok=True)
    (text,) = owner_asked(iaso_repo, "s1")              # it reaches the owner, by one session
    assert "rounded to two decimals" in text and label in text
    assert owner_asked(iaso_repo, "s1") == [text] and owner_asked(iaso_repo, "s2") == []
    assert flow.run().state == "aside" and flow.ran.count("diagnosis") == 1     # asked once
    _answer(iaso_repo, label)
    assert debug.state(flow.row) == "waiting" and then in debug.casestate.waits_on(flow.row)
    assert owner_asked(iaso_repo, "s1") == []


def test_ex4_not_enough_evidence_says_what_is_missing_and_the_next_time_takes_it_up(
        iaso_repo: Path, monkeypatch) -> None:
    flow = Flow(iaso_repo, fixes_add, diagnoses=[
        verdict("evidence", missing="the text of the error"), diagnosis()])
    assert flow.run().state == "aside" and "fix" not in flow.ran
    assert "the text of the error" in flow.row["waiting"]
    queued = _queued(monkeypatch)
    debug.open_case(iaso_repo, id=CASE, kind="hook-error", target="stop",
                    detail="ValueError: add is wrong (SR-001)", log="Traceback: calc.py line 2")
    assert queued == [CASE] and flow.row["log"].startswith("Traceback")
    assert debug.state(flow.row) == "found"


@pytest.mark.parametrize("said", [
    {"cause": "c", "path": "p"},                            # no verdict
    verdict("maybe"), verdict("elsewhere"), verdict("several", parts=["only one"])])
def test_ex5_an_answer_with_no_usable_verdict_starts_no_fixer_and_is_asked_again(
        iaso_repo: Path, said: dict) -> None:
    flow = Flow(iaso_repo, fixes_add, diagnoses=[said, diagnosis()])
    out = flow.run()
    assert out.state == "fixed" and "no usable verdict" in out.rounds[0]
    assert flow.ran == ["check", "diagnosis", "diagnosis", "fix", "review"]
