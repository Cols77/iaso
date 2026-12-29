"""An answer the owner gives while a program runs is seen by it at its next look: what a core
keeps of the log is dropped as soon as any checkout's log gets a new entry."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import git

from iaso.api import open_core


@pytest.mark.parametrize("where", ["this checkout", "another checkout"])
def test_an_answer_given_meanwhile_is_seen_at_the_next_look(
        repo: Path, tmp_path: Path, where: str) -> None:
    other = tmp_path / "other"
    git(repo, "worktree", "add", "-q", "-b", "other", str(other))
    running = open_core(repo)
    running.status()
    for n in range(3):
        assert len(running.events_of(("question-answer",))) == n
        open_core(repo if where == "this checkout" else other).log_append(
            "events", "question-answer", {"session": "s", "question": f"q{n}?", "answer": "yes"})
    assert len(running.events_of(("question-answer",))) == 3
    assert len([e for e in running.events() if e.kind == "question-answer"]) == 3
