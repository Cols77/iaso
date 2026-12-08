"""SR-508 (INT-155, DEC-757): before a filed report is queued for the fixer, the judge reads
whether it reports a fault or asks for new behaviour. New behaviour is never queued: the owner
gets one question (open an intent loop on it, or drop it). No judge reachable: not queued, said
once. The judge is stubbed at ``debug.classify_report(core, words)``, which answers ``"fault"``,
``"new-behaviour"`` or None (no judge reachable)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from iaso import debug, stale
from iaso.understand import judge

pytestmark = pytest.mark.sr("SR-508")

FAULT = "iaso capture crashes on an empty file"
WANT = "iaso should also export the records as CSV"


@pytest.fixture
def queued(monkeypatch) -> list[str]:
    calls: list[str] = []
    monkeypatch.setattr(debug, "_queue_fix", lambda root, case_id: calls.append(case_id))
    return calls


def _judge(monkeypatch, answer: str | None) -> None:
    monkeypatch.setattr(debug, "classify_report", lambda *a, **k: answer, raising=False)


def _asked(repo: Path) -> list[dict]:
    path = judge.questions_path(repo, stale.current_session(repo))
    return json.loads(path.read_text("utf-8")) if path.exists() else []


def test_ex1_a_fault_is_queued_for_the_fixer_as_today(repo: Path, queued, monkeypatch) -> None:
    _judge(monkeypatch, "fault")
    case_id = debug.flag(repo, FAULT)
    assert queued == [case_id] and _asked(repo) == []


def test_ex2_a_request_for_new_behaviour_is_not_queued_and_asks_the_owner_once(
        repo: Path, queued, monkeypatch) -> None:
    _judge(monkeypatch, "new-behaviour")
    debug.flag(repo, WANT)
    assert queued == []
    [question] = _asked(repo)
    text = json.dumps(question)
    assert "intent loop" in text and "drop" in text.lower()
    debug.flag(repo, WANT)          # the same report again asks nothing more
    assert len(_asked(repo)) == 1 and queued == []


def test_ex3_no_judge_reachable_means_not_queued_and_said_once(
        repo: Path, queued, monkeypatch, capsys) -> None:
    _judge(monkeypatch, None)
    assert debug.run("debug", ["--root", str(repo), "report", FAULT]) == 0
    first = capsys.readouterr().out
    assert queued == [] and "waits for the judge" in first
    debug.run("debug", ["--root", str(repo), "report", FAULT])
    assert "waits for the judge" not in capsys.readouterr().out      # said once
    assert queued == []
