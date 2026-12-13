# ruff: noqa: F811
"""SR-553 (INT-164, DEC-810): the widened shell rule and its refusal text on Codex and Hermes."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_codex import _installed_hook, _link_running_venv, project  # noqa: F401
from test_codex_guard_attempts import QUESTION, _denied, _hold, installed  # noqa: F401
from test_hermes import _hold as hermes_hold
from test_hermes import real_plugin  # noqa: F401

pytestmark = pytest.mark.sr("SR-553")


def _why_ok(why: str) -> bool:
    low = why.lower()
    return all(w in low for w in ("rm", "question", "tests", "python -c", "another way"))


def test_codex_refuses_rm_with_the_full_reason_and_lets_a_tmp_write_through(
        installed: Path) -> None:
    _hold(installed)
    why = _denied(_installed_hook(installed, "PreToolUse", "Bash", {"command": "rm src/calc.py"}))
    assert _why_ok(why), why
    for command in ("echo x > /tmp/f", "cp src/calc.py /tmp/scratch/"):
        assert _denied(_installed_hook(installed, "PreToolUse", "Bash",
                                       {"command": command})) == "", command


def test_hermes_refuses_rm_with_the_full_reason_and_lets_a_tmp_write_through(
        project: Path, real_plugin) -> None:
    hermes_hold(project, "h-w", QUESTION)
    refused = real_plugin.pre_tool_call(session_id="h-w", tool_name="terminal",
                                        args={"command": "rm src/calc.py"})
    assert _why_ok((refused or {}).get("message", "")), refused
    for command in ("echo x > /tmp/f", "cp src/calc.py /tmp/scratch/"):
        assert real_plugin.pre_tool_call(session_id="h-w", tool_name="terminal",
                                         args={"command": command}) is None, command
