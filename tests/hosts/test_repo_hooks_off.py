"""report-e3111f7f: the git that iaso's hooks run on their own runs no hook of the repository."""

from __future__ import annotations

import itertools
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from iaso import background, claims, launcher, log, selfdebug
from iaso.boundary import premerge, prepush
from iaso.cli import main
from iaso.hosts import common
from iaso.paths import IasoPaths
from iaso.understand import worker
from iaso.verify import policy

SRC = Path(__file__).resolve().parents[2] / "src"
SCRIPTS = ("post-index-change", "reference-transaction", "prepare-commit-msg", "commit-msg",
           "post-commit")
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="shell scripts as git hooks")


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True,
                          text=True).stdout


@pytest.fixture
def ran(repo: Path, tmp_path: Path):
    """The hooks folder lies in the work tree; ``ran()``: the scripts there that git ran since."""
    out = tmp_path / "ran"
    folder = repo / ".githooks"
    folder.mkdir()
    for name in SCRIPTS:
        (folder / name).write_text(f"#!/bin/sh\necho {name} >> '{out}'\n", encoding="utf-8")
        (folder / name).chmod(0o755)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "hooks")
    git(repo, "config", "core.hooksPath", ".githooks")
    times = itertools.count(1)

    def read() -> set[str]:
        said = set(out.read_text(encoding="utf-8").split()) if out.exists() else set()
        out.unlink(missing_ok=True)
        # a file touched and not changed: the next git status writes the index again. A new time
        # each call: git compares whole seconds, so the same one twice in a second is no change
        os.utime(repo / "README.md", (next(times),) * 2)
        return said

    read()
    git(repo, "status", "--porcelain")
    assert "post-index-change" in read()    # what iaso's own git must not do
    return read


def iaso(repo: Path, *argv: str, data: dict | None = None) -> str:
    done = subprocess.run([sys.executable, "-m", "iaso", *argv], cwd=repo, text=True,
                          input=json.dumps(data or {}), capture_output=True, check=True,
                          env={**os.environ, "PYTHONPATH": str(SRC)})
    return done.stdout + done.stderr


@pytest.mark.parametrize("host", [[], ["--host", "codex"],
                                  ["--host", "hermes", "--format", "json"]])
def test_no_hook_of_a_host_runs_a_script_of_the_repository(repo, ran, host):
    (repo / "new.py").write_text("x = 1\n", encoding="utf-8")
    for event in ("session-start", "prompt", "post-edit", "stop"):
        iaso(repo, "hook", event, *host, data={
            "session_id": "s", "cwd": str(repo), "prompt": "add x", "source": "startup",
            "tool_name": "Write", "tool_input": {"file_path": str(repo / "new.py")}})
        assert ran() == set(), event


def test_no_hook_runs_the_file_watcher_or_a_diff_program_of_the_repository(repo, tmp_path):
    out, script = tmp_path / "ran", repo / "p.sh"
    script.write_text(f"#!/bin/sh\necho x >> '{out}'\n", encoding="utf-8")
    script.chmod(0o755)
    for name in ("core.fsmonitor", "diff.external", "diff.t.textconv"):
        git(repo, "config", name, str(script))
    (repo / ".gitattributes").write_text("*.md diff=t\n", encoding="utf-8")
    (repo / "README.md").write_text("changed\n", encoding="utf-8")
    git(repo, "status", "--porcelain")
    assert out.exists()                     # what iaso's own git must not do
    out.unlink()
    for event in ("session-start", "prompt", "post-edit", "stop"):
        iaso(repo, "hook", event, data={
            "session_id": "s", "cwd": str(repo), "prompt": "add x", "source": "startup",
            "tool_name": "Write", "tool_input": {"file_path": str(repo / "README.md")}})
        assert not out.exists(), event
    with launcher.repo_hooks_off():
        policy.current_diff_digest(repo)
        policy.range_digest(repo, "HEAD")
    assert not out.exists()


