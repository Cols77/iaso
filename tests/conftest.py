"""Shared fixtures for every lane (spec 12.4): ``repo``, ``write_record``, ``hook_input``."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

# A worktree's tests import the worktree's own source, not the install the venv points at.
_SRC = str(Path(__file__).resolve().parents[1] / "src")
if sys.path[:1] != [_SRC]:
    sys.path.insert(0, _SRC)
for _name in [n for n in sys.modules if n == "iaso" or n.startswith("iaso.")]:
    if not str(getattr(sys.modules[_name], "__file__", "") or "").startswith(_SRC):
        del sys.modules[_name]

pytest_plugins = ["loadbound"]

# A run started from a git hook (a landing, a debug job) inherits GIT_DIR and kin: every fixture's
# `git init` would then rewrite the host repository's shared config (report-2680054f). Dropped
# here, before any fixture or helper runs git.
from iaso.background import GIT_HOOK_VARS  # noqa: E402

for _name in GIT_HOOK_VARS:
    os.environ.pop(_name, None)

_KIND_DIRS = {"INT": "intents", "SR": "requirements", "DEC": "decisions", "FEAT": "features",
              "NC": "ncs"}
_ID_LINE = re.compile(r"^id:\s*['\"]?((?:INT|SR|DEC|FEAT|NC)-\d+)", re.MULTILINE)


def git(root: Path, *args: str) -> str:
    """Run git in ``root`` and return stdout (raises on failure)."""
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                            check=True, encoding="utf-8")
    return result.stdout


def shared_remote(root: Path, holds: str = "") -> str:
    """The address of a remote for ``root`` whose main holds the commit ``holds``, or nothing."""
    at = root.parent / f"{root.name}-shared.git"
    if not at.exists():
        git(root.parent, "init", "-q", "--bare", "-b", "main", str(at))
    if holds:
        git(root, "push", "-q", "--force", "--no-verify", str(at), f"{holds}:refs/heads/main")
    return str(at)


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--browser", action="store_true",
                     help="also collect tests/browser, the browser workspace lane")


def pytest_ignore_collect(collection_path: Path, config: pytest.Config) -> bool | None:
    """The browser workspace lane runs only when asked for: ``--browser``, or its path named
    (an argument's own parents are never asked here, so ``pytest tests/browser`` still runs)."""
    if collection_path.name == "browser" and collection_path.parent.name == "tests":
        return not config.getoption("--browser")
    return None


@pytest.fixture(autouse=True)
def sketch_settled(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """The clarify gate's wait for a design sketch (SR-631) is tested where a module says
    ``ASKS_SKETCH``; every other loop here goes on as one whose sketch is settled."""
    if not getattr(request.module, "ASKS_SKETCH", False):
        from iaso.understand import sketch

        monkeypatch.setattr(sketch, "holds", lambda *args: False)


@pytest.fixture(autouse=True)
def messages_by_hand(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """SR-745: a test that writes the message log itself stands in for the prompt hook; a module
    that tests which lines count says ``CHECKS_MESSAGES``."""
    if not getattr(request.module, "CHECKS_MESSAGES", False):
        from iaso import messagelog

        monkeypatch.setattr(messagelog, "known", lambda root, lines: [*lines])


@pytest.fixture(autouse=True)
def owner_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    """The test process stands in for the owner's interactive terminal: every owner-only
    question (``approvals.require_owner``) is answered "y". The guard's own tests
    (``tests/core/test_owner_terminal.py``) restore the real terminal check."""
    from iaso import approvals

    monkeypatch.setattr(approvals, "owner_terminal_answer", lambda question: "y")
    from iaso import log

    monkeypatch.setattr(log, "OWNER_HOOK", True)   # SR-537: fixtures stand in for the hooks

    # The agent's session marker, set by the host for every command an agent runs, must not
    # leak in: a test that needs it sets it itself.
    monkeypatch.delenv("IASO_AGENT_SESSION", raising=False)


# Variable families the machine running the tests may set; none may reach a test.
_ISOLATED_PREFIXES = ("CLAUDE_", "IASO_", "CODEX_", "HERMES_", "GITHEAD_")
_CREDENTIAL_PREFIXES = ("OPENROUTER_",)


@pytest.fixture(autouse=True)
def isolated_environment(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory,
                         monkeypatch: pytest.MonkeyPatch) -> None:
    """The one choke point for where a test runs: every host and iaso variable of the outer
    environment is removed, and the home directory (HOME, USERPROFILE, IASO_HOME) points
    into a temp dir, so no test reads the machine's real settings or credentials. The
    ``jev_live`` tests alone keep the real credentials and home (they call the live service)."""
    live = request.node.get_closest_marker("jev_live") is not None
    prefixes = _ISOLATED_PREFIXES if live else _ISOLATED_PREFIXES + _CREDENTIAL_PREFIXES
    for name in list(os.environ):
        if name.upper().startswith(prefixes):
            monkeypatch.delenv(name)
    # a test starts as a new call of iaso does: the loop an earlier one named is not its own
    from iaso import levels

    levels.forget()
    # report-dadc31d7: the heavy-job space floor is tested on its own, not on this disk
    monkeypatch.setenv("IASO_SKIP_SPACE_CHECK", "1")
    # report-1619d3a3: a detached worker a test starts waits for its session's next work; no
    # host says here that the session runs, so it goes soon after its last work
    monkeypatch.setenv("IASO_WORKER_LINGER_S", "3")
    # SR-531: what a test launches is never written into the machine's real process list
    monkeypatch.setenv("IASO_PROCLIST_DIR", str(tmp_path_factory.mktemp("processes")))
    if live:
        return
    home = tmp_path_factory.mktemp("home")
    for name in ("HOME", "USERPROFILE", "IASO_HOME"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.delenv("HOMEDRIVE", raising=False)
    monkeypatch.delenv("HOMEPATH", raising=False)


@pytest.fixture(autouse=True)
def jev_user_files(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory,
                   monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never read the real user-level JEV files (``~/.config/iaso/jev`` and
    ``judge.json``); only ``jev_live`` tests do, so a configured machine runs them."""
    if request.node.get_closest_marker("jev_live"):
        return
    from iaso.judgment import decider as jev

    home = tmp_path_factory.mktemp("user-config")
    monkeypatch.setattr(jev, "user_store_path", lambda: home / "judge")
    monkeypatch.setattr(jev, "user_config_path", lambda: home / "judge.json")


@pytest.fixture(autouse=True)
def every_record_is_the_sessions_work(request: pytest.FixtureRequest,
                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """SR-361: a session is asked only about records its branch changes; most tests' scratch
    repository sits on its default branch, so every record counts as its work there. Only
    ``work_scope`` tests run the real branch rule."""
    if request.node.get_closest_marker("work_scope"):
        return
    from iaso.understand import judge

    monkeypatch.setattr(judge, "work_ids", lambda core: set(core.index()))


@pytest.fixture(autouse=True)
def main_checkout_is_not_guarded(request: pytest.FixtureRequest,
                                 monkeypatch: pytest.MonkeyPatch) -> None:
    """SR-384: most tests' scratch repository sits on its default branch and calls the hooks;
    only ``main_guard`` tests run the real guard of main's checkout."""
    if request.node.get_closest_marker("main_guard"):
        return
    from iaso import main_guard

    monkeypatch.setattr(main_guard, "main_checkout", lambda directory, root: None)


@pytest.fixture(autouse=True)
def the_stage_judges_answer(request: pytest.FixtureRequest,
                            monkeypatch: pytest.MonkeyPatch) -> None:
    """No model runs in the tests, and a stage change waits for its judge (SR-594): where a test
    scripts no answer, the coverage and plan judges find nothing. ``stage_judge_away`` tests get
    the real thing."""
    if request.node.get_closest_marker("stage_judge_away"):
        return
    from iaso.judgment import JudgmentUnavailable
    from iaso.understand import coverage

    real = coverage.judge

    def judge(*args: object, **kwargs: object) -> list:
        try:
            return real(*args, **kwargs)
        except JudgmentUnavailable:
            return []
    monkeypatch.setattr(coverage, "judge", judge)


@pytest.fixture(autouse=True)
def the_disk_floor_is_not_the_test_machines(monkeypatch: pytest.MonkeyPatch) -> None:
    """SR-402: the scratch repositories sit in a temporary folder that may be short of space;
    only the work copy tests run the floor."""
    from iaso import selfdebug

    monkeypatch.setattr(selfdebug, "FLOOR_GB", 0)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A temporary git repository adopted by iaso (``.iaso/`` dirs) with one commit."""
    from iaso.commands import init_repo

    monkeypatch.delenv("IASO_AGENT_SESSION", raising=False)
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "Test")
    git(root, "config", "core.autocrlf", "false")
    init_repo(root)
    (root / "README.md").write_text("test repo\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "initial")
    return root


def _write_record(repo: Path, text: str, name: str | None = None) -> Path:
    match = _ID_LINE.search(text)
    if match is None:
        raise ValueError("record text has no id line")
    record_id = match.group(1)
    directory = repo / ".iaso" / _KIND_DIRS[record_id.split("-")[0]]
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (name or f"{record_id}.md")
    path.write_bytes(text.encode("utf-8"))
    return path


@pytest.fixture
def write_record() -> Callable[..., Path]:
    """``write_record(repo, text)`` writes a record file into the kind's directory."""
    return _write_record


@pytest.fixture
def hook_input() -> Callable[..., str]:
    """``hook_input(event, **fields)`` returns Claude Code hook stdin JSON."""

    def build(event: str, **fields: object) -> str:
        data: dict[str, object] = {
            "session_id": "test-session",
            "transcript_path": "",
            "cwd": ".",
            "hook_event_name": event,
        }
        data.update(fields)
        return json.dumps(data)

    return build
