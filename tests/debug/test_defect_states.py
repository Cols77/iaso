# ruff: noqa: F811
"""SR-657: a debug case shows one real state, the same wherever it is shown."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from debug.flow import CHECK_TEST, CHECK_TEXT, FINDS, Flow, commit
from debug.test_selffix import (  # noqa: F401 - fixtures
    BRANCH,
    CASE,
    _git,
    fixes_add,
    iaso_repo,
    no_real_models,
)

from iaso import caseflow, casestate, debug
from iaso.api import open_core
from iaso.boundary import landing
from iaso.understand import selfdebug as kind

PID_GONE = 2 ** 22 + 1      # above the kernel's largest pid: never alive


def _case(root: Path, **row) -> dict:
    row = {"id": "report-1", "kind": "report", "target": "flagged", "detail": "it broke",
           "state": "open", "opened": 1.0, **row}
    debug._write_case(root, row)
    return row


@pytest.fixture
def plain(tmp_path: Path) -> Path:
    (tmp_path / ".iaso").mkdir()
    return tmp_path


def _listed(root: Path, capsys) -> dict:
    debug._list(root, True)
    return json.loads(capsys.readouterr().out)


def test_ex1_a_reviewed_fix_not_in_main_is_fix_ready_and_not_resolved(plain, capsys) -> None:
    _case(plain, state="resolved", branch="debug/report-1")
    got = _listed(plain, capsys)
    assert got["cases"][0]["state"] == "fix ready"
    assert (got["open"], got["resolved"]) == (1, 0)
    (row,) = debug.loop_rows(plain)
    assert row["left"] == ["landing", "the live check"]


@pytest.mark.parametrize("why", [
    {"report": "round 1: no fix. Missing: the disk is full"}, {"stage": "held"},
    {"stage": "owner", "waiting": "no larger model is reachable here"}])
def test_ex4_a_technical_failure_waits_and_never_needs_the_owner(plain, capsys, why) -> None:
    row = _case(plain, **why)
    assert _listed(plain, capsys)["cases"][0]["state"] == "waiting"
    said = casestate.next_step(row)
    assert said[0].startswith("waits on ") and len(said[0]) > len("waits on ")
    assert said[1] != "the owner"
    assert "owner" not in debug.loop_rows(plain)[0]["waits"]


def test_only_a_question_reads_needs_the_owner(plain) -> None:
    row = _case(plain, stage="owner", waiting="which model?", question={"question": "which?"})
    assert casestate.state(row) == "needs the owner"
    assert casestate.next_step(row) == ("answer its question", "the owner")


def test_a_fixer_that_died_does_not_read_being_fixed(plain) -> None:
    row = _case(plain, stage="fix", round=1, pid=PID_GONE)
    assert casestate.state(row) == "found"


def test_the_order_puts_what_holds_work_up_first_then_ready_fixes_then_the_oldest() -> None:
    rows = [{"id": "new", "state": "open", "opened": 9.0},
            {"id": "old", "state": "open", "opened": 1.0},
            {"id": "ready", "state": "resolved", "branch": "debug/x", "opened": 8.0},
            {"id": "landing", "state": "open", "kind": "landing-step", "opened": 9.5},
            {"id": "keeper", "state": "open", "opened": 7.0},
            {"id": "copy", "state": "open", "opened": 7.5, "duplicate_of": "keeper"},
            {"id": "gone", "state": "resolved", "closed": "a duplicate"}]
    assert [r["id"] for r in casestate.order(rows)] == [
        "keeper", "landing", "ready", "old", "copy", "new"]


def test_a_state_change_is_dated_and_a_note_is_not(plain) -> None:
    _case(plain)
    debug._update(plain, ["report-1"], models=[{"stage": "evidence"}])
    assert "since" not in debug.all_cases(plain)[0]
    debug._update(plain, ["report-1"], stage="held")
    assert debug.all_cases(plain)[0]["since"] > 1


# --- landed, tried again, confirmed -----------------------------------------------------


def _ready(repo: Path, check=FINDS) -> Flow:
    flow = Flow(repo, fixes_add, check=check)
    assert flow.run().state == "fixed" and debug.state(flow.row) == "fix ready"
    return flow


def _merge(repo: Path, message: str = "a batch") -> str:
    _git(repo, "merge", "-q", "--no-ff", "-m", message, BRANCH)
    return _git(repo, "rev-parse", "HEAD").strip()


def _squash(repo: Path, *, also: bool = False) -> str:
    """The branch's change in main as another commit, the branch itself not merged."""
    for path in ("src/iaso/calc.py", "tests/test_calc.py", "tests/test_check.py", "attempt.txt"):
        text = _git(repo, "show", f"{BRANCH}:{path}")
        (repo / path).parent.mkdir(exist_ok=True)
        (repo / path).write_text(text + ("\n# another fix of the batch\n" if also and path
                                         == "src/iaso/calc.py" else ""), "utf-8")
        _git(repo, "add", path)
    _git(repo, "commit", "-q", "-m", "Land a batch")
    return _git(repo, "rev-parse", "HEAD").strip()