def test_no_process_a_hook_leaves_work_to_runs_one(repo, ran):
    log.append(IasoPaths(repo), "events", "approval", {"by": "judge"})
    key = str(repo.resolve())
    assert background.ask(repo, "s", "commit", key=key, records={},
                          written=log._WRITTEN.pop(key))
    head = git(repo, "rev-parse", "HEAD")
    ran()
    for argv in (["understand", "worker", "--session", "s"], ["map"],
                 ["understand", "backlog", "--session", "s", "--queue-only"]):
        iaso(repo, *argv, "--root", str(repo))
        assert ran() == set(), argv
    assert git(repo, "rev-parse", "HEAD") != head       # the worker did make the commit


WORKER = ["understand", "worker", "--session", "s", "--once"]


@pytest.mark.parametrize("claims_self_debug", [False, True])
def test_the_jobs_of_a_worker_run_none(repo, ran, monkeypatch, claims_self_debug):
    """Files an agent can write never switch the scripts on: not a self-debug setting either."""
    if claims_self_debug:
        with (repo / ".iaso" / "config.yaml").open("a", encoding="utf-8") as f:
            f.write("\ndebug:\n  self_fix: true\n  source: /nowhere\n")
    monkeypatch.setattr(worker, "run_once", lambda core, session: git(repo, "status"))
    assert main([*WORKER, "--root", str(repo)]) == 0
    assert ran() == set()


def test_a_record_commit_that_fails_runs_none_to_the_workers_last_step(repo, ran):
    log.append(IasoPaths(repo), "events", "approval", {"by": "judge"})
    key = str(repo.resolve())
    assert background.ask(repo, "s", "commit", key=key, records={},
                          written=log._WRITTEN.pop(key))
    for name in ("user.name", "user.email"):
        git(repo, "config", name, "")
    git(repo, "config", "user.useConfigOnly", "true")
    head = git(repo, "rev-parse", "HEAD")
    ran()
    said = iaso(repo, "understand", "worker", "--session", "s", "--root", str(repo))
    assert ran() == set()
    assert "stays uncommitted" in said and git(repo, "rev-parse", "HEAD") == head


def test_the_fixers_commit_passes_the_checks_of_the_repository(repo, ran, monkeypatch):
    """A worker that may fix iaso itself commits the fix: the commit check must see it."""
    def fix(core, session):
        (repo / "fixed.py").write_text("x = 1\n", encoding="utf-8")
        git(repo, "add", "fixed.py")
        assert ran() == set()
        selfdebug._commit(repo, core, {"id": "report-1", "detail": "a fix"}, "sonnet")

    monkeypatch.setattr(worker, "run_once", fix)
    assert main([*WORKER, "--root", str(repo)]) == 0
    assert "commit-msg" in ran()


def test_a_command_the_agent_or_owner_runs_keeps_the_hooks(repo, ran, monkeypatch):
    monkeypatch.setattr("iaso.present.cli.run", lambda *_: bool(git(repo, "status")) - 1)
    assert main(["status", "--root", str(repo)]) == 0
    assert "post-index-change" in ran()


def test_a_child_that_is_not_iasos_git_keeps_the_hooks(repo, ran, monkeypatch):
    """The owner's test run and build start with ``child_env``; the environment set by the
    caller (a CI's own git setting) is kept and comes back."""
    for name, value in {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "user.name",
                        "GIT_CONFIG_VALUE_0": "ci"}.items():
        monkeypatch.setenv(name, value)
    before = dict(os.environ)
    with launcher.repo_hooks_off(), launcher.repo_hooks_off():
        assert git(repo, "config", "core.hooksPath").strip() == os.devnull
        assert git(repo, "config", "user.name").strip() == "ci"
        assert background.child_env() == {k: v for k, v in before.items()
                                          if k not in background.GIT_HOOK_VARS}
    assert dict(os.environ) == before


def test_iaso_still_finds_the_repositorys_hooks_folder(repo, ran):
    folder = repo / ".githooks"
    for name, marker in {**premerge.MARKERS, "pre-push": prepush.HOOK_MARKER}.items():
        (folder / name).write_text(marker, encoding="utf-8")
    with launcher.repo_hooks_off():
        assert common.missing_git_hooks(repo) == []
        assert premerge.hook_path(repo) == folder / premerge.HOOK
        assert prepush.hook_path(repo) == folder / "pre-push"
        assert claims._git_path(repo, "hooks/commit-msg") == folder / "commit-msg"
