"""SR-397 EX-10, report-f5491971: one lookup of the installed claude command, PATH first, then
the folders its installers use, so a process started with a PATH that lost it still finds it."""

from __future__ import annotations

from pathlib import Path

import pytest
from fakecommand import system_path
from understand.providers_helpers import write_command

from iaso.hosts.claude_code import claude_binary, claude_missing
from iaso.understand.dispatch.claude_code import ClaudeCodeDispatcher

pytestmark = pytest.mark.sr("SR-397")
LOST = system_path()   # a PATH without claude's folder


def _same(found: str | None, expected: Path) -> bool:
    """The file found is the one written (Windows spells ``.CMD`` for ``.cmd``: one file)."""
    return found is not None and Path(found).samefile(expected)


def _claude(folder: Path) -> Path:
    return write_command(folder / "claude", "")


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))   # Path.home() on Windows
    monkeypatch.delenv("APPDATA", raising=False)
    monkeypatch.setenv("PATH", LOST)
    return home


def test_a_lost_path_still_finds_claude_in_its_install_folder(home: Path) -> None:
    installed = _claude(home / ".npm-global" / "bin")
    assert _same(claude_binary(), installed)
    # the fixer's model calls go through the dispatcher's lookup, given the worker's own env
    assert ClaudeCodeDispatcher(env={"PATH": LOST}).available() is None


def test_the_path_comes_first_and_nothing_installed_is_none(home: Path, tmp_path: Path) -> None:
    on_path = _claude(tmp_path / "on-path")
    installed = _claude(home / ".local" / "bin")
    assert _same(claude_binary(str(on_path.parent)), on_path)
    assert _same(claude_binary(str(tmp_path / "empty")), installed)
    installed.unlink()
    assert claude_binary() is None


def test_an_update_caught_halfway_says_so_not_missing(home: Path) -> None:
    """Claude Code's auto-update leaves the installer's ``.claude-*`` file where the command
    was: the evaluator, the fixer and the dispatcher say it is being updated, not missing."""
    folder = home / ".npm-global" / "bin"
    folder.mkdir(parents=True)
    write_command(folder / "codex", "")
    assert claude_missing() == "the claude command was not found on this machine"
    (folder / ".claude-Xq3k9a").write_text("", encoding="utf-8")
    assert claude_binary() is None
    assert claude_missing() == "the claude command is being updated: try again in a minute"
    reason = ClaudeCodeDispatcher(env={"PATH": LOST}).available()
    assert reason == "the claude command is being updated: try again in a minute"
