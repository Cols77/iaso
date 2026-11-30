"""Case report-cee7804c: a conflict a merge left in a worktree is settled by the owner's
question-tool answer, applied in that worktree even when the session's hook runs in main."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from iaso.api import open_core
from iaso.hosts.claude_code import question_answer
from iaso.mergedriver import conflicts, open_conflicts
from mergedriver.mdhelpers import (
    THEIRS_STATEMENT,
    conflicted,
    events,
    make_repo,
    parse,
    run_git,
)

pytestmark = pytest.mark.sr("SR-211")
SR = ".iaso/requirements/SR-005.md"


@pytest.fixture
def held(tmp_path: Path) -> tuple[Path, Path, dict]:
    """main, and a worktree whose SR-005 holds a conflict; the question asked there."""
    root = make_repo(tmp_path / "main")
    feat = tmp_path / "feat"
    run_git(root, "worktree", "add", "-q", "-b", "feat-x", str(feat))
    conflicted(feat)
    return root, feat, conflicts.ask(open_core(feat), "IC-001", "worktree-session")


def _answer(root: Path, hook_input, asked: dict, answer: str) -> None:
    question = asked["questions"][0]["question"]
    payload = hook_input("PostToolUse", tool_name="AskUserQuestion", tool_input=asked,
                         tool_response={"answers": {question: answer}})
    assert question_answer.main(stdin=io.StringIO(payload), stdout=io.StringIO(),
                                root=root) == 0


def test_the_answer_heard_in_main_settles_the_worktrees_conflict(held, hook_input) -> None:
    root, feat, asked = held
    assert [o["label"] for o in asked["questions"][0]["options"]] == [
        "Keep main's version", "Keep feat-x's version", "Both"]
    assert "SR-005" not in asked["questions"][0]["question"]
    _answer(root, hook_input, asked, "Keep feat-x's version")
    data = parse((feat / SR).read_text(encoding="utf-8"))[0]
    assert data["statement"] == THEIRS_STATEMENT and "conflict" not in data
    (entry,) = events(feat, "conflict-resolution")
    assert (entry["ic"], entry["take"], entry["by"]) == ("IC-001", "theirs", "owner")
    assert conflicts.pending(feat, "worktree-session") == []
    assert events(root, "conflict-resolution") == []


def test_the_owners_own_words_choose_nothing(held, hook_input) -> None:
    root, feat, asked = held
    _answer(root, hook_input, asked, "Both")      # no combined version is proposed
    assert len(open_conflicts(open_core(feat))) == 1
    asked = conflicts.ask(open_core(feat), "IC-001", "worktree-session")
    _answer(root, hook_input, asked, "let me think about it")
    assert len(open_conflicts(open_core(feat))) == 1
    assert events(feat, "conflict-resolution") == []


def test_a_pending_entry_cannot_point_another_question_at_the_conflict(held, hook_input) -> None:
    root, feat, asked = held
    other = {"questions": [{**asked["questions"][0], "question": "Which colour?"}]}
    from iaso.understand import files
    from iaso.understand.judge import question_key

    files.write_json_atomic(
        files.session_dir(feat, "worktree-session") / conflicts.QUESTIONS_FILE,
        [{"key": question_key("Which colour?"), "ic": "IC-001"}])
    _answer(root, hook_input, other, "Keep feat-x's version")
    assert len(open_conflicts(open_core(feat))) == 1


def _proposed(feat: Path) -> dict:
    """The agent proposed a combined version and recommends it; the question asked again."""
    core = open_core(feat)
    fields = dict.fromkeys(conflicts.find(core, "IC-001").fields,
                           "the relay keeps both wordings")
    conflicts.propose(core, "IC-001", fields, take="combined", why="both hold")
    return conflicts.ask(open_core(feat), "IC-001", "worktree-session")


def test_a_shortened_question_heard_in_main_settles_the_worktrees_conflict(
        held, hook_input) -> None:
    """Case report-d719918c: the landing session shows the conflict in its own words (the
    generated question carries both whole versions), naming it; the owner's pick of the
    recommended combined version is applied in the worktree that filed the question."""
    root, feat, _ = held
    asked = _proposed(feat)
    assert "Both (Recommended)" in [o["label"] for o in asked["questions"][0]["options"]]
    shown = {"questions": [{**asked["questions"][0],
                            "question": "IC-001: main and feat-x disagree. Which holds?"}]}
    _answer(root, hook_input, shown, "Both (Recommended)")
    assert open_conflicts(open_core(feat)) == ()
    (entry,) = events(feat, "conflict-resolution")
    assert (entry["ic"], entry["take"], entry["by"]) == ("IC-001", "combined", "owner")
    assert conflicts.pending(feat, "worktree-session") == []
    assert events(root, "conflict-resolution") == []


def test_an_answer_that_applied_nothing_still_closes_the_question(held, hook_input) -> None:
    """SR-212: any answer closes the question; the conflict itself stays open."""
    root, feat, asked = held
    _answer(root, hook_input, asked, "Both")      # no combined version is proposed
    assert conflicts.pending(feat, "worktree-session") == []
    assert len(open_conflicts(open_core(feat))) == 1
