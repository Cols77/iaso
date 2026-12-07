"""report-59f4d97f: in the unattended Hermes smoke the evaluator could not check, and the agent
ran `iaso proof SR-001 --no-evaluator --evidence ... --passed`: the owner's pick was gone and its
own evidence let the merge through. Only the owner's own answer clears their pick."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso.api import open_core
from iaso.capture import proof
from iaso.cli import main

pytestmark = pytest.mark.sr("SR-396")
SR = "---\nid: SR-001\ntitle: Thing\nstatement: The thing works.\n---\n"
OTHER = "No, I check it myself"


@pytest.fixture
def root(repo: Path, write_record, monkeypatch) -> Path:
    for name in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID", "CODEX_THREAD_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("iaso.stale.current_session", lambda root: "s")
    write_record(repo, SR)
    proof.set_plan(open_core(repo), "SR-001", "run the thing", "command", None, True)
    return repo


def _picked(root: Path) -> bool:
    core = open_core(root)
    return proof.evaluator_picked(core.index()["SR-001"], core)


def test_the_agent_cannot_clear_the_owners_pick(root: Path, capsys) -> None:
    assert main(["proof", "SR-001", "--no-evaluator", "--root", str(root)]) == 2
    err = capsys.readouterr().err
    assert "only their own answer clears it" in err and "--ask" in err
    assert _picked(root)


def test_the_owners_own_answer_declining_the_evaluator_clears_it(root: Path) -> None:
    open_core(root).log_append("events", "question-answer", {
        "session": "s", "via": "question-tool", "answer": OTHER,
        "options": [{"label": proof.EVALUATOR_OPTION}, {"label": OTHER}]})
    assert main(["proof", "SR-001", "--no-evaluator", "--root", str(root)]) == 0
    assert not _picked(root)


def test_a_proof_with_no_pick_is_not_held(repo: Path, write_record, monkeypatch) -> None:
    monkeypatch.setattr("iaso.stale.current_session", lambda root: "s")
    write_record(repo, SR)
    proof.set_plan(open_core(repo), "SR-001", "run the thing", "command")
    assert main(["proof", "SR-001", "--no-evaluator", "--root", str(repo)]) == 0
