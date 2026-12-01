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


def _said(root: Path, hook_input, question: str, options: list, answer: str) -> str:
    payload = hook_input("PostToolUse", tool_name="AskUserQuestion",
                         tool_input={"questions": [{"question": question, "options": options}]},
                         tool_response={"answers": {question: answer}})
    out = io.StringIO()
    assert question_answer.main(stdin=io.StringIO(payload), stdout=out, root=root) == 0
    return out.getvalue()


def test_an_unapplied_answer_says_so(held, hook_input) -> None:
    root, _, asked = held
    said = _said(root, hook_input, "IC-001: which holds?",
                 asked["questions"][0]["options"], "Both")
    assert "your answer on IC-001 was not applied" in said


def test_a_leftover_pending_entry_applies_nothing(held, hook_input) -> None:
    """The conflict's question changed since that entry was filed (a proposal was added)."""
    root, feat, asked = held
    core = open_core(feat)
    conflicts.propose(core, "IC-001",
                      dict.fromkeys(conflicts.find(core, "IC-001").fields, "x"),
                      take="combined", why="both hold")
    _said(root, hook_input, "IC-001: which holds?", asked["questions"][0]["options"], "Both")
    assert len(open_conflicts(open_core(feat))) == 1


def test_a_title_alone_names_no_other_checkouts_conflict(held, hook_input) -> None:
    root, feat, asked = held
    title = conflicts.find(open_core(feat), "IC-001").title
    _said(root, hook_input, f"{title}: which holds?", asked["questions"][0]["options"],
          "Keep main's version")
    assert len(open_conflicts(open_core(feat))) == 1


def test_an_error_in_the_other_checkout_loses_no_answer(
        held, hook_input, monkeypatch: pytest.MonkeyPatch) -> None:
    root, _, asked = held

    def broken(*args, **kw):
        raise OSError("disk gone")

    monkeypatch.setattr(conflicts, "apply_choice", broken)
    said = _said(root, hook_input, "IC-001: which holds?", asked["questions"][0]["options"],
                 "Keep main's version")
    assert "disk gone" in said
    assert events(root, "question-answer")


def _combined(feat: Path, text: str) -> None:
    core = open_core(feat)
    conflicts.propose(core, "IC-001",
                      dict.fromkeys(conflicts.find(core, "IC-001").fields, text),
                      take="combined", why="both hold")


def test_a_replaced_proposal_is_never_applied_from_the_old_question(held, hook_input) -> None:
    root, feat, _ = held
    _combined(feat, "first wording")
    asked = conflicts.ask(open_core(feat), "IC-001", "worktree-session")
    _combined(feat, "second wording the owner never saw")
    _answer(root, hook_input, asked, "Both (Recommended)")
    assert len(open_conflicts(open_core(feat))) == 1
    assert conflicts.pending(feat, "worktree-session") == []


def test_an_out_of_date_question_on_file_is_said_and_closed(held, hook_input) -> None:
    root, feat, asked = held
    _combined(feat, "a wording")
    said = _said(root, hook_input, "IC-001: which holds?", asked["questions"][0]["options"],
                 "Both")
    assert "your answer on IC-001 was not applied" in said
    assert conflicts.pending(feat, "worktree-session") == []


def test_an_answer_the_pending_question_refused_is_not_applied_by_name(
        held, hook_input) -> None:
    root, feat, _ = held
    core = open_core(feat)
    asked = conflicts.ask(core, "IC-001", "worktree-session")
    _combined(feat, "a wording")     # the filed question is out of date, its text the same
    _answer(feat, hook_input, asked, "Keep main's version")
    assert len(open_conflicts(open_core(feat))) == 1
