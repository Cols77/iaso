"""One overview shows where the project stands (SR-664)."""

from __future__ import annotations

import importlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from boundary.test_landing import docs, land_branch
from conftest import git

from iaso import debug, ideas, landing, overview, questions
from iaso.boundary import landing as job
from iaso.understand import loops
from understand.ideas_help import run
from understand.test_judge_job import intent_text
from understand.test_loops import _loop, _passed

engine_standins = importlib.import_module("understand.fakes").engine_standins
pytestmark = pytest.mark.sr("SR-664")


@pytest.fixture
def busy(repo: Path, write_record, monkeypatch) -> Path:
    """An intent at its plan step, a branch waiting, a fault, a question and two ideas."""
    monkeypatch.setattr(loops, "claude_sessions", lambda: {"s1": {"status": "idle"}})
    write_record(repo, intent_text(1, "q", "Shows the cost of each loop."))
    _loop(repo, intent="INT-001", stages={**_passed("clarify"), "plan": {"state": "open"},
                                          "build": {"state": "open"}})
    git(repo, "branch", "feat-cost")
    landing._save(repo, [{"branch": "feat-cost", "session": "s", "state": "waiting",
                          "waits": "", "at": "2026-12-01"}])
    debug.open_case(repo, id="f-1", kind="hook-error", target="stop", detail="the stop hook fails")
    questions.raise_(repo, "s1", "Which colour for the totals?", [])
    ideas.add(repo, "sign the packages", why="w")
    ideas.add(repo, "colour the totals", why="w")
    run(repo, "rank", "I-2", "now", "--reason", "asked twice")
    return repo


def shown(repo: Path) -> dict[str, dict]:
    return {p["key"]: p for p in overview.read(repo)["parts"]}


def said(part: dict) -> str:
    return json.dumps(part["rows"])


def test_664_ex1_one_overview_shows_every_part_and_the_next_idea(busy, capsys) -> None:
    assert overview.run("overview", ["--root", str(busy)]) == 0
    out = capsys.readouterr().out
    for part in ("Shows the cost of each loop.", "plan", "feat-cost", "the stop hook fails",
                 "Which colour for the totals?", "sign the packages"):
        assert part in out
    [following] = shown(busy)["next"]["rows"]
    assert "colour the totals" in following["text"] and following["note"] == "asked twice"
    assert "colour the totals" not in said(shown(busy)["ideas"])


def test_664_a_work_copy_shows_the_same_as_main(busy) -> None:
    copy = busy.parent / "copy"
    git(busy, "worktree", "add", "-q", "-b", "work", str(copy))
    here, there = (overview.read(r)["parts"] for r in (busy, copy))
    assert here == there


def test_664_ex2_the_landing_session_is_given_it_after_a_landing(busy) -> None:
    sha, before = land_branch(busy, lambda root: docs(root, "docs/a.md"))
    git(busy, "commit", "--amend", "-q", "--no-verify", "-m", "Land the first batch")
    sha = git(busy, "rev-parse", "HEAD").strip()
    job.land(busy, sha, before, merged_by="s1")
    note = "\n".join(t for _, t in job.lines(busy, session="s1"))
    assert "[landed last] Land the first batch" in note and "colour the totals" in note
    assert "landed last" not in "\n".join(t for _, t in job.lines(busy, session="s2"))


def test_664_ex3_a_fixed_fault_is_gone_the_next_time(busy) -> None:
    assert "the stop hook fails" in said(shown(busy)["faults"])
    [row] = debug.all_cases(busy)
    debug._write_case(busy, {**row, "state": "resolved"})
    assert shown(busy)["faults"]["rows"] == []


def test_664_each_unfinished_fault_shows_the_state_every_other_list_shows(busy) -> None:
    [row] = debug.all_cases(busy)
    for fields, state in (({"waiting": "a usage limit"}, "waiting"),
                          ({"question": {"question": "Which?"}}, "needs the owner"),
                          ({"state": "resolved", "branch": "debug/f-1"}, "fix ready"),
                          ({"state": "resolved", "landed": "abc"}, "landed, not proven")):
        debug._write_case(busy, {**row, **fields})
        assert [r["state"] for r in shown(busy)["faults"]["rows"]] == [state]