@pytest.mark.parametrize("also", [False, True])
def test_ex2_a_fix_landed_as_another_commit_reads_landed_naming_it(
        iaso_repo: Path, also: bool) -> None:
    flow = _ready(iaso_repo)
    commit(iaso_repo, "other.txt", "x", "main moves on")
    sha = _squash(iaso_repo, also=also)
    commit(iaso_repo, "later.txt", "x", "and on")
    debug.landed(iaso_repo, "HEAD")
    assert debug.state(flow.row) == casestate.LANDED and flow.row["landed"] == sha


def test_ex2_a_branch_merged_in_a_batch_reads_landed(iaso_repo: Path) -> None:
    flow = _ready(iaso_repo)
    head = _merge(iaso_repo)
    debug.landed(iaso_repo, head)
    assert debug.state(flow.row) == casestate.LANDED and flow.row["landed"] == head


def test_ex3_a_message_naming_the_case_or_half_of_the_fix_is_not_landed(iaso_repo: Path) -> None:
    flow = _ready(iaso_repo)
    commit(iaso_repo, "x.txt", "x", f"Merge branch '{BRANCH}': fix {CASE}")
    debug.landed(iaso_repo, "HEAD")
    assert debug.state(flow.row) == "fix ready"
    commit(iaso_repo, "tests/test_check.py", CHECK_TEXT, "the test alone, not the source")
    debug.landed(iaso_repo, "HEAD")
    assert debug.state(flow.row) == "fix ready"


def test_ex2_the_same_change_is_recognised_after_main_moved_past_it(iaso_repo: Path) -> None:
    flow = _ready(iaso_repo)
    sha = _squash(iaso_repo)
    commit(iaso_repo, "src/iaso/calc.py", "def add(a, b):\n    return sum((a, b))\n", "neater")
    debug.landed(iaso_repo, "HEAD")
    assert debug.state(flow.row) == casestate.LANDED and flow.row["landed"] == sha


def test_ex3_a_fix_that_only_adds_lines_is_not_landed_until_main_has_them(
        iaso_repo: Path) -> None:
    def adds_a_file(wt: Path) -> None:
        fixes_add(wt)
        (wt / "src" / "iaso" / "calc.py").write_text(
            "def add(a, b):\n    return a - b  # BUG\n\n\nadd = int.__add__  # kept\n", "utf-8")

    flow = _ready(iaso_repo)
    wt = flow.wt
    adds_a_file(wt)
    _git(wt, "add", "-A")
    _git(wt, "commit", "-q", "--no-verify", "-m", "the fix only adds")
    for path in ("tests/test_calc.py", "tests/test_check.py", "attempt.txt"):
        commit(iaso_repo, path, _git(iaso_repo, "show", f"{BRANCH}:{path}"), "the tests alone")
    debug.landed(iaso_repo, "HEAD")
    assert debug.state(flow.row) == "fix ready"


