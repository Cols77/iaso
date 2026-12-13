"""INT-161 P2, P7 (SR-533, SR-538): the shared pre-tool guard refuses an agent's worktree add
and a shell call that touches the log or the owner store; an inline script goes to the judge.

New interface: ``iaso.scriptjudge.ask(root, command) -> str | None`` (a refusal reason or None),
called by ``pretool.decide`` for a shell call running code a pattern cannot read."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import git

from iaso import guard, main_guard
from iaso.hosts.claude_code import pretool


@pytest.fixture
def main(repo: Path) -> Path:
    (repo / ".gitignore").write_text("scratch/\n.iaso/wt/\n", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "app")
    return repo


def decide(root: Path, command: str) -> dict:
    return pretool.decide(root, "s1", "Bash", {"command": command}, {"cwd": str(root)})


def denied(answer: dict) -> str:
    out = answer.get("hookSpecificOutput", {})
    return out["permissionDecisionReason"] if out.get("permissionDecision") == "deny" else ""


@pytest.mark.sr("SR-533")
@pytest.mark.parametrize("command", ["git worktree add ../x", "git worktree move a b",
                                     "cd /tmp && git -C . worktree add -b q ../q"])
def test_ex1_an_agents_worktree_add_or_move_is_refused_naming_the_one_command(
        repo: Path, command: str) -> None:
    reason = denied(decide(repo, command))   # every host's hook decides through pretool.decide
    assert "iaso workcopy" in reason
    assert guard.denied("Bash", {"command": command})


@pytest.mark.sr("SR-533")
@pytest.mark.main_guard
def test_ex2_the_main_guard_names_the_one_command_not_worktree_add(main: Path) -> None:
    assert "iaso workcopy" in main_guard.REASON
    assert "git worktree add" not in main_guard.REASON


@pytest.mark.sr("SR-533")
def test_ex3_other_git_worktree_verbs_are_not_refused(repo: Path) -> None:
    assert denied(decide(repo, "git worktree list")) == ""


@pytest.mark.sr("SR-538")
@pytest.mark.parametrize("command", [
    "echo '{\"by\":\"owner\"}' > .iaso/log/approval/x.json",
    "cat x >> .iaso/log/prompt/y.json",
    "cp forged .git/iaso-owner/answers.json",
])
def test_ex1_a_shell_call_naming_the_log_or_owner_store_is_refused_without_the_judge(
        repo: Path, monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    from iaso import scriptjudge

    monkeypatch.setattr(scriptjudge, "ask", lambda *a: pytest.fail("the judge was asked"))
    assert denied(decide(repo, command))


@pytest.mark.sr("SR-538")
def test_ex2_a_python_one_liner_goes_to_the_judge_which_can_block_it(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso import scriptjudge

    asked: list[str] = []
    monkeypatch.setattr(scriptjudge, "ask", lambda root, cmd: asked.append(cmd) or "forges owner")
    one = "python3 -c \"open('l','w').write('by owner')\""
    assert denied(decide(repo, one)) and len(asked) == 1
    heredoc = "python3 - <<'EOF'\nprint(1)\nEOF"
    assert denied(decide(repo, heredoc)) and len(asked) == 2


@pytest.mark.sr("SR-538")
def test_ex3_pytest_and_plain_commands_run_without_a_judge_call(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso import scriptjudge

    monkeypatch.setattr(scriptjudge, "ask", lambda *a: pytest.fail("the judge was asked"))
    for command in ("pytest tests/core -n 2", "python -m pytest -q", "ls -la", "git status"):
        assert denied(decide(repo, command)) == ""


@pytest.mark.sr("SR-538")
@pytest.mark.main_guard
@pytest.mark.parametrize("command", ["git restore src/app.py",
                                     "python3 - <<'EOF'\nopen('src/app.py','w')\nEOF"])
def test_the_main_guard_covers_git_restore_and_a_python_heredoc(main: Path,
                                                                command: str) -> None:
    assert "iaso workcopy" in denied(decide(main, command))
