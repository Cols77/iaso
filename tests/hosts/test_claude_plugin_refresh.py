"""SR-619: the Claude Code plugin checks for its own update at session start."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from iaso.hosts.claude_code import plugin_refresh as pr

pytestmark = pytest.mark.sr("SR-619")


@pytest.fixture
def env(tmp_path: Path, monkeypatch):
    config = tmp_path / "claude"
    plugin = config / "plugins" / "cache" / "iaso" / "iaso" / "0.1.1"
    (plugin / ".claude-plugin").mkdir(parents=True)
    (plugin / ".claude-plugin" / "plugin.json").write_text('{"version": "0.1.1"}', "utf-8")
    entries = {"plugins": {"iaso@iaso": [{"scope": "user", "installPath": str(plugin),
                                          "version": "0.1.1"}]}}
    (config / "plugins" / "installed_plugins.json").write_text(json.dumps(entries), "utf-8")
    calls = tmp_path / "calls.txt"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "claude"
    fake.write_text(f'#!/bin/sh\necho "$@" >> {calls}\n', "utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(plugin))
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    root = tmp_path / "repo"
    root.mkdir()
    return root, config, calls


def _wait(calls: Path) -> str:
    import time
    for _ in range(50):
        if calls.exists():
            return calls.read_text("utf-8")
        time.sleep(0.1)
    return ""


def test_a_due_check_starts_the_update_once_per_period(env) -> None:
    root, _, calls = env
    assert pr.at_session_start(root, now=1e9) is None
    assert _wait(calls).strip() == "plugin update iaso@iaso -s user"
    calls.unlink()
    assert pr.at_session_start(root, now=1e9 + 60) is None      # not due again
    assert not calls.exists()


def test_an_update_on_disk_is_told_once_a_restart_is_needed(env) -> None:
    root, config, _ = env
    pr.at_session_start(root, now=1e9)
    path = config / "plugins" / "installed_plugins.json"
    data = json.loads(path.read_text("utf-8"))
    data["plugins"]["iaso@iaso"][0].update(version="0.1.2", installPath="/elsewhere/0.1.2")
    path.write_text(json.dumps(data), "utf-8")
    line = pr.at_session_start(root, now=1e9 + 60)
    assert line and "0.1.2" in line and "0.1.1" in line and "Restart" in line


def test_a_session_not_run_by_the_plugin_is_left_alone(env, monkeypatch) -> None:
    root, _, calls = env
    monkeypatch.delenv("CLAUDE_PLUGIN_ROOT")
    assert pr.at_session_start(root, now=1e9) is None
    assert not calls.exists()
