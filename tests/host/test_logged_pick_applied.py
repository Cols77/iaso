"""Case report-303ba497: a version pick the owner made, logged but cut before it was applied, is
applied from the log at their next message, and they are not asked again."""

from __future__ import annotations

import io
import subprocess
from pathlib import Path
from typing import Any

import pytest
from awareness import test_conflict_ask as ask

from iaso.api import open_core
from iaso.awareness import answer
from iaso.hosts.claude_code import prompt

pytestmark = pytest.mark.sr("SR-259")

raised = ask.raised
PICK = "feat-x's version"


def _type(root: Path, hook_input: Any) -> str:
    """The owner types their next message."""
    out = io.StringIO()
    payload = hook_input("UserPromptSubmit", session_id="s1", prompt="carry on please")
    assert prompt.main(stdin=io.StringIO(payload), stdout=out, root=root) == 0
    return out.getvalue()


def _approvals(root: Path) -> list[Any]:
    return [e for e in open_core(root).events() if e.kind == "approval"
            and e.payload.get("by") == "owner-answer"]


@pytest.mark.parametrize("cut_at", [
    "iaso.awareness.answer.apply_asked",    # logged, nothing applied
    "iaso.approvals.approval_items",        # the decision rewritten, not approved
    "iaso.awareness.answer.answer_line",    # approved, the question not marked answered
])
def test_a_pick_cut_before_it_was_applied_is_finished_from_the_log(
        raised: tuple[Path, Path, Any], hook_input: Any,
        monkeypatch: pytest.MonkeyPatch, cut_at: str) -> None:
    _other, mine, dec = raised
    [q] = ask._asked(mine)["questions"]

    def cut(*args: object, **kwargs: object) -> None:
        raise subprocess.TimeoutExpired("git", 1)

    with monkeypatch.context() as patched:
        patched.setattr(cut_at, cut)
        ask._owner_picks(mine, q, PICK)
    assert ask._state(mine, dec.id) != (PICK, "confirmed") or cut_at.endswith("answer_line")

    said = _type(mine, hook_input)

    assert ask._state(mine, dec.id) == (PICK, "confirmed")
    assert "your answer is recorded" in said and len(_approvals(mine)) == 1
    _type(mine, hook_input)
    assert len(_approvals(mine)) == 1           # once, however often the owner writes


def test_an_agent_asking_again_is_told_the_owner_already_answered(
        raised: tuple[Path, Path, Any], hook_input: Any,
        monkeypatch: pytest.MonkeyPatch) -> None:
    """The four picks lost before this fix carry no note: asking again finds them in the log."""
    _other, mine, dec = raised
    [q] = ask._asked(mine)["questions"]
    with monkeypatch.context() as patched:
        patched.setattr(answer, "apply_asked", lambda *a, **k: [])
        patched.setattr(answer, "mark_picked", lambda *a, **k: None)
        ask._owner_picks(mine, q, PICK)
    _type(mine, hook_input)
    assert ask._state(mine, dec.id)[1] != "confirmed"

    code, out, err = ask._run(mine, "conflict", "ask", "SR-005")
    assert code != 0 and "already answered" in out + err and q["question"] not in out

    _type(mine, hook_input)
    assert ask._state(mine, dec.id) == (PICK, "confirmed")


def test_the_log_is_not_read_when_no_pick_waits(
        raised: tuple[Path, Path, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.hosts.claude_code.question_answer import _pending_files

    _other, mine, _dec = raised
    ask._asked(mine)
    core = open_core(mine)
    filed = _pending_files(core, "s1", answer.ASKED_FILE)
    monkeypatch.setattr(core, "events_of", lambda kinds: pytest.fail("the log was read"))
    assert filed and answer.apply_logged(core, filed) == []


def test_a_reply_that_picks_no_version_applies_nothing(
        raised: tuple[Path, Path, Any], hook_input: Any,
        monkeypatch: pytest.MonkeyPatch) -> None:
    _other, mine, dec = raised
    [q] = ask._asked(mine)["questions"]
    ask._owner_picks(mine, q, "let me think about it")
    said = _type(mine, hook_input)
    assert ask._state(mine, dec.id)[1] != "confirmed" and "nothing was recorded" not in said
