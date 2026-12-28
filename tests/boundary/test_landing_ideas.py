"""The idea ledger cleans itself at each landing and keeps a trace (SR-649)."""

from __future__ import annotations

import importlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from boundary.test_landing import debug_cases, docs, land_branch
from conftest import git
from mergedriver.mdhelpers import record, write_record
from understand.ideas_help import pick, run

from iaso import ideas
from iaso.boundary import landing

engine_standins = importlib.import_module("understand.fakes").engine_standins
pytestmark = pytest.mark.sr("SR-649")


def aged(repo: Path, idea: str, days: int, **fields) -> None:
    then = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with ideas.change(repo) as rows:
        ideas.find(rows, idea).update({"at": then, "touched": then, **fields})


def state(repo: Path) -> dict[str, str]:
    return {r["id"]: r["state"] for r in ideas.load(repo)}


def land(repo: Path, name: str = "docs/a.md", by: str | None = "s1", build=None) -> dict:
    sha, before = land_branch(repo, build or (lambda root: docs(root, name)))
    git(repo, "branch", "-D", "feat")
    return landing.land(repo, sha, before, merged_by=by)


def told(repo: Path, session: str = "s1") -> str:
    return "\n".join(text for _, text in landing.lines(repo, session=session))


def test_649_ex1_a_landed_loops_idea_is_closed_as_built(repo) -> None:
    for text in ("one", "two"):
        ideas.add(repo, text, why="w")
    with ideas.change(repo) as rows:
        rows[0].update(state="started", started={"intent": "INT-001"})
        rows[1].update(state="started", started={"intent": "INT-002"})
    land(repo, build=lambda root: write_record(
        root, record("INT-001", "One", quote="one", readback="One")))
    assert state(repo) == {"I-1": "closed", "I-2": "started"}
    assert ideas.load(repo)[0]["closed"]["reason"] == "built by INT-001"


def test_649_ex2_an_agents_idea_untouched_61_days_is_closed(repo) -> None:
    ideas.add(repo, "old", why="w")
    ideas.add(repo, "new", why="w")
    aged(repo, "I-1", 61)
    aged(repo, "I-2", 59)
    land(repo)
    assert state(repo) == {"I-1": "closed", "I-2": "open"}
    assert "60 days" in ideas.load(repo)[0]["closed"]["reason"]


def test_649_ex3_the_owners_old_ideas_come_as_one_question(repo, capsys) -> None:
    for text in ("first wish", "second wish"):
        ideas.add(repo, text, by="owner")
    for idea in ("I-1", "I-2"):
        aged(repo, idea, 61)
    land(repo)
    assert state(repo) == {"I-1": "open", "I-2": "open"}
    assert "iaso ideas old" in told(repo)
    assert run(repo, "old") == 0
    out = capsys.readouterr().out
    assert out.count('"question"') == 1 and "first wish" in out and "second wish" in out
    pick(repo, "I-1", "old", "Keep them all")
    assert run(repo, "answer", "I-1") == 0
    land(repo, "docs/b.md")                     # kept: not asked about again
    assert state(repo) == {"I-1": "open", "I-2": "open"}
    assert run(repo, "old") == 0 and "nothing" in capsys.readouterr().out


def test_649_the_owner_closes_all_or_goes_one_by_one(repo, capsys) -> None:
    for text in ("a", "b", "c"):
        ideas.add(repo, text, by="owner")
        aged(repo, ideas.load(repo)[-1]["id"], 61)
    run(repo, "old")
    pick(repo, "I-1", "old", "Choose one by one")
    capsys.readouterr()
    run(repo, "answer", "I-1")
    assert capsys.readouterr().out.count('"question"') == 3
    pick(repo, "I-1", "keep", "Close it")
    pick(repo, "I-2", "keep", "Keep it")
    assert run(repo, "answer", "I-1") == 0 and run(repo, "answer", "I-2") == 0
    assert run(repo, "answer", "I-3") != 0      # no answer: it stays
    assert state(repo) == {"I-1": "closed", "I-2": "open", "I-3": "open"}
    run(repo, "old")
    pick(repo, "I-3", "old", "Close them all")
    run(repo, "answer", "I-3")
    assert state(repo)["I-3"] == "closed" and state(repo)["I-2"] == "open"


