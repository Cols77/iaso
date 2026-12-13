# ruff: noqa: F811
"""SR-551 (INT-164): each Hermes hook event has its own limit; a cut event is named in a
visible line and never fails open silently."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest
from test_hermes import _load_plugin, project  # noqa: F401

from iaso.hosts.hermes import install as hermes

pytestmark = pytest.mark.sr("SR-551")

SLOW = r'''
import json, sys, time
event = sys.argv[sys.argv.index("hook") + 1]
json.loads(sys.stdin.read() or "{}")
time.sleep(float(open(sys.argv[1], encoding="utf-8").read()))
print(json.dumps({"agent_context": ["slow done"], "owner_lines": [], "block": None,
                  "status_line": ""}))
'''


def _plugin(project: Path, tmp_path: Path, monkeypatch, seconds: float):
    fake = tmp_path / "slow_iaso.py"
    fake.write_text(SLOW, "utf-8")
    delay = tmp_path / "delay.txt"
    delay.write_text(str(seconds), "utf-8")
    plugin_dir = hermes.plugin_dir()
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "plugin.py").write_text(
        hermes.render("plugin.py", [sys.executable, str(fake), str(delay)], project), "utf-8")
    monkeypatch.chdir(project)
    return _load_plugin(plugin_dir, f"iaso_limits_{int(seconds * 10)}")


def test_each_event_has_its_own_limit_the_heavy_ones_at_the_claude_values(
        project: Path, tmp_path: Path, monkeypatch) -> None:
    plugin = _plugin(project, tmp_path, monkeypatch, 0)
    limits = plugin.EVENT_LIMITS_S
    assert limits["session-start"] == limits["prompt"] == limits["stop"] == 60.0
    assert limits["pre-tool"] == 10.0
    assert not hasattr(plugin, "TIMEOUT_S")


@pytest.mark.parametrize("event, call", [
    ("prompt", lambda p: p.pre_llm_call(session_id="s", user_message="hi", is_first_turn=False)),
    ("pre-tool", lambda p: p.pre_tool_call(session_id="s", tool_name="terminal",
                                           args={"command": "ls"})),
])
def test_ex1_ex3_a_hook_that_never_answers_is_cut_and_the_line_names_event_and_limit(
        project: Path, tmp_path: Path, monkeypatch, capsys, event: str, call) -> None:
    plugin = _plugin(project, tmp_path, monkeypatch, 30)
    plugin._started.add("s")
    plugin.EVENT_LIMITS_S[event] = 0.5
    began = time.monotonic()
    result = call(plugin)
    assert time.monotonic() - began < 10
    seen = repr(result) + capsys.readouterr().out + capsys.readouterr().err
    assert event in seen and "0.5" in seen and "cut" in seen, seen


def test_ex2_an_event_needing_more_than_five_seconds_is_not_cut(
        project: Path, tmp_path: Path, monkeypatch) -> None:
    plugin = _plugin(project, tmp_path, monkeypatch, 6)
    plugin._started.add("s")
    result = plugin.pre_llm_call(session_id="s", user_message="hi", is_first_turn=False)
    assert result and "slow done" in result["context"]