def test_664_a_damaged_fault_file_of_a_work_copy_is_named(busy) -> None:
    copy = busy.parent / "copy"
    git(busy, "worktree", "add", "-q", "-b", "work", str(copy))
    file = debug._folder(copy) / "f-2.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("{ damaged", "utf-8")
    assert "1 fault files could not be read" in shown(busy)["faults"]["error"]


def test_664_ex4_ideas_due_for_cleaning_are_listed_with_why_and_stay_open(busy) -> None:
    (busy / "calc.py").write_text("x = 1\n", "utf-8")
    run(busy, "link", "I-2", "calc.py")
    (busy / "calc.py").write_text("x = 2\n", "utf-8")
    then = (datetime.now(UTC) - timedelta(days=61)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with ideas.change(busy) as rows:
        rows[0]["touched"] = then
    due = {r["text"].split()[0]: r["note"] for r in shown(busy)["cleaning"]["rows"]}
    assert "60 days" in due["I-1"] and "calc.py changed" in due["I-2"]
    assert [i["state"] for i in ideas.load(busy)] == ["open", "open"]


@pytest.mark.parametrize("key", ["landings", "faults", "known", "questions", "next", "intents"])
def test_664_ex5_a_list_that_cannot_be_read_is_named_and_the_rest_shown(busy, key) -> None:
    common = busy / ".git"
    state = busy / ".iaso"
    where = {"landings": common / "iaso-landing.json", "faults": state / "cache/debug/f-1.json",
             "known": state / "known-issues.json", "next": ideas.path(busy),
             "questions": next((common / "iaso-questions").glob("*.json")),
             "intents": next(state.glob("session/*/intent/*.json"))}
    where[key].write_text("{ damaged", "utf-8")
    parts = shown(busy)
    assert "could not be read" in parts[key]["error"] or "cannot be read" in parts[key]["error"]
    whole = {k for k, p in parts.items() if not p["error"]}
    assert whole == set(parts) - {key, *({"ideas", "cleaning"} if key == "next" else ())}
    assert "not read:" in overview.text(overview.read(busy))


def test_664_an_empty_project_has_nothing_in_each_part(repo) -> None:
    parts = shown(repo)
    assert all(p["rows"] == [] and p["error"] == "" for p in parts.values())
    assert overview.text(overview.read(repo)).count("nothing") == len(parts)


def test_664_a_long_list_is_cut_and_counted(repo) -> None:
    for n in range(14):
        ideas.add(repo, f"idea number {n}", why="w")
    part = shown(repo)["ideas"]
    assert (len(part["rows"]), part["more"]) == (10, 3)


def test_664_reading_it_changes_no_file(busy) -> None:
    def files() -> dict[str, int]:
        return {str(p): p.stat().st_mtime_ns for r in (busy / ".iaso", busy / ".git")
                for p in r.rglob("*") if p.is_file()
                and p.parent != busy / ".iaso" / "cache"}      # what reading the log keeps, ignored

    before = files()
    overview.read(busy)
    assert files() == before


def test_664_a_message_never_computes_it(busy, monkeypatch) -> None:
    from iaso.hosts.neutral import TurnEvent, handle_event

    monkeypatch.setattr(overview, "read", lambda *a, **k: pytest.fail("computed in the hook"))
    handle_event(TurnEvent(kind="prompt", root=busy, session_id="s1", host="claude-code",
                           text="where are we?"))


def test_664_the_proofs_still_owed_are_not_worked_out_for_it(busy, monkeypatch) -> None:
    from iaso.capture import proof

    _loop(busy, "s9", "sha256:" + "9" * 64, intent="INT-001",
          stages={**_passed("clarify", "plan"), "build": {"state": "open"}})
    monkeypatch.setattr(proof, "not_shown", lambda *a: pytest.fail("reads every log entry"))
    assert shown(busy)["intents"]["error"] == ""
    assert any(r["state"].startswith("build") for r in shown(busy)["intents"]["rows"])


def test_664_an_answered_question_no_longer_waits(busy) -> None:
    from iaso.api import open_core
    from iaso.understand.judge import question_key

    questions.raise_(busy, "s1", question_key("Which size for the totals?"), [])
    assert len(shown(busy)["questions"]["rows"]) == 2
    open_core(busy).log_append("events", "question-answer", {
        "session": "s1", "question": "Which size for the totals?", "answer": "Large",
        "via": "question-tool"})
    assert [r["text"] for r in shown(busy)["questions"]["rows"]] == ["Which colour for the totals?"]
    assert len(questions.open_(busy)) == 2      # the store itself is only read


def test_664_a_long_line_is_cut_in_the_conversation_and_whole_on_the_page(busy) -> None:
    questions.raise_(busy, "s1", "Which way? " + "many words " * 200, [])
    data = overview.read(busy)
    assert max(map(len, overview.text(data).splitlines())) < 400
    assert any(len(r["text"]) > 2000 for p in data["parts"] for r in p["rows"])


def test_664_questions_of_running_sessions_come_first_and_none_is_hidden(busy) -> None:
    questions.raise_(busy, "gone", "Who may delete a report?", [], at="2026-12-01T00:00:00Z")
    rows = shown(busy)["questions"]["rows"]
    assert [r["text"] for r in rows] == ["Which colour for the totals?", "Who may delete a report?"]
    assert ["not running" in r["note"] for r in rows] == [False, True]
