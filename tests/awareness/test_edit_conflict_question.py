"""SR-259 (owner 2026-12-07, report-0c236ba6): a record another branch changed differently is
never held. A direct edit, a shell write and ``iaso capture`` go ahead, and at the end of that
turn the agent is handed a question-tool question showing both versions by branch, raised once
as a decision that holds the merge until the owner answers. The reported route: feat-x
committed its edit and ran its hooks with no live turn, so main saw no claim, only the
awareness line "also being changed on branch feat-x"."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

from awareness.gitrepo import commit_all, requirement
from awareness.scenario import change, setup
from iaso import cli, main_guard
from iaso.api import open_core
from iaso.awareness import early
from iaso.awareness.turn import at_stop
from iaso.hosts.claude_code import pretool, session_start, stop

pytestmark = pytest.mark.sr("SR-259")
THEIRS = "A relay pins seven records."
OURS = "A relay pins five records."
BEFORE = "A relay pins every stated record."


def _decisions(root: Path) -> list[Any]:
    return [r for r in open_core(root).index().values() if r.kind == "decision"]


def _hooks(root: Path, session: str, hook_input: Any, events: tuple[str, ...]) -> None:
    for event in events:
        hook = session_start if event == "SessionStart" else stop
        kw = {"verify": None} if hook is session_start else {"verify": None, "unjudged": None}
        hook.main(stdin=io.StringIO(hook_input(event, session_id=session)),
                  stdout=io.StringIO(), root=root, **kw)


def _feat_x_committed(tmp_path: Path, hook_input: Any, statement: str = THEIRS) -> Path:
    """feat-x commits its SR-005 and runs its hooks with no live turn (no claim written)."""
    main, other = setup(tmp_path)
    requirement(other, "SR-005", "relay checks", statement, feature="FEAT-002")
    commit_all(other, "feat-x's relay")
    _hooks(other, "x1", hook_input, ("SessionStart", "Stop"))
    return main


def _record(main: Path) -> Path:
    return main / open_core(main).index()["SR-005"].path


def _turn_ends(main: Path) -> None:
    """The stop hook's claim step over the turn's changed record."""
    at_stop(open_core(main), [".iaso/requirements/SR-005.md"], ["SR-005"])


def _asked(main: Path) -> list[Any]:
    return [c for c in early.requested(open_core(main).paths.session)
            if c["record"] == "SR-005"]


def test_an_edit_goes_ahead_and_is_asked_at_the_end_of_the_turn(
        tmp_path: Path, hook_input: Any, monkeypatch: Any) -> None:
    main = _feat_x_committed(tmp_path, hook_input)
    monkeypatch.setattr(main_guard, "refusal", lambda *_args: "")
    _hooks(main, "m1", hook_input, ("SessionStart",))
    edit = {"file_path": str(_record(main)), "old_string": BEFORE, "new_string": OURS}
    assert pretool.decide(main, "m1", "Edit", edit) == {}          # never held
    command = "sed -i 's/every stated record/five records/' .iaso/requirements/SR-005.md"
    assert pretool.decide(main, "m1", "Bash", {"command": command}, {"cwd": str(main)}) == {}
    path = _record(main)
    path.write_text(path.read_text(encoding="utf-8").replace(BEFORE, OURS), encoding="utf-8")
    _turn_ends(main)
    (card,) = _asked(main)
    assert card["branch"] == "feat-x" and THEIRS in card["theirs"] and OURS in card["ours"]
    assert len(_decisions(main)) == 1                    # raised once; it holds the merge


def test_the_same_version_on_both_branches_is_not_asked(tmp_path: Path, hook_input: Any) -> None:
    main = _feat_x_committed(tmp_path, hook_input, statement=OURS)
    _hooks(main, "m1", hook_input, ("SessionStart",))
    path = _record(main)
    path.write_text(path.read_text(encoding="utf-8").replace(BEFORE, OURS), encoding="utf-8")
    _turn_ends(main)
    assert _asked(main) == [] and _decisions(main) == []


def test_capture_writes_and_raises_the_question_once(tmp_path: Path, monkeypatch: Any) -> None:
    main, other = setup(tmp_path)
    change(other, THEIRS)                                   # feat-x's claim
    monkeypatch.setenv("IASO_SESSION_ID", "m1")
    doc = tmp_path / "doc.json"
    doc.write_text(json.dumps({"intent": "INT-001",
                               "updates": [{"id": "SR-005", "statement": OURS}]}))
    assert cli.main(["capture", "--file", str(doc), "--root", str(main)]) == 0
    assert OURS in _record(main).read_text(encoding="utf-8")
    assert [c["branch"] for c in _asked(main)] == ["feat-x"]
    assert len(_decisions(main)) == 1