def test_649_ex4_a_closed_idea_comes_back_with_everything(repo) -> None:
    ideas.add(repo, "x", why="w")
    run(repo, "rank", "I-1", "next", "--reason", "r")
    with ideas.change(repo) as rows:
        rows[0]["research"] = {"verdict": "unclear"}
    before = ideas.load(repo)[0]
    run(repo, "close", "I-1", "--reason", "no longer applies")
    assert run(repo, "restore", "I-1") == 0
    [idea] = ideas.load(repo)
    for key in ("text", "priority", "reason", "rated_by", "research", "why", "at"):
        assert idea[key] == before[key]
    assert idea["state"] == "open" and "closed" not in idea


def test_649_ex5_closing_a_duplicate_names_it_and_needs_a_reason(repo, capsys) -> None:
    ideas.add(repo, "x", why="w")
    ideas.add(repo, "x too", why="w")
    assert run(repo, "close", "I-2") != 0 and state(repo)["I-2"] == "open"
    assert run(repo, "close", "I-2", "--repeats", "I-9") != 0
    assert run(repo, "close", "I-2", "--repeats", "I-1") == 0
    assert "I-1" in ideas.load(repo)[1]["closed"]["reason"]
    capsys.readouterr()
    run(repo, "--closed")
    assert "repeats I-1" in capsys.readouterr().out


def test_649_ex8_ranking_restarts_the_60_days_and_reading_does_not(repo) -> None:
    for text in ("ranked", "read", "ranked the same", "same rank, new reason"):
        ideas.add(repo, text, why="w")
    for idea in ("I-1", "I-2", "I-3", "I-4"):
        aged(repo, idea, 61, priority="later", reason="r", rated_by="agent")
    run(repo, "rank", "I-1", "next", "--reason", "sooner")
    run(repo, "show", "I-2")
    run(repo)
    run(repo, "rank", "I-3", "later", "--reason", "r")      # no change is no touch
    run(repo, "rank", "I-4", "later", "--reason", "three people ask now")
    land(repo)
    assert state(repo) == {"I-1": "open", "I-2": "closed", "I-3": "closed", "I-4": "open"}


def test_649_the_landing_session_gets_the_open_ideas_and_what_landed(repo) -> None:
    ideas.add(repo, "colour the totals", why="w")
    land(repo, build=lambda root: write_record(
        root, record("INT-001", "Totals are red", quote="one", readback="One")))
    note = told(repo)
    assert "colour the totals" in note and "Totals are red" in note
    assert "colour the totals" not in told(repo, "another")


def test_649_two_landings_in_a_row_lose_no_note(repo) -> None:
    ideas.add(repo, "a wish", by="owner")
    aged(repo, "I-1", 61)
    land(repo, "docs/a.md", by="s1")
    land(repo, "docs/b.md", by="s2")
    assert "iaso ideas old" in told(repo, "s1") and "iaso ideas old" in told(repo, "s2")


def test_649_a_landing_nobody_is_known_to_have_made_goes_to_one_session(repo) -> None:
    ideas.add(repo, "colour the totals", why="w")
    land(repo, by=None)
    assert "colour the totals" in told(repo, "first")
    assert "colour the totals" not in told(repo, "second")
    assert "colour the totals" in told(repo, "first")       # until its turn has shown it


def test_649_the_landing_session_is_told_in_its_work_copy(repo) -> None:
    ideas.add(repo, "colour the totals", why="w")
    land(repo)
    copy = repo.parent / "copy"
    git(repo, "worktree", "add", "-q", "-b", "work", str(copy))
    assert "colour the totals" in told(copy, "s1")


def test_649_a_ledger_that_cannot_be_read_is_a_case_and_the_rest_still_runs(repo) -> None:
    ideas.add(repo, "x", why="w")
    ideas.path(repo).write_text("{", "utf-8")
    result = land(repo)
    assert "queued" in result["line"]
    [case] = [c for c in debug_cases(repo, result["head"]) if c["target"] == "ideas"]
    assert "iaso-ideas.json" in case["detail"]


def test_649_the_landing_job_is_told_which_session_merged(repo, monkeypatch) -> None:
    from iaso import background

    started: list[list[str]] = []
    monkeypatch.setattr(background, "launch", lambda argv, **k: started.append(argv))
    monkeypatch.setenv("IASO_FAKE_DISPATCH", "1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "the-merger")
    assert landing.spawn(repo, "a" * 40, "b" * 40)
    assert started[0][-2:] == ["--merged-by", "the-merger"]
    for name in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID", "CODEX_THREAD_ID"):
        monkeypatch.delenv(name, raising=False)
    assert landing.spawn(repo, "c" * 40, "b" * 40) and "--merged-by" not in started[1]
