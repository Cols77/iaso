"""SR-567 EX-2: while the intent loop explores, two questions never share one call. Live runs
batched them although the skill says one per call, so the hook refuses it."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso.hosts.claude_code import ask_gate, pretool
from iaso.understand import cmd_intent, files, judge

pytestmark = pytest.mark.sr("SR-567")
DIGEST = "sha256:" + "a" * 64


def _ask(repo: Path, count: int, tool: str = "AskUserQuestion") -> str:
    options = [{"label": "Yes", "description": "It does."}, {"label": "No", "description": "Not."}]
    asked = {"questions": [{"question": f"Part {n}?", "options": options} for n in range(count)]}
    return str(pretool.decide(str(repo), "s1", tool, asked))


@pytest.mark.parametrize("tool", ask_gate.QUESTION_TOOLS)
def test_two_exploring_questions_never_share_a_call(repo: Path, tool: str) -> None:
    assert "one per call" not in _ask(repo, 2, tool)      # no loop: an ordinary question
    cmd_intent.open_loop(repo, "s1", DIGEST)
    assert "one per call" in _ask(repo, 2, tool)
    assert "one per call" not in _ask(repo, 1, tool)


def test_the_judges_questions_still_come_all_at_once(repo: Path) -> None:
    path = cmd_intent.open_loop(repo, "s1", DIGEST)
    files.write_json_atomic(judge.questions_path(repo, "s1"),
                            [{"question": "Which one?", "options": []}])
    assert "one per call" not in _ask(repo, 2)
    judge.questions_path(repo, "s1").unlink()
    data = files.read_json(path)
    cmd_intent.save(path, {**data, "intent": "INT-001"})   # a gate has run
    assert "one per call" not in _ask(repo, 2)
