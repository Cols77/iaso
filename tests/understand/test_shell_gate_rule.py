"""SR-553 (INT-164): while the edit gate is closed, harmless shell commands go through and only
commands that change the work are refused, with a reason that says why."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso.hosts.claude_code import pretool
from iaso.understand import gate

pytestmark = pytest.mark.sr("SR-553")
SESSION = "7f3a9c52-1d4e-4b6a-9a10-2c5d8e0f1b34"

HARMLESS = ["ls src", "grep -rn add src", "cat src/a.py", "pytest -q tests", "git status",
            "git diff", "printf x > /tmp/iaso-scratch.txt", "mkdir -p /tmp/iaso-scratch",
            "make 2>/dev/null"]
CHANGES = ["printf x > src/a.py", "echo x >> src/a.py", "echo x | tee src/a.py",
           "sed -i s/a/b/ src/a.py", "cp README.md src/b.py", "mv src/a.py src/c.py",
           "rm src/a.py", "touch src/n.py", "mkdir src/new", "chmod +x src/a.py",
           "ln -s a src/l", "dd if=/dev/zero of=src/z bs=1 count=1", "git add -A",
           "git commit -m x", "git apply p.diff", "patch -p1 < p.diff",
           "ruff check --fix src", "ruff format src"]


def refusal(out: dict) -> str:
    shown = out.get("hookSpecificOutput") or {}
    return shown.get("permissionDecisionReason", "") if shown.get(
        "permissionDecision") == "deny" else ""


@pytest.fixture
def waiting(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(repo)  # a relative path is judged against the real cwd
    gate.close(repo, SESSION, "sha256:" + "ab" * 32, "Which database should it use?")
    return repo


@pytest.mark.parametrize("command", HARMLESS)
def test_harmless_commands_go_through(waiting: Path, tmp_path: Path, command: str) -> None:
    """SR-553 EX-1, EX-4."""
    assert pretool.decide(waiting, SESSION, "Bash", {"command": command}) == {}


def test_a_scratch_folder_outside_the_repository_goes_through(waiting: Path,
                                                              tmp_path: Path) -> None:
    out = pretool.decide(waiting, SESSION, "Bash", {"command": f"mkdir {tmp_path}/scratch"})
    assert out == {}


@pytest.mark.parametrize("command", CHANGES)
def test_commands_that_change_the_work_are_refused_with_the_reason(waiting: Path,
                                                                   command: str) -> None:
    """SR-553 EX-2, EX-3: the refusal gives the gate's own reason, says changes and commits
    are on hold, and that reading, searching and tests still work."""
    text = refusal(pretool.decide(waiting, SESSION, "Bash", {"command": command})).lower()
    assert "on hold: which database should it use?" in text, command
    assert "commit" in text and "reading" in text and "tests" in text, command


def test_no_question_waiting_lets_everything_through(repo: Path) -> None:
    assert pretool.decide(repo, SESSION, "Bash", {"command": "git commit -m x"}) == {}
