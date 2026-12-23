"""SR-657: a debug case shows one real state, the same wherever it is shown."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from iaso import casestate, debug

PID_GONE = 2 ** 22 + 1      # above the kernel's largest pid: never alive


def _case(root: Path, **row) -> dict:
    row = {"id": "report-1", "kind": "report", "target": "flagged", "detail": "it broke",
           "state": "open", "opened": 1.0, **row}
    debug._write_case(root, row)
    return row


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / ".iaso").mkdir()
    return tmp_path


def _listed(root: Path, capsys) -> dict:
    debug._list(root, True)
    return json.loads(capsys.readouterr().out)


def test_ex1_a_reviewed_fix_not_in_main_is_fix_ready_and_not_resolved(repo, capsys) -> None:
    _case(repo, state="resolved", branch="debug/report-1")
    got = _listed(repo, capsys)
    assert got["cases"][0]["state"] == "fix ready"
    assert (got["open"], got["resolved"]) == (1, 0)
    (row,) = debug.loop_rows(repo)
    assert row["left"] == ["landing", "the live check"]


@pytest.mark.parametrize("why", [
    {"report": "round 1: no fix. Missing: the disk is full"}, {"stage": "held"},
    {"stage": "owner", "waiting": "no larger model is reachable here"}])
def test_ex4_a_technical_failure_waits_and_never_needs_the_owner(repo, capsys, why) -> None:
    row = _case(repo, **why)
    assert _listed(repo, capsys)["cases"][0]["state"] == "waiting"
    said = casestate.next_step(row)
    assert said[0].startswith("waits on ") and len(said[0]) > len("waits on ")
    assert said[1] != "the owner"
    assert "owner" not in debug.loop_rows(repo)[0]["waits"]


def test_only_a_question_reads_needs_the_owner(repo) -> None:
    row = _case(repo, stage="owner", waiting="which model?", question={"question": "which?"})
    assert casestate.state(row) == "needs the owner"
    assert casestate.next_step(row) == ("answer its question", "the owner")


def test_a_fixer_that_died_does_not_read_being_fixed(repo) -> None:
    row = _case(repo, stage="fix", round=1, pid=PID_GONE)
    assert casestate.state(row) == "found"


def test_the_order_puts_what_holds_work_up_first_then_ready_fixes_then_the_oldest() -> None:
    rows = [{"id": "new", "state": "open", "opened": 9.0},
            {"id": "old", "state": "open", "opened": 1.0},
            {"id": "ready", "state": "resolved", "branch": "debug/x", "opened": 8.0},
            {"id": "landing", "state": "open", "kind": "landing-step", "opened": 9.5},
            {"id": "keeper", "state": "open", "opened": 7.0},
            {"id": "copy", "state": "open", "opened": 7.5, "duplicate_of": "keeper"},
            {"id": "gone", "state": "resolved", "closed": "a duplicate"}]
    assert [r["id"] for r in casestate.order(rows)] == [
        "keeper", "landing", "ready", "old", "copy", "new"]


def test_a_state_change_is_dated_and_a_note_is_not(repo) -> None:
    _case(repo)
    debug._update(repo, ["report-1"], models=[{"stage": "evidence"}])
    assert "since" not in debug.all_cases(repo)[0]
    debug._update(repo, ["report-1"], stage="held")
    assert debug.all_cases(repo)[0]["since"] > 1
