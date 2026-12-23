"""M6: the optional git ``pre-push`` hook (sp3 8, SR-051)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from merge_helpers import commit, git, write

from iaso import cli
from iaso.boundary import install_pre_push_hook
from iaso.boundary.prepush import HOOK_MARKER, ForeignHookError, uninstall_pre_push_hook

pytestmark = pytest.mark.sr("SR-262")

FOREIGN = "#!/bin/sh\necho foreign\n"


def _hook(root: Path) -> Path:
    return root / ".git" / "hooks" / "pre-push"


def test_installs_and_leaves_foreign_hook(repo: Path, capsys) -> None:
    """SR-051 EX-1: a foreign pre-push hook is unchanged and reported."""
    _hook(repo).parent.mkdir(parents=True, exist_ok=True)
    _hook(repo).write_text(FOREIGN, encoding="utf-8")
    with pytest.raises(ForeignHookError):
        install_pre_push_hook(repo, sys.executable)
    assert cli.main(["merge-check", "--install-pre-push", "--root", str(repo)]) == 1
    assert "foreign pre-push hook" in capsys.readouterr().err
    assert _hook(repo).read_text(encoding="utf-8") == FOREIGN
    _hook(repo).unlink()
    assert cli.main(["merge-check", "--install-pre-push", "--root", str(repo)]) == 0
    text = _hook(repo).read_text(encoding="utf-8")
    assert HOOK_MARKER in text and "-m iaso merge-check --hook pre-push" in text
    assert install_pre_push_hook(repo, sys.executable) == _hook(repo)  # idempotent


def test_uninstall_removes_only_iaso_hook(repo: Path, capsys) -> None:
    _hook(repo).parent.mkdir(parents=True, exist_ok=True)
    _hook(repo).write_text(FOREIGN, encoding="utf-8")
    assert uninstall_pre_push_hook(repo) is False
    assert cli.main(["merge-check", "--uninstall-pre-push", "--root", str(repo)]) == 0
    assert _hook(repo).read_text(encoding="utf-8") == FOREIGN
    _hook(repo).unlink()
    install_pre_push_hook(repo, sys.executable)
    assert uninstall_pre_push_hook(repo) is True
    assert not _hook(repo).exists()


def test_hooks_install_installs_pre_push(repo: Path) -> None:
    """R17: the merge-time check runs no tests because the one full run happens at push, so
    hooks install writes the pre-push hook by default."""
    assert cli.main(["hooks", "install", "--root", str(repo), "--launcher", "uv"]) == 0
    assert (repo / ".git" / "hooks" / "commit-msg").exists()
    assert HOOK_MARKER in _hook(repo).read_text(encoding="utf-8")


def test_hook_blocks_push_on_nonzero(repo: Path, tmp_path: Path) -> None:
    """SR-051 EX-2, SR-260 EX-3: main, whose report exits 4 (a question waits for the
    owner on SR-001; questions hold only the default branch, DEC-271), cannot be pushed
    through the hook."""
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-q", "origin", "main")
    before = git(repo, "rev-parse", "HEAD").strip()
    install_pre_push_hook(repo, sys.executable)
    write(repo, ".iaso/requirements/SR-001.md",
          "---\nid: SR-001\ntitle: New\nstatement: A new behaviour.\n---\n")
    commit(repo, "propose SR-001")   # no SR trailer: no proof is delivered (that would be 5)
    from iaso.api import open_core

    asked = repo / ".iaso" / "session" / "s1" / "judge_questions.json"
    asked.parent.mkdir(parents=True, exist_ok=True)
    asked.write_text(json.dumps([{
        "key": "is it new?", "question": "Is it new?", "header": "New", "job": "j1",
        "options": [{"label": "yes", "description": ""}],
        "records": [{"id": "SR-001", "hash": open_core(repo).index()["SR-001"].hash}]}]),
        encoding="utf-8")
    pushed = subprocess.run(["git", "push", "origin", "main"], cwd=repo, capture_output=True,
                            text=True, encoding="utf-8", errors="replace")
    assert pushed.returncode != 0, pushed.stdout + pushed.stderr
    assert 'on "New"' in pushed.stdout + pushed.stderr   # named by its title, no id (SR-374)
    probe = subprocess.run(["git", "ls-remote", str(remote), "refs/heads/main"],
                           capture_output=True, text=True)
    assert probe.stdout.split()[0] == before


def _landing(repo: Path, branch: str, build, message: str, *, ff: bool = False) -> None:
    """``build(repo)`` on ``branch``, merged into main (a merge commit, or a fast-forward), then
    the landing job as the post-merge hook starts it: its marker, its tidy commit."""
    from boundary.test_landing import head

    from iaso.api import open_core
    from iaso.boundary import landing

    before = head(repo)
    git(repo, "checkout", "-q", "-b", branch)
    build(repo)
    commit(repo, message)
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-verify", *(["--ff-only"] if ff else ["--no-ff", "-m", "m"]),
        branch)
    # a shared entry the landing's own process writes: its tidy commit takes it (SR-329)
    open_core(repo).log_append("events", "waiver", {"landing": branch})
    landing.land(repo, head(repo), before, checked=True)   # its merge check let it through


def _question_on(repo: Path, record_id: str) -> None:
    from iaso.api import open_core

    asked = repo / ".iaso" / "session" / "s1" / "judge_questions.json"
    asked.parent.mkdir(parents=True, exist_ok=True)
    asked.write_text(json.dumps([{
        "key": f"is {record_id} new?", "question": "Is it new?", "header": "New", "job": "j1",
        "options": [{"label": "yes", "description": ""}],
        "records": [{"id": record_id, "hash": open_core(repo).index()[record_id].hash}]}]),
        encoding="utf-8")


@pytest.mark.sr("SR-260")
def test_push_judges_only_what_no_landing_check_covered(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """report-ba903806: a push carrying landings whose own merge check let git record them (a
    merge commit, the landing job's tidy commit, a fast-forward), with a direct commit between
    them, is not judged again: not their unshown proofs, their waiting questions or the log
    entries they deleted on purpose, and no full run. A direct commit no landing's check
    covered still is."""
    from core.test_log_compaction import put

    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parents[2] / "src"))
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    git(repo, "remote", "add", "origin", str(remote))
    install_pre_push_hook(repo, sys.executable)
    entry = put(repo, "waiver", {"n": 0})   # a committed entry a landing deletes on purpose
    commit(repo, "a committed log entry")
    git(repo, "push", "-q", "origin", "main")

    def first(root: Path) -> None:
        write(root, ".iaso/requirements/SR-001.md",
              "---\nid: SR-001\ntitle: First\nstatement: A first behaviour.\n---\n")
        git(root, "rm", "-q", *[str(p) for p in (root / ".iaso" / "log" / "waiver").glob(
            f"*-{entry['digest'][7:15]}.json")])

    def second(root: Path) -> None:
        write(root, ".iaso/requirements/SR-002.md",
              "---\nid: SR-002\ntitle: Second\nstatement: A second behaviour.\n---\n")

    def third(root: Path) -> None:
        write(root, ".iaso/requirements/SR-003.md",
              "---\nid: SR-003\ntitle: Third\nstatement: A third behaviour.\n---\n")

    _landing(repo, "feat-1", first, "first\n\nSR: SR-001")       # proof not shown: 5 if judged
    write(repo, "notes.md", "n\n")
    commit(repo, "notes")                                          # a direct commit in between
    _landing(repo, "feat-2", second, "second\n\nSR: SR-002")
    _question_on(repo, "SR-002")                                   # a waiting question: 4
    _landing(repo, "feat-3", third, "third\n\nSR: SR-003", ff=True)
    assert "iaso: tidy after the landing of" in git(repo, "log", "--format=%s", "-8")

    pushed = subprocess.run(["git", "push", "origin", "main"], cwd=repo, capture_output=True,
                            text=True, encoding="utf-8", errors="replace")
    assert pushed.returncode == 0, pushed.stdout + pushed.stderr
    assert "already checked at their landing" in pushed.stdout + pushed.stderr
    probe = subprocess.run(["git", "ls-remote", str(remote), "refs/heads/main"],
                           capture_output=True, text=True)
    assert probe.stdout.split()[0] == git(repo, "rev-parse", "HEAD").strip()

    write(repo, "notes.md", "more\n")
    commit(repo, "more\n\nSR: SR-002")   # nothing checked this one: SR-002's question holds
    pushed = subprocess.run(["git", "push", "origin", "main"], cwd=repo, capture_output=True,
                            text=True, encoding="utf-8", errors="replace")
    assert pushed.returncode != 0, pushed.stdout + pushed.stderr
    assert 'on "Second"' in pushed.stdout + pushed.stderr


def test_hook_mode_reads_refs_and_allows_green(repo: Path, tmp_path: Path) -> None:
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    git(repo, "remote", "add", "origin", str(remote))
    install_pre_push_hook(repo, sys.executable)
    git(repo, "push", "-q", "origin", "main")  # a new branch with nothing touched: green
    write(repo, "notes.md", "n\n")
    commit(repo, "notes")
    pushed = subprocess.run(["git", "push", "origin", "main"], cwd=repo, capture_output=True,
                            text=True, encoding="utf-8", errors="replace")
    assert pushed.returncode == 0, pushed.stdout + pushed.stderr