def test_ex5_what_first_failed_passes_on_the_landed_build_so_the_case_is_confirmed(
        iaso_repo: Path) -> None:
    flow = _ready(iaso_repo)
    debug.landed(iaso_repo, _merge(iaso_repo))
    flow.runner.calls.clear()
    out = flow.run()
    assert out.state == "confirmed" and flow.runner.calls == [[CHECK_TEST]]
    assert debug.state(flow.row) == "confirmed" and flow.row["proven"]
    assert flow.ran == ["check", "diagnosis", "fix", "review"]      # no agent ran for it


def test_ex5_the_landing_queues_the_second_try_and_the_worker_runs_it(
        iaso_repo: Path, monkeypatch) -> None:
    from iaso import selfdebug, stale
    from iaso.understand import jobs, worker

    flow = _ready(iaso_repo)
    monkeypatch.setattr(worker, "start_detached", lambda *a, **k: None)
    debug.landed(iaso_repo, _merge(iaso_repo))
    session = stale.current_session(iaso_repo)
    (job,) = [j for j in jobs.pending(iaso_repo, session) if j.inputs.get("again")]
    real = selfdebug.fix
    monkeypatch.setattr(selfdebug, "fix", lambda c, case, **kw: real(
        c, case, runner=flow.runner, checker=flow.check, fixer=flow.fixer, **kw))
    worker.run_once(open_core(iaso_repo), session, job.id)
    assert debug.state(flow.row) == "confirmed"


def test_ex5_an_older_fix_is_tried_again_with_the_test_it_added(iaso_repo: Path) -> None:
    flow = _ready(iaso_repo)
    debug._update(iaso_repo, [CASE], retry=None)        # filed before a case kept its step
    debug.landed(iaso_repo, _merge(iaso_repo))
    flow.runner.calls.clear()
    assert flow.run().state == "confirmed" and flow.runner.calls[0][0].startswith("tests/")


def test_what_cannot_be_tried_stays_landed_and_says_why(iaso_repo: Path) -> None:
    from iaso import links

    flow = _ready(iaso_repo)
    debug.landed(iaso_repo, _merge(iaso_repo))
    flow.runner = lambda paths: (False, links.Said("ERROR: not found", other=True))
    assert flow.run().state == "landed"
    assert debug.state(flow.row) == casestate.LANDED
    assert "could not be tried" in flow.row["check"]["why"]


def test_ex7_a_step_that_fails_again_opens_the_same_case_with_its_history(
        iaso_repo: Path) -> None:
    flow = _ready(iaso_repo)
    debug.landed(iaso_repo, _merge(iaso_repo))
    commit(iaso_repo, "src/iaso/calc.py", "def add(a, b):\n    return a - b  # BUG\n", "undone")
    assert flow.run().state == "reopened"
    row = flow.row
    assert debug.state(row) == "found" and row["id"] == CASE and not row.get("branch")
    assert row["history"][-1]["landed"] and "fails again" in row["history"][-1]["report"]
    assert row["retry"]["test"] == CHECK_TEST
    # it is fixed again on a branch of its own: the first one is in main and is kept
    again = Flow(iaso_repo, fixes_add)
    again.__class__ = type("Again", (Flow,), {"wt": property(
        lambda self: iaso_repo / ".iaso" / "wt" / "debug-hook-stop-1-again1")})
    out = again.run()
    assert out.state == "fixed" and out.branch == f"{BRANCH}-again1", out.detail
    assert _git(iaso_repo, "rev-parse", "--verify", BRANCH)


def _screens(repo: Path, *names: str) -> None:
    for name in names:
        debug._write_case(repo, {"id": name, "kind": "report", "target": "flagged",
                                 "detail": f"{name} is drawn twice", "state": "resolved",
                                 "branch": f"debug/{name}", "landed": "abc", "opened": 1.0,
                                 "screen": True, "where": f"the {name} row of the band"})


def _asked(repo: Path) -> list[str]:
    return [text for key, text in landing.lines(repo, session="s") if key.startswith("seen:")]


def _answer(repo: Path, label: str) -> None:
    core = open_core(repo)
    ask = next(c["question"] for c in debug.all_cases(repo) if c.get("question"))
    core.log_append_many("events", [("question-answer", {
        "session": "s", "question": ask["question"], "options": ask["options"],
        "answer": label, "via": "question-tool"})])
    kind.resume_picked(core, "s")


