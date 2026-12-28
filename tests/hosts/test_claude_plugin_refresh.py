"""SR-619: the Claude Code plugin checks for its own update at session start."""

from __future__ import annotations

import json
import subprocess
import sys
import time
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


def _start(root: Path) -> subprocess.Popen:
    """A session start in a process of its own, as the hook is."""
    code = ("import sys; from pathlib import Path; "
            "from iaso.hosts.claude_code import plugin_refresh as pr; "
            "pr.at_session_start(Path(sys.argv[1]))")
    return subprocess.Popen([sys.executable, "-c", code, str(root)])


def _calls(calls: Path, count: int) -> list[str]:
    """The updates asked for, once there are ``count`` of them (or 10 s have passed)."""
    lines: list[str] = []
    for _ in range(100):
        lines = calls.read_text("utf-8").splitlines() if calls.exists() else []
        if len(lines) >= count:
            break
        time.sleep(0.1)
    return lines


def test_every_session_start_checks_in_the_background(env) -> None:
    root, _, calls = env
    for count in (1, 2):
        assert _start(root).wait(timeout=30) == 0
        assert _calls(calls, count) == ["plugin update iaso@iaso -s user"] * count
        time.sleep(0.5)     # the fake update ends


def test_sessions_starting_together_share_one_check(env, tmp_path: Path) -> None:
    root, _, calls = env
    release = tmp_path / "release"
    fake = tmp_path / "bin" / "claude"      # an update that runs until released (30 s at most)
    fake.write_text(f'#!/bin/sh\necho "$@" >> {calls}\n'
                    f'for i in $(seq 300); do [ -e {release} ] && exit; sleep 0.1; done\n',
                    "utf-8")
    roots = [tmp_path / f"copy{i}" for i in range(10)]
    for each in roots:
        each.mkdir()
    # each start ends while the update still runs: no session waits for it
    assert [p.wait(timeout=25) for p in [_start(each) for each in roots]] == [0] * 10
    assert len(_calls(calls, 2)) == 1
    release.touch()
    time.sleep(1)
    assert _start(root).wait(timeout=30) == 0
    assert len(_calls(calls, 2)) == 2       # the next session start checks again


def test_an_update_on_disk_is_told_once_a_restart_is_needed(env) -> None:
    root, config, _ = env
    pr.at_session_start(root)
    path = config / "plugins" / "installed_plugins.json"
    data = json.loads(path.read_text("utf-8"))
    data["plugins"]["iaso@iaso"][0].update(version="0.1.2", installPath="/elsewhere/0.1.2")
    path.write_text(json.dumps(data), "utf-8")
    line = pr.at_session_start(root)
    assert line and "0.1.2" in line and "0.1.1" in line and "Restart" in line


def test_a_session_not_run_by_the_plugin_is_left_alone(env, monkeypatch) -> None:
    root, _, calls = env
    monkeypatch.delenv("CLAUDE_PLUGIN_ROOT")
    assert pr.at_session_start(root) is None
    assert not calls.exists()
