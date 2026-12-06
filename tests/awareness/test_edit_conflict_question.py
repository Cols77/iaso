"""SR-259 EX-1 (report-0c236ba6): a record another branch holds at another version is not
written, by a direct edit, a shell write or ``iaso capture``, until the owner has picked in a
question-tool question showing both versions by branch. The reported route: feat-x committed
its edit and ran its hooks with no live turn, so main saw no claim, only the awareness line
"also being changed on branch feat-x", and the edit went ahead."""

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
from iaso.awareness import edit_conflict
from iaso.hosts.claude_code import pretool, question_answer, session_start, stop

pytestmark = pytest.mark.sr("SR-259")
THEIRS = "A relay pins seven records."
OURS = "A relay pins five records."


def _decisions(root: Path) -> list[Any]:
    return [r for r in open_core(root).index().values() if r.kind == "decision"]


def _feat_x_committed(tmp_path: Path, hook_input: Any, statement: str = THEIRS) -> Path:
    """feat-x commits its SR-005 and runs its session start and stop hooks (no live turn,
    so no claim is written: main only sees feat-x's worktree changing SR-005)."""
    main, other = setup(tmp_path)
    requirement(other, "SR-005", "relay checks", statement, feature="FEAT-002")
    commit_all(other, "feat-x's relay")
    for event, hook in (("SessionStart", session_start), ("Stop", stop)):
        kw = {"verify": None} if hook is session_start else {"verify": None, "unjudged": None}
        hook.main(stdin=io.StringIO(hook_input(event, session_id="x1")), stdout=io.StringIO(),
                  root=other, **kw)
    return main


def _edit(main: Path) -> dict[str, str]:
    path = main / open_core(main).index()["SR-005"].path
    return {"file_path": str(path), "old_string": "A relay pins every stated record.",
            "new_string": OURS}


def _answer(main: Path, session: str, pick: int) -> None:
    (question,) = edit_conflict.questions(main, session)
    payload = {"session_id": session, "tool_name": "AskUserQuestion",
               "tool_input": {"questions": [question]},
               "tool_response": {"answers": {question["question"]:
                                             question["options"][pick]["label"]}}}
    question_answer.main(root=main, stdin=io.StringIO(json.dumps(payload)),
                         stdout=io.StringIO())


@pytest.mark.parametrize("pick, permitted", [(0, True), (1, False)])
def test_unclaimed_other_version_holds_the_edit_until_the_owner_picks(
        tmp_path: Path, hook_input: Any, monkeypatch: Any, pick: int, permitted: bool) -> None:
    main = _feat_x_committed(tmp_path, hook_input)
    monkeypatch.setattr(main_guard, "refusal", lambda *_args: "")
    edit = _edit(main)
    denied = pretool.decide(main, "m1", "Edit", edit)["hookSpecificOutput"]
    assert denied["permissionDecision"] == "deny"
    reason = denied["permissionDecisionReason"]
    assert "question tool" in reason and "clarify" not in reason
    assert f'main proposes "{OURS}"' in reason and f'feat-x proposes "{THEIRS}"' in reason
    _answer(main, "m1", pick)
    assert len(_decisions(main)) == 1
    assert (pretool.decide(main, "m1", "Edit", edit) == {}) is permitted


def test_the_same_version_on_both_branches_is_no_clash(tmp_path: Path, hook_input: Any,
                                                        monkeypatch: Any) -> None:
    main = _feat_x_committed(tmp_path, hook_input, statement=OURS)
    monkeypatch.setattr(main_guard, "refusal", lambda *_args: "")
    assert pretool.decide(main, "m1", "Edit", _edit(main)) == {}


def test_a_shell_write_to_the_record_is_refused(tmp_path: Path, hook_input: Any,
                                                monkeypatch: Any) -> None:
    main = _feat_x_committed(tmp_path, hook_input)
    monkeypatch.setattr(main_guard, "refusal", lambda *_args: "")
    command = "sed -i 's/every stated record/five records/' .iaso/requirements/SR-005.md"
    denied = pretool.decide(main, "m1", "Bash", {"command": command}, {"cwd": str(main)})
    assert denied["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "Edit tool" in denied["hookSpecificOutput"]["permissionDecisionReason"]
    assert pretool.decide(main, "m1", "Bash", {"command": "ls .iaso"}, {"cwd": str(main)}) == {}


def test_capture_waits_for_the_owner_before_writing(tmp_path: Path, monkeypatch: Any,
                                                    capsys: Any) -> None:
    main, other = setup(tmp_path)
    change(other, THEIRS)                                   # feat-x's claim
    monkeypatch.setenv("IASO_SESSION_ID", "m1")
    doc = tmp_path / "doc.json"
    doc.write_text(json.dumps({"intent": "INT-001",
                               "updates": [{"id": "SR-005", "statement": OURS}]}))
    record = main / open_core(main).index()["SR-005"].path
    before = record.read_text(encoding="utf-8")
    argv = ["capture", "--file", str(doc), "--root", str(main)]
    assert cli.main(argv) == 2
    said = capsys.readouterr().err
    assert "question tool" in said and f'feat-x proposes "{THEIRS}"' in said
    assert record.read_text(encoding="utf-8") == before and not _decisions(main)
    _answer(main, "m1", 0)
    assert cli.main(argv) == 0
    assert OURS in record.read_text(encoding="utf-8")
    assert len(_decisions(main)) == 1                       # raised once, by the answer
