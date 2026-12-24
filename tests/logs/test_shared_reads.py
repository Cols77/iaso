"""Case hook-question-answer-e98405d1: a hook reads the other checkouts' words once, however
many of its steps ask for them."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from conftest import git

from iaso import log
from iaso.api import open_core
from iaso.hosts.claude_code.hookio import run_hook
from iaso.paths import state_dir


@pytest.fixture
def words(repo: Path, tmp_path: Path) -> Path:
    """The file of the one answer logged in another checkout."""
    other = tmp_path / "other"
    git(repo, "worktree", "add", "-q", "-b", "other", str(other))
    open_core(other).log_append("events", "question-answer", {
        "session": "s2", "question": "Now or later?", "answer": "later"})
    (entry,) = (state_dir(other) / "log" / "question-answer").glob("*.json")
    return entry


def _said(repo: Path) -> list[str]:
    return [e.payload["answer"] for e in log.other_checkouts(
        open_core(repo).paths, ("question-answer",))]


def _hook(repo: Path, handler) -> None:
    run_hook("stop", handler, root=repo, stdout=io.StringIO(),
             stdin=io.StringIO(json.dumps({"session_id": "s1", "cwd": str(repo)})))


def test_a_hook_reads_another_checkouts_entry_once(
        repo: Path, words: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reads: list[str] = []
    real = log._read_file
    monkeypatch.setattr(log, "_read_file", lambda p: reads.append(Path(p).name) or real(p))
    said: list[list[str]] = []

    def handler(ctx) -> None:
        said.append(_said(repo))
        with log.shared_reads():        # a step's own block shares the hook's reads
            said.append(_said(repo))
        said.append(_said(repo))

    _hook(repo, handler)
    assert said == [["later"]] * 3
    assert reads.count(words.name) == 1
    _said(repo)
    assert reads.count(words.name) == 2, "nothing is kept once the hook ended"


def test_an_entry_caught_half_written_is_read_again_in_the_same_hook(
        repo: Path, words: Path) -> None:
    whole = words.read_text(encoding="utf-8")
    changed = json.loads(whole)
    changed["payload"]["answer"] = "now"        # no longer matches its digest
    said: list[list[str]] = []

    def handler(ctx) -> None:
        for text in (whole[:len(whole) // 2], json.dumps(changed), whole):
            words.write_text(text, encoding="utf-8")
            said.append(_said(repo))

    _hook(repo, handler)
    assert said == [[], [], ["later"]]
