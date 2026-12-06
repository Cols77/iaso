"""report-994b4d2d: status and review read git and the answer log, so finished work is not
shown as pending: a merged branch is not in flight, a landing is under way only until its
merge is committed, and an answered question is not "assumed"."""

from __future__ import annotations

import json
from pathlib import Path

from awareness.gitrepo import add_worktree, commit_all, make_repo, requirement, run_git
from iaso import cli, landing
from iaso.api import open_core
from iaso.awareness import lines, scan
from iaso.awareness import publish as pub
from iaso.present import owner_text


def _repo(tmp_path: Path) -> Path:
    main = make_repo(tmp_path / "main")
    for n in range(1, 10):
        requirement(main, f"SR-00{n}", f"thing {n}")
    commit_all(main, "records")
    return main


def _branch(main: Path, name: str, record: str) -> None:
    run_git(main, "checkout", "-q", "-b", name)
    requirement(main, record, f"thing {record[-1]}", f"{name}'s version")
    commit_all(main, f"{name} edits {record}")
    run_git(main, "checkout", "-q", "main")


def test_branch_merged_by_hand_is_not_in_flight(tmp_path: Path) -> None:
    main = _repo(tmp_path)
    _branch(main, "feat-y", "SR-007")
    scan.refresh_branches(open_core(main))          # the session start scans the branch
    assert any("feat-y" in line for line in lines.status_section(open_core(main)))
    run_git(main, "merge", "-q", "--no-ff", "--no-verify","-m", "merge feat-y by hand", "feat-y")
    assert lines.status_section(open_core(main)) == [owner_text.STATUS_NO_OVERLAPS]
    assert lines.status_data(open_core(main)) == {"overlaps": [], "unlinked": [], "unread": []}


def test_worktree_branch_merged_by_hand_is_not_in_flight(tmp_path: Path) -> None:
    main = _repo(tmp_path)
    other = add_worktree(main, tmp_path / "other", "feat-x")
    requirement(other, "SR-003", "thing 3", "feat-x's version")
    commit_all(other, "feat-x edits SR-003")
    pub.publish(open_core(other), [])
    assert any("feat-x" in line for line in lines.status_section(open_core(main)))
    run_git(main, "merge", "-q", "--no-ff", "--no-verify","-m", "merge feat-x by hand", "feat-x")
    # no session start in between: status asks git itself
    assert lines.status_section(open_core(main)) == [owner_text.STATUS_NO_OVERLAPS]
    assert lines.status_data(open_core(main)) == {"overlaps": [], "unlinked": [], "unread": []}


def test_landing_ends_with_the_merge_commit(tmp_path: Path, monkeypatch, capsys) -> None:
    main = _repo(tmp_path)
    _branch(main, "feat-y", "SR-007")
    _branch(main, "feat-z", "SR-008")
    monkeypatch.chdir(main)
    assert landing.run("landing", ["add", "feat-y"]) == 0
    assert landing.run("landing", ["add", "feat-z"]) == 0
    assert landing.run("landing", ["next"]) == 0
    run_git(main, "merge", "-q", "--no-ff", "--no-verify","--no-commit", "feat-y")
    assert "  feat-y: landing, session -" in landing.board_lines(main)   # MERGE_HEAD exists
    run_git(main, "commit", "-q", "--no-verify", "-m", "merge feat-y by hand")
    board = landing.board_lines(main)
    assert not any("feat-y" in line for line in board)
    assert "  feat-z: waiting, session -" in board
    capsys.readouterr()
    assert landing.run("landing", ["next"]) == 0     # the finished landing holds no one
    assert capsys.readouterr().out.strip() == "feat-z"
    queue = json.loads((main / ".git" / "iaso-landing.json").read_text(encoding="utf-8"))
    assert [(q["branch"], q["state"]) for q in queue] == [("feat-z", "landing")]


DEC = """---
id: DEC-001
title: Rounding mode
question: Which rounding mode?
chosen: half-up
alternatives: [banker's rounding]
matters: true
---
"""


def test_answered_question_is_not_assumed(repo: Path, write_record, capsys) -> None:
    write_record(repo, DEC)
    assert cli.main(["review", "--root", str(repo)]) == 0
    assert 'question "Rounding mode": assumed half-up' in capsys.readouterr().out
    core = open_core(repo)
    core.log_append_many("events", [("question-answer", {
        "session": "s1", "question": "Which rounding mode?", "via": "question-tool",
        "options": [{"label": "half-up", "description": ""},
                    {"label": "banker's rounding", "description": ""}],
        "answer": "half-up"})])
    assert cli.main(["review", "--root", str(repo)]) == 0
    out = capsys.readouterr().out
    assert "assumed half-up" not in out
    assert 'question "Rounding mode": you answered half-up' in out


def _decision(n: int, title: str, question: str, chosen: str) -> str:
    return (f"---\nid: DEC-00{n}\ntitle: {title}\nquestion: {question}\nchosen: {chosen}\n"
            "alternatives: [other]\nmatters: true\n---\n")


def test_each_decision_shows_its_own_answer_and_unanswered_stays_assumed(
        repo: Path, write_record, capsys) -> None:
    """Two answered questions in one session and one never answered: each answered decision
    shows its own answer, the unanswered one is still the agent's assumption."""
    write_record(repo, _decision(1, "Rounding mode", "Which rounding mode?", "half-up"))
    write_record(repo, _decision(2, "Currency", "Which currency?", "EUR"))
    write_record(repo, _decision(3, "Locale", "Which locale?", "fr-FR"))
    core = open_core(repo)
    core.log_append_many("events", [("question-answer", {
        "session": "s1", "question": q, "via": "question-tool",
        "options": [{"label": a, "description": ""}, {"label": "other", "description": ""}],
        "answer": a}) for q, a in (("Which rounding mode?", "half-up"),
                                   ("Which currency?", "EUR"))])
    assert cli.main(["review", "--root", str(repo)]) == 0
    out = capsys.readouterr().out
    assert 'question "Rounding mode": you answered half-up' in out
    assert 'question "Currency": you answered EUR' in out
    assert 'question "Locale": assumed fr-FR' in out
