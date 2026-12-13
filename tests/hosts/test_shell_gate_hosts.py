# ruff: noqa: F811
"""SR-553 (INT-164): the same shell rule on Codex and Hermes through the shared gate."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_codex import _installed_hook, _link_running_venv, project  # noqa: F401
from test_codex_guard_attempts import QUESTION, _denied, _hold, installed  # noqa: F401
from test_hermes import _hold as hermes_hold
from test_hermes import real_plugin  # noqa: F401

pytestmark = pytest.mark.sr("SR-553")


def test_codex_lets_a_scratch_write_through_and_refuses_a_commit(installed: Path) -> None:
    _hold(installed)
    ok = _installed_hook(installed, "PreToolUse", "Bash", {"command": "mkdir -p /tmp/iaso-x"})
    assert _denied(ok) == ""
    ok = _installed_hook(installed, "PreToolUse", "Bash", {"command": "pytest -q"})
    assert _denied(ok) == ""
    why = _denied(_installed_hook(installed, "PreToolUse", "Bash",
                                  {"command": "git commit -m x"})).lower()
    assert "question" in why and "commit" in why and "tests" in why


def test_hermes_lets_a_scratch_write_through_and_refuses_a_commit(project: Path,
                                                                  real_plugin) -> None:
    hermes_hold(project, "h-s", QUESTION)
    for command in ("mkdir -p /tmp/iaso-x", "pytest -q"):
        assert real_plugin.pre_tool_call(session_id="h-s", tool_name="terminal",
                                         args={"command": command}) is None, command
    refused = real_plugin.pre_tool_call(session_id="h-s", tool_name="terminal",
                                        args={"command": "git commit -m x"})
    why = (refused or {}).get("message", "").lower()
    assert "question" in why and "commit" in why and "tests" in why
