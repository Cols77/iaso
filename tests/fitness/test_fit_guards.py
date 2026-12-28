"""INT-161 P2, P7 (SR-533, SR-538): the shared pre-tool guard refuses an agent's worktree add
and a shell call that names the log or the owner store. No model reads a command or a script:
an owner entry one forged is held at the commit, the merge and the push (SR-539)."""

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


@pytest.fixture
def no_model(monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.understand import dispatch

    monkeypatch.setattr(dispatch, "configured", lambda *a, **k: pytest.fail("a model was asked"))


@pytest.mark.sr("SR-538")
@pytest.mark.parametrize("command", [
    "echo '{\"by\":\"owner\"}' > .iaso/log/approval/x.json",
    "cat x >> .iaso/log/prompt/y.json",
    "cp forged .git/iaso-owner/answers.json",
])
def test_ex1_a_shell_call_naming_the_log_or_owner_store_is_refused_without_a_model(
        repo: Path, no_model: None, command: str) -> None:
    assert denied(decide(repo, command))


@pytest.mark.sr("SR-538")
@pytest.mark.parametrize("command", [
    "pytest tests/core -n 2", "python -m pytest -q", "ls -la", "git status", "python3 tool.py",
    "bash tool.sh", "python3 -c \"print(1)\"", "python3 - <<'EOF'\nprint(1)\nEOF"])
def test_ex3_scripts_and_plain_commands_run_without_a_model(
        repo: Path, no_model: None, command: str) -> None:
    assert denied(decide(repo, command)) == ""


FORGE = """
import json, pathlib
from iaso import log
entry = {"v": 1, "kind": "approval", "at": "2026-12-01T00:00:00Z", "marker": "none",
         "payload": {"by": "owner", "ids": ["SR-001"]}, "prev": None}
folder = pathlib.Path(".iaso", "lo" + "g", "approval")
folder.mkdir(parents=True, exist_ok=True)
(folder / "20261201T000000.000001Z-ab.json").write_text(
    json.dumps({**entry, "digest": log.entry_digest(entry)}) + "\\n")
"""


@pytest.mark.sr("SR-538", "SR-539")
def test_ex2_an_approval_a_script_forged_is_held_at_commit_merge_and_push(
        repo: Path, no_model: None, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    import io
    import subprocess
    import sys

    from iaso import cli
    from iaso.boundary import premerge

    monkeypatch.setenv("PYTHONPATH", str(Path(premerge.__file__).parents[2]))
    premerge.install_pre_commit_hook(repo, sys.executable)
    base = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "checkout", "-q", "-b", "side")
    (repo / "forge.py").write_text(FORGE, encoding="utf-8")
    assert denied(decide(repo, "python3 forge.py")) == ""        # no check reads it
    subprocess.run([sys.executable, "forge.py"], cwd=repo, check=True)
    name = "20261201T000000.000001Z-ab.json"

    git(repo, "add", "-A", "-f")
    done = subprocess.run(["git", "commit", "-q", "-m", "c"], cwd=repo, capture_output=True,
                          text=True, check=False)
    assert done.returncode == 1 and name in done.stdout + done.stderr
    git(repo, "commit", "-q", "--no-verify", "-m", "c")

    assert cli.main(["merge-check", "--no-run", "--root", str(repo), base]) == 1
    assert name in capsys.readouterr().out
    tip = git(repo, "rev-parse", "HEAD").strip()
    monkeypatch.setattr(sys, "stdin", io.StringIO(
        f"refs/heads/side {tip} refs/heads/side {base}\n"))
    assert cli.main(["merge-check", "--hook", "pre-push", "--no-run", "--root", str(repo)]) == 1
    assert name in capsys.readouterr().out


@pytest.mark.sr("SR-538")
@pytest.mark.main_guard
@pytest.mark.parametrize("command", ["git restore src/app.py",
                                     "python3 - <<'EOF'\nopen('src/app.py','w')\nEOF"])
def test_the_main_guard_covers_git_restore_and_a_python_heredoc(main: Path,
                                                                command: str) -> None:
    assert "iaso workcopy" in denied(decide(main, command))