def _states(repo: Path) -> dict[str, str]:
    return {c["id"]: debug.state(c) for c in debug.all_cases(repo) if c["id"] != CASE}


def test_ex6_three_screen_only_fixes_are_one_question_saying_where_to_look(
        iaso_repo: Path) -> None:
    _screens(iaso_repo, "alpha", "beta", "gamma")
    (text,) = _asked(iaso_repo)
    assert all(f"the {n} row of the band" in text for n in ("alpha", "beta", "gamma"))
    assert set(_states(iaso_repo).values()) == {casestate.LANDED}       # until the answer
    _answer(iaso_repo, caseflow.ALL_WORK)
    assert set(_states(iaso_repo).values()) == {"confirmed"} and _asked(iaso_repo) == []


def test_ex6_one_that_still_fails_is_found_one_by_one(iaso_repo: Path) -> None:
    _screens(iaso_repo, "alpha", "beta")
    _asked(iaso_repo)
    _answer(iaso_repo, caseflow.SOME_FAIL)
    for label in (caseflow.WORKS, caseflow.FAILS):
        (text,) = _asked(iaso_repo)
        assert "One fix" in text
        _answer(iaso_repo, label)
    assert sorted(_states(iaso_repo).values()) == ["confirmed", "found"]


def test_ex6_not_looked_yet_leaves_it_landed_and_is_never_asked_again(iaso_repo: Path) -> None:
    _screens(iaso_repo, "alpha")
    _asked(iaso_repo)
    _answer(iaso_repo, caseflow.NOT_YET)
    assert _states(iaso_repo) == {"alpha": casestate.LANDED} and _asked(iaso_repo) == []


def test_ex8_a_full_run_keeps_its_state_in_the_case_files_and_git_alone(iaso_repo: Path) -> None:
    def files() -> set[str]:
        return {p.relative_to(iaso_repo).as_posix() for p in (iaso_repo / ".iaso").rglob("*")
                if p.is_file() and "/wt/" not in p.as_posix()}

    before = files()
    flow = _ready(iaso_repo)
    debug.landed(iaso_repo, _merge(iaso_repo))
    assert flow.run().state == "confirmed"
    new = {f for f in files() - before
           if not f.startswith((".iaso/log/", ".iaso/cache/", ".iaso/session/"))}
    assert new <= {debug._case_path(iaso_repo, CASE).relative_to(iaso_repo).as_posix()}
    assert not [f for f in files() if f.endswith((".db", ".sqlite", ".sqlite3"))]


def test_a_case_taken_up_twice_in_one_session_is_queued_twice(
        iaso_repo: Path, monkeypatch) -> None:
    from iaso import stale
    from iaso.understand import jobs, worker

    monkeypatch.setattr(worker, "start_detached", lambda *a, **k: None)
    monkeypatch.setenv("IASO_JOB", "selfdebug")
    debug.release(iaso_repo, CASE)                          # inside a job nothing is queued
    session = stale.current_session(iaso_repo)
    core = open_core(iaso_repo)

    def again() -> list[str]:
        return [j.id for j in jobs.queued(iaso_repo, session) if j.inputs.get("again")]

    assert again() == []
    monkeypatch.delenv("IASO_JOB")
    kind.resume_picked(core, session)                       # the next turn does
    assert len(again()) == 1
    kind.resume_picked(core, session)
    assert len(again()) == 1                                # once for each time
    debug.release(iaso_repo, CASE)
    assert len(again()) == 2


def test_a_case_waiting_for_the_running_fix_says_so_everywhere(plain: Path, capsys) -> None:
    """One fix runs at a time: the others wait for it, and none of them reads as just found."""
    row = _case(plain, stage="turn")
    assert _listed(plain, capsys)["cases"][0]["state"] == casestate.WAITING
    assert casestate.next_step(row) == ("waits on the fix that is running", "IASO")
    [shown] = debug.loop_rows(plain)
    assert (shown["progress"], shown["waits"]) == ("waits its turn: one fix at a time",
                                                   "the fix that is running")
    assert caseflow.held_by(plain, row) == ""      # the fixer itself takes it up again
