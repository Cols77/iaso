"""SR-378 EX-3 (with SR-225): an ordinary request that reverses behaviour the owner confirmed
holds no edit and no shell command: the agent is told to ask the owner, and the work goes on
(owner, 2026-12-28). The check of a commanded request opens the gate the same way."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from fakes import FakeBackend, FakeVerify
from host.test_intent_change_gate import SESSION, records  # noqa: F401

from iaso.api import open_core
from iaso.hosts.claude_code import pretool, prompt
from iaso.understand import cmd_clarify, gate

pytestmark = pytest.mark.sr("SR-378")

REVERSE = "make add subtract instead, SR-001"


@pytest.fixture(autouse=True)
def _without_the_understanding_layer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prompt, "understand_lines", lambda ctx, core, digest, text: [])


def _say(repo: Path, hook_input, text: str) -> str:
    out = io.StringIO()
    payload = hook_input("UserPromptSubmit", prompt=text, session_id=SESSION)
    assert prompt.main(stdin=io.StringIO(payload), stdout=out, root=repo, verify=FakeVerify(),
                       backend=FakeBackend()) == 0
    return out.getvalue()


def test_ex3_a_reversing_request_is_asked_about_and_edits_go_on(
        records: Path, hook_input) -> None:  # noqa: F811
    said = _say(records, hook_input, REVERSE)
    assert "this may change SR-001" in said and "ask the owner about it now" in said
    assert not gate.is_closed(records, SESSION)
    assert pretool.decide(records, SESSION, "Edit", {"file_path": "src/add.py"}) == {}
    assert pretool.decide(records, SESSION, "Bash", {"command": "git add src/add.py"}) == {}
    assert cmd_clarify.wait(open_core(records), SESSION, timeout=5).state == "ready"
