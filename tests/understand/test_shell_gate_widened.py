"""SR-553 (INT-164, DEC-810): the shell gate blocks the commands that change the work, by a
widened blocklist (no allowlist), and judges a destination by where it really is."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso.hosts.claude_code import pretool
from iaso.understand import gate

pytestmark = pytest.mark.sr("SR-553")

SESSION = "7f3a9c52-1d4e-4b6a-9a10-2c5d8e0f1b34"

BLOCKED = [
    "git stash push", "git stash pop", "git stash drop", "git stash apply", "git stash clear",
    "git stash -u",
    "echo x>f.py", "echo x > $HOME/f.py", "echo x | tee $OUT", "echo x | tee src/a.py",
    "rm src/a.py", "mv src/a.py src/b.py", "truncate -s 0 src/a.py", "rsync -a x/ src/",
    "install -m 644 x src/a.py", "curl -o src/a.py http://x", "wget -O src/a.py http://x",
    "find . -name '*.pyc' -delete", "ls | xargs rm", "awk -i inplace '{print}' src/a.py",
    "perl -pi -e 's/a/b/' src/a.py", "sed -i s/a/b/ src/a.py", "git add .", "git -C . add .",
    "git commit -m x", "git apply p.diff", "git checkout -- .", "git restore src/a.py",
    "git reset --hard", "git clean -fd", "git stash", "git merge other", "git rebase main",
    "git cherry-pick abc", "patch -p1 < p.diff", "ruff check --fix .", "ruff format .",
    "black .", "isort .", "prettier --write .", "cd src && rm a.py",
    "git checkout .", "git checkout main", "git checkout -b x", "git switch main", "git pull",
    "git revert HEAD", "git rm a.py", "git mv a b", "git am p.patch", "git tag x",
    "git branch x", "git push", "echo x >| a.py", "echo x >& a.py", "env rm a", "sudo rm a",
    "nohup rm a", "time rm a", "command rm a", "exec rm a", "nice rm a", "nice -n 5 rm a",
    "if true; then rm a; fi", "for f in a; do rm $f; done",
    "find . -name x -exec rm {} +", "find . -exec sed -i s/a/b/ {} +",
    "find . -execdir rm {} ;", "find . -ok rm {} ;", "unlink a", "rmdir d", "ed a.py",
]
ALLOWED = [
    "git stash list", "git stash show", "git stash show -p",
    "echo x > /tmp/f", "cp src/a.py /tmp/scratch/", "cp src/a.py ../outside/",
    "mv src/a.py /tmp/scratch/", "sed -i s/a/b/ /tmp/x.txt", "cd /tmp && echo x > f",
    "cd /tmp && rm f", "python -c 'print(1)'", "pytest -q", "grep -r x src", "git status",
    "git diff", "git branch --list", "git branch -a", "git branch", "git tag", "git tag -l",
    "git checkout", "echo x 2>&1", "echo x >&2", "echo x 2>/dev/null", "echo \"a > b\"",
    "echo 'a > b'", "find /tmp/x -exec rm {} +", "env FOO=1 ls", "time pytest -q",
    "ruff check .", "ruff format --check .", "ls src",
    "mkdir -p /tmp/iaso-x",
]


@pytest.fixture(autouse=True)
def _cwd(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (repo / "src").mkdir(exist_ok=True)
    monkeypatch.chdir(repo)


@pytest.mark.parametrize("command", BLOCKED)
def test_a_command_that_changes_the_work_is_blocked(repo: Path, command: str) -> None:
    assert pretool.shell_writes(command, repo), command


@pytest.mark.parametrize("command", ALLOWED)
def test_a_harmless_command_or_a_write_outside_the_repository_goes_through(
        repo: Path, command: str) -> None:
    assert not pretool.shell_writes(command, repo), command


def test_the_refusal_names_the_command_and_forbids_another_way(repo: Path) -> None:
    gate.close(repo, SESSION, "sha256:" + "ab" * 32, "your request is being checked")
    out = pretool.decide(repo, SESSION, "Bash", {"command": "rm src/a.py"})
    why = out["hookSpecificOutput"]["permissionDecisionReason"]
    low = why.lower()
    assert "`rm" in low and "your request is being checked" in low and "tests" in low, why
    assert "python -c" in low and "another way" in low, why
