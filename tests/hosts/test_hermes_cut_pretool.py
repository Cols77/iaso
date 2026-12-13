# ruff: noqa: F811
"""SR-551 (INT-164): when the Hermes pre-tool hook is cut, a write-class tool is blocked with
a message that the check was cut (try again); a read-class tool goes through."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_hermes import project  # noqa: F401
from test_hermes_event_limits import _plugin

pytestmark = pytest.mark.sr("SR-551")

WRITES = [
    ("write_file", {"path": "src/a.py", "content": "x"}),
    ("patch", {"path": "src/a.py", "old_string": "a", "new_string": "b"}),
    ("terminal", {"command": "rm src/a.py"}),
    ("delegate_task", {"goal": "change src/a.py"}),
]
READS = [("read_file", {"path": "src/a.py"}), ("search_files", {"pattern": "x"}),
         ("web_search", {"query": "x"})]


@pytest.fixture
def cut(project: Path, tmp_path: Path, monkeypatch):
    plugin = _plugin(project, tmp_path, monkeypatch, 30)
    plugin.EVENT_LIMITS_S["pre-tool"] = 0.3
    return plugin


@pytest.mark.parametrize("tool, args", WRITES)
def test_a_write_class_tool_is_blocked_when_the_check_is_cut(cut, tool: str, args: dict) -> None:
    result = cut.pre_tool_call(session_id="s", tool_name=tool, args=args)
    message = (result or {}).get("message", "").lower()
    assert (result or {}).get("action") == "block", result
    assert "cut" in message and "try again" in message, message


@pytest.mark.parametrize("tool, args", READS)
def test_a_read_class_tool_goes_through_when_the_check_is_cut(cut, tool: str, args: dict) -> None:
    assert cut.pre_tool_call(session_id="s", tool_name=tool, args=args) is None


@pytest.mark.parametrize("command", ["ls src", "git status", "pytest -q", "grep -r x src",
                                     "echo x 2>&1", "cat a.py 2>/dev/null"])
def test_a_plain_terminal_read_goes_through_when_the_check_is_cut(cut, command: str) -> None:
    assert cut.pre_tool_call(session_id="s", tool_name="terminal",
                             args={"command": command}) is None


@pytest.mark.parametrize("command", ["git commit -m x", "echo x > a.py", "sed -i s/a/b/ a.py",
                                     "env rm a", "find . -exec rm {} +"])
def test_a_terminal_write_is_blocked_when_the_check_is_cut(cut, command: str) -> None:
    result = cut.pre_tool_call(session_id="s", tool_name="terminal", args={"command": command})
    assert (result or {}).get("action") == "block", command
