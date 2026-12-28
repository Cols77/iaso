"""An idea's links, and the trail from what was built back to it (SR-651)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from conftest import git

from iaso import debug, ideas
from iaso.api import open_core
from iaso.capture.capture import capture
from iaso.contracts import Target
from iaso.explain import record_chain
from iaso.understand import cmd_intent
from understand.ideas_help import run
from understand.test_read_job import log_prompt, record_text

pytestmark = pytest.mark.sr("SR-651")

TEXT = "colour the totals"


@pytest.fixture
def project(repo: Path, write_record) -> Path:
    write_record(repo, record_text(1))
    write_record(repo, record_text(2))
    (repo / "calc.py").write_text("x = 1\n", "utf-8")
    ideas.add(repo, TEXT, why="hard to read", loop="INT-900")
    return repo


def marks(repo: Path) -> str:
    rows = ideas.load(repo)
    assert rows[0]["state"] == "open"                      # never closed for that alone
    return "; ".join(ideas.recheck(repo, rows).get("I-1", []))


def test_651_ex1_a_replaced_requirement_marks_the_idea_naming_both(project, capsys) -> None:
    assert run(project, "link", "I-1", "SR-001") == 0
    assert marks(project) == ""
    open_core(project).add_link("SR-002", "supersedes", Target(record="SR-001"))
    assert "SR-001" in marks(project) and "SR-002" in marks(project)
    capsys.readouterr()
    run(project)
    assert "recheck" in capsys.readouterr().out


def test_651_a_reworded_requirement_marks_the_idea(project) -> None:
    run(project, "link", "I-1", "SR-001")
    file = project / ".iaso/requirements/SR-001.md"
    file.write_text(file.read_text("utf-8").replace("title: ", "title: Now ", 1), "utf-8")
    assert "SR-001" in marks(project)
    run(project, "link", "I-1", "SR-001")                  # looked at again: linked as it is now
    assert marks(project) == "" and len(ideas.load(project)[0]["links"]) == 1


def test_651_ex2_a_changed_file_marks_the_idea_naming_it(project) -> None:
    run(project, "link", "I-1", "calc.py")
    assert marks(project) == ""
    (project / "calc.py").write_text("x = 2\n", "utf-8")
    assert "calc.py" in marks(project)
    (project / "calc.py").unlink()
    assert "calc.py" in marks(project)


def test_651_a_work_copy_compares_with_main(project) -> None:
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "records")
    copy = project.parent / "copy"
    git(project, "worktree", "add", "-q", "-b", "work", str(copy))
    run(copy, "link", "I-1", "calc.py")
    (copy / "calc.py").write_text("x = 3\n", "utf-8")       # only this branch changed it
    assert ideas.recheck(copy, ideas.load(copy)) == {}
    # a file only the branch has is linked, and compared once main has it
    (copy / "new.py").write_text("y = 1\n", "utf-8")
    assert run(copy, "link", "I-1", "new.py") == 0
    assert ideas.recheck(copy, ideas.load(copy)) == {}
    (project / "new.py").write_text("y = 2\n", "utf-8")
    assert "new.py" in marks(project)


def as_loop(repo: Path, by: str = "agent") -> str:
    """The loop started on the idea, with its intent and one requirement recorded."""
    digest = log_prompt(open_core(repo), "/iaso idea " + TEXT)
    path = cmd_intent.open_loop(repo, "s1", digest)
    cmd_intent.save(path, {**json.loads(path.read_text("utf-8")), "idea": {
        "id": "I-1", "text": TEXT, "by": by, "why": "hard to read", "from": "INT-900"}})
    got = capture(open_core(repo), {
        "intent": {"quote": TEXT, "readback": "Colour the totals."},
        "requirements": [{"title": "Totals are coloured", "examples": [
            {"given": "a total", "when": "it is shown", "then": "it is red"}]}]},
        prompt_digest=digest)
    return next(i for i in got.written if i.startswith("SR-"))


def why(repo: Path, record: str) -> str:
    core = open_core(repo)
    return "\n".join(record_chain(core, record, core.status([record])))


def test_651_ex3_why_shows_the_idea_its_writer_reason_and_loop(project) -> None:
    said = why(project, as_loop(project))
    for part in (TEXT, "an agent", "hard to read", "INT-900"):
        assert part in said
    [idea] = ideas.load(project)
    assert idea["started"]["intent"].startswith("INT-")


def test_651_ex4_a_clone_with_no_ledger_still_shows_the_idea(project) -> None:
    record = as_loop(project)
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "the intent")
    clone = project.parent / "clone"
    git(project, "clone", "-q", str(project), str(clone))
    assert not ideas.path(clone).exists()
    said = why(clone, record)
    assert "an agent" in said and "hard to read" in said
    intent = next(i for i in open_core(clone).index() if i.startswith("INT-"))
    assert TEXT in why(clone, intent) and "hard to read" in why(clone, intent)


def test_651_ex5_an_idea_never_started_is_nowhere_in_history(project) -> None:
    run(project, "link", "I-1", "SR-001")
    capture(open_core(project), {"intent": {"quote": "q", "readback": "r"},
                                 "later": [{"idea": "paint the header", "why": "w"}]})
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "everything")
    for text in (TEXT, "paint the header"):
        found = subprocess.run(["git", "grep", "-c", text, "HEAD"], cwd=project,
                               capture_output=True, text=True)
        assert found.stdout == ""


def test_651_ex6_an_idea_with_no_link_is_never_marked(project) -> None:
    (project / "calc.py").write_text("x = 9\n", "utf-8")
    open_core(project).add_link("SR-002", "supersedes", Target(record="SR-001"))
    assert marks(project) == ""


def test_651_ex7_a_fixed_fault_marks_the_idea_and_leaves_it_open(project) -> None:
    fault = debug.open_case(project, id="f-1", kind="hook-error", target="stop", detail="slow")
    (project / ".iaso/known-issues.json").write_text(json.dumps({"issues": [
        {"id": "KI-1", "symptom": "slow", "state": "open"}]}), "utf-8")
    assert run(project, "link", "I-1", str(fault)) == 0
    assert run(project, "link", "I-1", "KI-1") == 0
    assert marks(project) == ""
    row = next(r for r in debug.all_cases(project) if r["id"] == fault)
    debug._write_case(project, {**row, "state": "resolved"})
    assert str(fault) in marks(project) and "KI-1" not in marks(project)
    (project / ".iaso/known-issues.json").write_text(json.dumps({"issues": [
        {"id": "KI-1", "symptom": "slow", "state": "fixed", "fixed": "2026-12-01"}]}), "utf-8")
    assert "KI-1" in marks(project)


@pytest.mark.parametrize("now, done", [
    ({}, False), ({"waiting": "a usage limit"}, False),
    ({"state": "resolved", "branch": "debug/f-1"}, False),       # a fix that is only ready
    ({"state": "resolved", "landed": "abc"}, False),             # in main, not tried again
    ({"state": "resolved", "landed": "abc", "proven": "def"}, True)])
def test_651_a_linked_fault_reads_fixed_only_at_its_true_end(project, now, done) -> None:
    fault = debug.open_case(project, id="f-1", kind="hook-error", target="stop", detail="slow")
    assert run(project, "link", "I-1", str(fault)) == 0
    assert ideas.load(project)[0]["links"][0]["was"] == "open"
    [row] = debug.all_cases(project)
    debug._write_case(project, {**row, **now})
    assert (str(fault) in marks(project)) is done


def test_651_a_link_to_nothing_is_refused_and_a_wrong_one_can_go(project, capsys) -> None:
    assert run(project, "link", "I-1", "no/such/file") != 0
    assert "no/such/file" in capsys.readouterr().err
    run(project, "link", "I-1", "calc.py")
    assert run(project, "link", "I-1", "calc.py", "--remove") == 0
    assert ideas.load(project)[0]["links"] == []
