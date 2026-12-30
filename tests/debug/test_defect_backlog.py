"""SR-659: one pass of the older cases on today's main; it shows first and changes nothing."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import pytest
from debug.flow import CHECK_TEST, FINDS, GOOD, commit, leaves_test
from debug.test_selffix import CASE, _git, iaso_repo  # noqa: F401

from iaso import backlog, casestate, debug, links
from iaso.api import open_core
from iaso.contracts import DispatchError
from iaso.understand import selfdebug as jobs

pytestmark = pytest.mark.sr("SR-659")
MONTHS = 70 * 86400


class Pass:
    """The pass on ``repo`` with the checker scripted by case id and the tests read from the
    copy's code: a case it has no answer for could not be tried."""

    def __init__(self, repo: Path, **says: Any) -> None:
        self.repo, self.says, self.asked = repo, says, []
        self.wt = repo / ".iaso" / "wt" / "debug-backlog"

    def checker(self, *, case: dict, worktree: Path, **_: Any) -> dict[str, Any]:
        self.asked.append(case["id"])
        said = self.says.get(case["id"].replace("-", "_"), {"test": "", "why": "no step"})
        if isinstance(said, Exception):
            raise said
        if said is FINDS:
            leaves_test(worktree)
        return said

    def runner(self, _paths: list[str]) -> tuple[bool, str]:
        calc = self.wt / "src" / "iaso" / "calc.py"
        if not calc.exists():
            return False, links.Said("no module", other=True)
        return "BUG" not in calc.read_text("utf-8"), ""

    def show(self) -> int:
        return backlog.show(open_core(self.repo), self.checker, self.runner)

    def apply(self) -> int:
        return debug.run("debug", ["--root", str(self.repo), "backlog", "--apply"])


@pytest.fixture
def queued(monkeypatch) -> list[str]:
    out: list[str] = []
    monkeypatch.setattr(debug, "_queue_fix", lambda root, case, again=False: out.append(case))
    return out


def _old(repo: Path, case_id: str, **row: Any) -> None:
    """A case as an earlier flow left it: no time stored, only its file's."""
    path = debug._folder(repo) / debug._name(case_id)
    path.write_text(json.dumps({"id": case_id, "kind": "hook-error", "target": "stop",
                                "detail": f"{case_id} fails", "state": "open", **row}), "utf-8")
    then = time.time() - MONTHS
    os.utime(path, (then, then))


def _aged(repo: Path) -> None:
    """The repository's first commit is older than its cases."""
    when = str(int(time.time() - MONTHS - 86400))
    env = {**os.environ, "GIT_COMMITTER_DATE": f"{when} +0000", "GIT_AUTHOR_DATE": f"{when} +0000"}
    import subprocess

    subprocess.run(["git", "commit", "-q", "--amend", "--no-edit"], cwd=repo, env=env, check=True)


def _files(repo: Path) -> dict[str, tuple[str, float]]:
    return {p.name: (p.read_text("utf-8"), p.stat().st_mtime)
            for p in debug._folder(repo).glob("*.json")}


def _row(repo: Path, case_id: str) -> dict[str, Any]:
    return next(r for r in debug.all_cases(repo) if r["id"] == case_id)


def test_ex1_the_first_run_shows_each_case_and_changes_no_file(
        iaso_repo: Path, queued: list[str], capsys) -> None:  # noqa: F811
    _old(iaso_repo, "reported", report="round 1: x; round 2: y. Missing: a judge.")
    _old(iaso_repo, "waits", stage="owner", waiting="choose", question={"question": "which?"})
    _old(iaso_repo, "over", state="resolved", proven="2026-11-01")
    before, head = _files(iaso_repo), _git(iaso_repo, "rev-parse", "HEAD")
    assert Pass(iaso_repo, reported=FINDS).show() == 0
    out = capsys.readouterr().out
    assert _files(iaso_repo) == before and _git(iaso_repo, "rev-parse", "HEAD") == head
    assert queued == [] and "3 cases" in out and "over" not in out
    assert f"reported: waiting -> found: {CHECK_TEST} fails on today's main" in out
    assert "waits: needs the owner -> found: no step" in out and f"{CASE}: found -> found" in out


def test_ex2_an_old_case_that_still_fails_stays_open_and_is_taken_up(
        iaso_repo: Path, queued: list[str], capsys) -> None:  # noqa: F811
    _old(iaso_repo, "old-one", report="round 1: x. Missing: a judge.", log="Traceback")
    work = Pass(iaso_repo, old_one=FINDS)
    assert work.show() == 0 and work.apply() == 0
    row = _row(iaso_repo, "old-one")
    assert debug.state(row) == casestate.FOUND and "old-one" in queued
    assert row["check"]["happens"] == "yes" and row["retry"]["test"] == CHECK_TEST
    assert "Traceback" in row["log"] and "round 1: x" in row["log"]     # nothing said is lost


def test_ex2_a_case_nothing_can_try_is_not_closed_for_its_age(
        iaso_repo: Path, queued: list[str]) -> None:  # noqa: F811
    _old(iaso_repo, "old-one")
    work = Pass(iaso_repo)
    assert work.show() == 0 and work.apply() == 0
    assert debug.state(_row(iaso_repo, "old-one")) == casestate.FOUND and "old-one" in queued


