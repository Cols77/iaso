"""SR-291 EX-11: iaso loops repair brings stale handed-over loop copies in step."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import git

from iaso import guard
from iaso.understand import cmd_intent, files, gate, loops

pytestmark = pytest.mark.sr("SR-291")

OLD, NEW = "sa", "sb"
DIGEST = "sha256:" + "c" * 64


def _stale_pair(repo: Path, tmp_path: Path) -> Path:
    old = cmd_intent.open_loop(repo, OLD, DIGEST)
    data = files.read_json(old)
    data["intent"] = "INT-001"
    data["stages"]["clarify"] = {"state": "passed"}
    files.write_json_atomic(old, data)
    gate.close(repo, OLD, DIGEST, "your request is being checked")
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "impl/y", str(wt))
    assert cmd_intent.run("intent", ["adopt", "--root", str(wt), "--session", NEW]) == 0
    mine = cmd_intent.loop_path(wt, NEW, DIGEST)
    taker = files.read_json(mine)
    taker["stages"]["plan"] = {"state": "passed"}
    files.write_json_atomic(mine, taker)      # written without save(): the copy falls behind
    return old


def _repair(repo: Path, *argv: str) -> int:
    return loops.run("loops", ["repair", "--root", str(repo), *argv])


def test_the_dry_run_reports_a_stale_copy_and_apply_repairs_it(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture) -> None:
    monkeypatch.setattr(loops, "claude_sessions", lambda: {})
    old = _stale_pair(repo, tmp_path)
    before = old.read_text(encoding="utf-8")
    capsys.readouterr()
    assert _repair(repo) == 0
    out = capsys.readouterr().out
    assert "stages" in out and "repair" in out and old.read_text(encoding="utf-8") == before
    assert _repair(repo, "--apply") == 0
    assert files.read_json(old)["stages"]["plan"] == {"state": "passed"}
    assert "handed_to" in files.read_json(old)


def test_a_live_session_is_skipped_and_a_copy_handed_elsewhere_left_alone(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture) -> None:
    old = _stale_pair(repo, tmp_path)
    before = old.read_text(encoding="utf-8")
    monkeypatch.setattr(loops, "claude_sessions", lambda: {NEW: {"status": "busy"}})
    capsys.readouterr()
    assert _repair(repo, "--apply") == 0
    assert "skipped: live session" in capsys.readouterr().out
    assert old.read_text(encoding="utf-8") == before
    monkeypatch.setattr(loops, "claude_sessions", lambda: {})
    held = files.read_json(old)
    held["handed_to"] = {"root": str(tmp_path / "gone"), "session": "sz"}   # a missing worktree
    files.write_json_atomic(old, held)
    assert _repair(repo, "--apply") == 0
    assert "left alone" in capsys.readouterr().out
    assert files.read_json(old)["stages"] == held["stages"]


def test_apply_is_owner_only_for_agents() -> None:
    assert guard.denied_command("iaso loops repair --apply")
    assert guard.denied_command("iaso loops repair") is None