def test_ex3_a_case_main_fixed_meanwhile_is_closed_naming_the_commit(
        iaso_repo: Path, queued: list[str], capsys) -> None:  # noqa: F811
    _aged(iaso_repo)
    _old(iaso_repo, "old-one")
    _git(iaso_repo, "branch", "debug/old-one")
    commit(iaso_repo, "notes.txt", "x\n", "something else")
    fix = commit(iaso_repo, "src/iaso/calc.py", GOOD, "a sum, in passing")
    commit(iaso_repo, "notes.txt", "y\n", "something else")
    work = Pass(iaso_repo, old_one=FINDS)
    assert work.show() == 0 and f"-> closed: fixed by {fix[:9]}" in capsys.readouterr().out
    assert work.apply() == 0
    row = _row(iaso_repo, "old-one")
    assert debug.state(row) == casestate.CLOSED and fix[:9] in row["closed"]
    assert _git(iaso_repo, "branch", "--list", "debug/old-one").strip()
    assert "old-one" not in queued


def test_ex3_a_fix_landed_as_another_commit_is_confirmed_naming_it(
        iaso_repo: Path, queued: list[str], capsys) -> None:  # noqa: F811
    _git(iaso_repo, "checkout", "-q", "-b", "debug/old-one")
    leaves_test(iaso_repo)
    _git(iaso_repo, "add", "tests")
    commit(iaso_repo, "src/iaso/calc.py", GOOD, "the fix")
    _git(iaso_repo, "checkout", "-q", "main")
    commit(iaso_repo, "notes.txt", "x\n", "something else")
    _git(iaso_repo, "cherry-pick", "debug/old-one")
    there = _git(iaso_repo, "rev-parse", "HEAD").strip()
    _old(iaso_repo, "old-one", state="resolved", branch="debug/old-one")
    work = Pass(iaso_repo)
    assert work.show() == 0 and "fix ready -> confirmed" in capsys.readouterr().out
    assert work.apply() == 0
    row = _row(iaso_repo, "old-one")
    assert debug.state(row) == casestate.CONFIRMED and row["landed"] == there
    assert "old-one" not in work.asked                  # its own test was enough
    assert _git(iaso_repo, "branch", "--list", "debug/old-one").strip()


def test_ex4_a_pass_stopped_halfway_goes_on_with_the_rest(
        iaso_repo: Path, queued: list[str], capsys) -> None:  # noqa: F811
    for name in ("a1", "a2", "a3"):
        _old(iaso_repo, name)
    limit = DispatchError("run", "You've hit your 5-hour limit")
    work = Pass(iaso_repo, a2=limit)
    assert work.show() == 1 and "stopped at a limit" in capsys.readouterr().out
    first = list(work.asked)
    work.says, work.asked = {}, []
    assert work.show() == 0
    done = [c for c in first if c != "a2"]
    assert "a2" in work.asked and not set(done) & set(work.asked)
    assert sorted(done + work.asked) == ["a1", "a2", "a3", CASE]
    assert work.apply() == 0 and sorted(queued) == ["a1", "a2", "a3", CASE]
    queued.clear()
    capsys.readouterr()
    assert work.apply() == 0 and queued == []           # each case once
    assert "moved on" not in capsys.readouterr().out
    work.asked = []
    assert work.show() == 0 and work.asked == []


def test_nothing_is_changed_before_it_was_shown(iaso_repo: Path, queued, capsys) -> None:  # noqa: F811
    _old(iaso_repo, "a1")
    before = _files(iaso_repo)
    assert Pass(iaso_repo).apply() == 1 and "nothing was shown yet" in capsys.readouterr().out
    assert _files(iaso_repo) == before and queued == []


def test_a_case_that_moved_on_after_the_first_run_is_left_alone(
        iaso_repo: Path, queued: list[str]) -> None:  # noqa: F811
    _old(iaso_repo, "a1")
    work = Pass(iaso_repo)
    assert work.show() == 0
    debug.finish(iaso_repo, "a1", closed="by hand")
    assert work.apply() == 0
    assert _row(iaso_repo, "a1")["closed"] == "by hand" and "a1" not in queued


def test_the_cases_are_taken_up_a_few_at_a_time_what_holds_up_work_first(
        iaso_repo: Path, monkeypatch) -> None:  # noqa: F811
    from iaso.understand import files, queue

    sent: list[str] = []

    def enqueue(core: Any, job: Any) -> None:
        sent.append(job.inputs["case"])
        files.write_json_atomic(files.jobs_dir(core.root, "s") / f"{job.id}.json", {})

    monkeypatch.setattr(queue, "enqueue", enqueue)
    debug.finish(iaso_repo, CASE, closed="not part of this")
    for n in range(5):
        _old(iaso_repo, f"a{n}", take_up="1", opened=float(n + 1))
    _old(iaso_repo, "landing", kind="landing-step", take_up="1", opened=99.0)
    core = open_core(iaso_repo)
    jobs.take_up(core, "s")
    jobs.take_up(core, "s")
    assert sent == ["landing", "a0", "a1"]
    done = next(files.jobs_dir(iaso_repo, "s").glob("*.json"))
    files.write_json_atomic(files.results_dir(iaso_repo, "s") / done.name, {})
    jobs.take_up(core, "s")
    assert sent == ["landing", "a0", "a1", "a2"]
