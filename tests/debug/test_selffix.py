"""SR-326: a debug case in iaso's own repository becomes a fix on a branch of its own: a
worktree, a fixer that names a failing test, verification (the test fails without the source
change and passes with it, covering tests, nothing stale, the judge keeps every meaning), a
commit with the requirement trailer, or after three rounds a defect report. The fixer is
scripted and edits a scratch iaso-shaped repository; the runner and the judge are stubbed;
git is real."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from iaso import caseflow, debug, selfdebug, stale
from iaso import heavy as heavy_mod
from iaso.api import open_core
from iaso.config import Config
from iaso.contracts import DispatchError, Target
from iaso.understand import jobs, judge, repin
from iaso.understand import selfdebug as kind
from iaso.understand.repin import Meaning

pytestmark = pytest.mark.sr("SR-326")

SR1 = """---
id: SR-001
title: Adds numbers
feature: FEAT-001
statement: add returns the sum{suffix}.
---
"""
DEC1 = """---
id: DEC-001
title: Does add round its result?
question: Does add round its result?
chosen: 'No: add returns the exact sum'
alternatives:
- Round to two decimals
---
"""
CASE = "hook-stop-1"
BRANCH = "debug/hook-stop-1"


def _fix_commits(repo: Path) -> str:
    """The commits of a fix on the debug branch; a failed round's kept attempt is no fix."""
    return _git(repo, "rev-list", "--count", "--invert-grep", "--grep=^iaso fixer: round",
                f"main..{BRANCH}").strip()
TEST = "tests/test_calc.py::test_add"


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, check=True, capture_output=True,
                          text=True, encoding="utf-8")
    return done.stdout


@pytest.fixture(autouse=True)
def no_real_models(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(repin, "open_decider_tier", lambda core: None)
    monkeypatch.setattr(repin, "open_diagnoser", lambda core: None)
    # a larger model is reachable where the owner's `claude` command exists: give the test one
    # (an empty command, never run) so it passes on a machine that has none, such as CI's
    from understand.providers_helpers import write_command
    bin_dir = tmp_path / "claude-bin"
    bin_dir.mkdir()
    write_command(bin_dir / "claude", "")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")


@pytest.fixture
def iaso_repo(repo: Path, write_record, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A iaso-shaped repository with a defect in src/iaso/calc.py, a requirement whose code
    link names it and a decision pinned to the requirement; one open debug case."""
    (repo / "pyproject.toml").write_text('[project]\nname = "iaso"\n', "utf-8")
    (repo / "src" / "iaso").mkdir(parents=True)
    (repo / "src" / "iaso" / "__init__.py").write_text("", "utf-8")
    monkeypatch.setattr(selfdebug, "_known", lambda: [repo])
    (repo / "src" / "iaso" / "calc.py").write_text(
        "def add(a, b):\n    return a - b  # BUG\n", "utf-8")
    write_record(repo, SR1.format(suffix=""))
    write_record(repo, DEC1)
    core = open_core(repo)
    core.add_link("SR-001", "implemented_by", Target(path="src/iaso/calc.py"))
    core.add_link("DEC-001", "decides", Target(record="SR-001"))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "setup")
    debug.open_case(repo, id=CASE, kind="hook-error", target="stop",
                    detail="ValueError: add is wrong (SR-001)")
    return repo


class Fixer:
    """Scripted: round n runs ``steps[n-1]`` on the worktree and names the test."""

    def __init__(self, *steps) -> None:
        self.steps, self.models, self.wt = list(steps), [], None

    def __call__(self, *, round, case, evidence, worktree, model, previous, **_):
        self.models.append(model)
        self.wt = worktree
        self.evidence, self.previous = evidence, previous
        self.steps[min(round, len(self.steps)) - 1](worktree)
        (worktree / "attempt.txt").write_text(str(time.time_ns()), "utf-8")   # never no change
        return {"test": TEST, "files": []}


def fixes_add(wt: Path) -> None:
    (wt / "tests").mkdir(exist_ok=True)
    (wt / "tests" / "test_calc.py").write_text(
        "from iaso.calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n", "utf-8")
    (wt / "src" / "iaso" / "calc.py").write_text(
        "def add(a, b):\n    return a + b\n", "utf-8")


def fixes_nothing(wt: Path) -> None:
    (wt / "tests").mkdir(exist_ok=True)
    (wt / "tests" / "test_calc.py").write_text("def test_add():\n    assert False\n", "utf-8")


class Runner:
    """Every run passes unless the worktree's calc.py still holds the defect."""

    def __init__(self, fixer: Fixer) -> None:
        self.fixer, self.calls = fixer, []

    def __call__(self, paths):
        ok = "BUG" not in (self.fixer.wt / "src" / "iaso" / "calc.py").read_text("utf-8")
        self.calls.append((list(paths), ok))
        return ok, "passed" if ok else "failed: the defect"


class Judge:
    def __init__(self, answer: Meaning) -> None:
        self.answer, self.asked = answer, []

    def same_meaning(self, **shown):
        self.asked.append(shown)
        return self.answer

    def within_requirement(self, **shown):     # SR-499: reads what the fix adds
        # a repair that changes what a requirement says is the moved link's question, not this one
        repairs = shown.get("fault") and self.answer.unchanged is False
        return Meaning(True, "it repairs") if repairs else self.answer


def _fix(repo: Path, fixer: Fixer, answer: Meaning, rounds: int = 3, **extra):
    core = open_core(repo)
    case = next(c for c in debug.open_cases(repo) if c["id"] == CASE)
    runner, sonnet = Runner(fixer), Judge(answer)
    from debug.staged import ok_stages  # SR-388: the diagnosis and the review, scripted

    out = selfdebug.fix(core, case, rounds=rounds, fixer=fixer, runner=runner, judge=sonnet,
                        **ok_stages(), **extra)
    return out, runner, sonnet


def _state(repo: Path) -> str:
    return next(c["state"] for c in debug.all_cases(repo) if c["id"] == CASE)


def test_ex1_a_planted_defect_ends_as_a_branch_with_its_failing_then_passing_test(
        iaso_repo: Path) -> None:
    fixer = Fixer(fixes_add)
    out, runner, sonnet = _fix(iaso_repo, fixer, Meaning(True, "wording only", 0.9))
    assert out.state == "fixed" and out.branch == BRANCH, out.detail
    assert _git(iaso_repo, "show", f"{BRANCH}:tests/test_calc.py").count("def test_add") == 1
    assert "return a + b" in _git(iaso_repo, "show", f"{BRANCH}:src/iaso/calc.py")
    assert "SR: SR-001" in _git(iaso_repo, "log", "-1", "--format=%B", BRANCH)
    # the trailer names the model that ran the round, not a fixed one
    assert _git(iaso_repo, "log", "-1", "--format=%B", BRANCH).rstrip().endswith(
        "Co-Authored-By: Claude Sonnet <noreply@anthropic.com>")
    assert selfdebug._coauthor("claude-opus-5-5").startswith(
        "\n\nCo-Authored-By: Claude Opus 5.5 <")
    assert "Claude Opus 4.1 <" in selfdebug._coauthor("claude-opus-4-1-20250805")
    assert "Claude Sonnet 4 <" in selfdebug._coauthor("claude-sonnet-4-20250514")
    assert selfdebug._coauthor("gpt-5.3-codex") == "\n"
    # the test failed without the source change, then passed with it; the covering tests passed
    assert [c for c in runner.calls if c[0] == [TEST]] == [([TEST], True), ([TEST], False)]
    assert (["src/iaso/calc.py"], True) in runner.calls
    wt_core = open_core(fixer.wt)
    assert [s.link.id for s in wt_core.link_states() if s.state != "current"] == []
    assert len(sonnet.asked) == 1
    assert [e.payload["case"] for e in open_core(iaso_repo).log_read(
        "events", ["selfdebug-review"])] == [CASE]
    assert _state(iaso_repo) == "resolved"
    assert next(c for c in debug.all_cases(iaso_repo) if c["id"] == CASE)["branch"] == BRANCH
    assert "SR-001" in fixer.evidence["records"] and fixer.models == ["sonnet"]


def test_ex2_a_stale_link_is_repinned_when_the_meaning_holds_else_nothing_is_committed(
        iaso_repo: Path) -> None:
    fixer = Fixer(fixes_add)
    out, _, _ = _fix(iaso_repo, fixer, Meaning(False, "add now adds"), rounds=1)
    # SR-509: the fix edits no record, so a changed meaning goes to the owner (SR-326 EX-3)
    assert out.state == "owner" and "SR-001#0" in out.detail
    assert _state(iaso_repo) == "open"
    assert _fix_commits(iaso_repo) == "0"
    again, _, _ = _fix(iaso_repo, fixer, Meaning(True, "the same meaning"))
    assert again.state == "aside"           # nothing runs before the owner's answer
    row = next(c for c in debug.open_cases(iaso_repo) if c["id"] == CASE)
    caseflow.answered(iaso_repo, row, "Keep the behaviour (Recommended)", "d1")
    out, _, _ = _fix(iaso_repo, fixer, Meaning(True, "the same meaning"))
    assert out.state == "fixed" and _state(iaso_repo) == "resolved"
    assert _fix_commits(iaso_repo) == "1"
    assert all(s.state == "current" for s in open_core(fixer.wt).link_states(["SR-001"]))


def test_ex3_a_changed_meaning_is_one_owner_question_and_no_commit(
        iaso_repo: Path, write_record) -> None:
    # SR-509: the fix changes code only; the judge reads the moved link's meaning as changed
    fixer = Fixer(fixes_add)
    out, _, _ = _fix(iaso_repo, fixer, Meaning(False, "the sum is now rounded to two decimals"))
    assert out.state == "owner" and _state(iaso_repo) == "open"
    assert _fix_commits(iaso_repo) == "0"
    # SR-534: the attempt is kept as a commit, then taken out of the branch's code
    assert _git(iaso_repo, "rev-list", "--count", f"main..{BRANCH}").strip() == "2"
    assert _git(iaso_repo, "diff", "main", BRANCH) == ""
    from debug.flow import owner_asked

    (text,) = owner_asked(iaso_repo, "s1")
    assert "rounded to two decimals" in text and "SR-001" not in text


def test_ex4_rounds_used_up_wait_for_the_owners_pick_and_ask_the_judge_nothing(
        iaso_repo: Path) -> None:
    # SR-514, SR-656: no run climbs by itself; a stopped case waits for the owner's pick
    fixer = Fixer(fixes_nothing)
    out, _, _ = _fix(iaso_repo, fixer, Meaning(True, "same"))
    assert out.state == "waiting" and len(out.rounds) == 2      # the same failure twice stops
    assert fixer.models == ["sonnet", "sonnet"]
    (row,) = [c for c in debug.open_cases(iaso_repo) if c["id"] == CASE]
    assert debug.state(row) == "needs the owner" and row["question"] == out.question
    assert _fix_commits(iaso_repo) == "0"
    assert not judge.questions_path(iaso_repo, stale.current_session(iaso_repo)).exists()


def test_ex5_no_judge_holds_the_workflow_says_so_once_and_commits_nothing(
        iaso_repo: Path) -> None:
    fixer = Fixer(fixes_add)
    out, _, _ = _fix(iaso_repo, fixer, Meaning(None, "no key", 0.0, unreachable=True))
    assert out.state == "held" and "waiting" in out.line and len(fixer.models) == 1
    assert _state(iaso_repo) == "open"
    assert _fix_commits(iaso_repo) == "0"
    again, _, _ = _fix(iaso_repo, Fixer(fixes_add), Meaning(None, "no key", 0.0))
    assert again.state == "held" and again.line == ""


def test_ex6_the_main_checkout_is_not_written_and_not_merged(iaso_repo: Path) -> None:
    head = _git(iaso_repo, "rev-parse", "HEAD")
    calc = (iaso_repo / "src" / "iaso" / "calc.py").read_text("utf-8")
    out, _, _ = _fix(iaso_repo, Fixer(fixes_add), Meaning(True, "same"))
    assert out.state == "fixed"
    assert _git(iaso_repo, "rev-parse", "HEAD") == head
    assert _git(iaso_repo, "rev-parse", "main") == head
    assert _git(iaso_repo, "status", "--porcelain", "--untracked-files=no") == ""
    assert (iaso_repo / "src" / "iaso" / "calc.py").read_text("utf-8") == calc
    assert not (iaso_repo / "tests" / "test_calc.py").exists()


def test_the_case_is_queued_as_a_background_job_only_in_iasos_own_repository(
        iaso_repo: Path, tmp_path: Path) -> None:
    core = open_core(iaso_repo)
    job = kind.build(core, stale.current_session(iaso_repo), case=CASE)
    assert selfdebug.applies(core) is None
    assert jobs.job_path(iaso_repo, job.session, job.id).exists()
    assert kind.recompute(core, job) == {"case": CASE}
    assert "not iaso's own" in selfdebug.applies(SimpleNamespace(root=tmp_path, config=Config()))


def test_the_background_run_waits_for_the_heavy_lock(repo: Path, monkeypatch) -> None:
    """One heavy job at a time across sessions: a run waits while another holds the lock,
    takes it, and leaves none behind."""
    import threading

    monkeypatch.setattr(heavy_mod, "HEAVY_WAIT_S", 0.01)
    lock = repo / ".git" / "iaso-heavy.lock"
    lock.write_text("another session: pytest\n", encoding="utf-8")
    seen: list[str] = []

    def job() -> None:
        with selfdebug.heavy(repo, "selfdebug x: pytest"):
            seen.append(lock.read_text(encoding="utf-8").splitlines()[0])

    t = threading.Thread(target=job)
    t.start()
    t.join(0.2)
    assert t.is_alive() and not seen          # still waiting on the other session
    lock.unlink()
    t.join(5)
    assert seen == ["selfdebug x: pytest"] and not lock.exists()


def test_the_background_job_runs_the_fix(iaso_repo: Path, monkeypatch) -> None:
    got: dict = {}
    monkeypatch.setattr(selfdebug, "fix", lambda core, case, **kw: got.update(kw)
                        or selfdebug.Outcome("fixed", BRANCH, "ok"))
    job = kind.build(open_core(iaso_repo), "s", case=CASE)
    kind.cascade(open_core(iaso_repo), job)
    assert got == {"guard": None}     # SR-388: the worker's guard, none outside the worker


def test_a_fix_stopped_by_the_usage_limit_is_a_failure_that_runs_again_after_the_wait(
        iaso_repo: Path, monkeypatch) -> None:
    """report-5777d805: a "waiting" outcome (usage limit) was saved as a finished ok result,
    so ``queue.retry_failed`` never ran the job again although the case stayed open."""
    import calendar
    import time

    from iaso.understand import files, queue, worker

    why = ("You've hit your session limit; not counted as a round, the case stays open and "
           "runs again when it is gone")
    monkeypatch.setattr(selfdebug, "fix", lambda core, case, **kw:
                        selfdebug.Outcome("waiting", BRANCH, why))
    core = open_core(iaso_repo)
    job = kind.build(core, "s", case=CASE)
    files.write_json_atomic(jobs.job_path(iaso_repo, "s", job.id), files.job_to_json(job))
    worker.run_once(core, "s", job.id)
    result = jobs.result(iaso_repo, "s", job.id)
    assert result.status == "error" and "session limit" in result.error.message
    assert [r.job for r in queue.failures(core, "s")] == [job.id]      # retry_failed sees it
    failed = calendar.timegm(time.strptime(result.finished, "%Y-%m-%dT%H:%M:%SZ"))
    assert not queue.due(result, 1, now=failed + 1)                    # the host wait holds
    assert queue.due(result, 1, now=failed + queue.HOST_WAIT_S[0])     # then it runs again
    # the environment's failure is no failure of the job's
    assert not (files.read_json(files.failures_path(iaso_repo, "s")) or {}).get("consecutive")


def _commit_file(root: Path, name: str) -> None:
    (root / name).write_text(name, "utf-8")
    _git(root, "add", name)
    _git(root, "commit", "-q", "-m", name)


def _boom(**kw):
    raise AssertionError("a landed case runs no fixer")


def test_ex7_a_branch_with_its_own_commit_in_head_is_landed_and_the_case_resolved(
        iaso_repo: Path) -> None:
    _git(iaso_repo, "checkout", "-q", "-b", BRANCH)
    _commit_file(iaso_repo, "fix.txt")
    _git(iaso_repo, "checkout", "-q", "main")
    _git(iaso_repo, "merge", "-q", "--ff-only", BRANCH)
    core = open_core(iaso_repo)
    case = next(c for c in debug.open_cases(iaso_repo) if c["id"] == CASE)
    out = selfdebug.fix(core, case, fixer=_boom, runner=_boom, judge=_boom)
    assert out.state == "landed" and out.branch == BRANCH
    assert out.detail == f"already landed: {BRANCH}"
    assert _state(iaso_repo) == "resolved"
    assert not (iaso_repo / ".iaso" / "wt" / "debug-hook-stop-1").exists()
    assert _git(iaso_repo, "rev-parse", "--verify", BRANCH)       # merged branches are kept


def test_ex7_a_branch_without_its_own_commit_or_not_in_head_is_not_landed(
        iaso_repo: Path) -> None:
    assert not selfdebug.landed(iaso_repo, BRANCH)                 # no such branch
    _git(iaso_repo, "branch", BRANCH)                              # created, never fixed
    _commit_file(iaso_repo, "later.txt")                           # main moves on
    assert not selfdebug.landed(iaso_repo, BRANCH)
    _git(iaso_repo, "checkout", "-q", BRANCH)
    _commit_file(iaso_repo, "fix.txt")                             # its own commit, unmerged
    _git(iaso_repo, "checkout", "-q", "main")
    assert not selfdebug.landed(iaso_repo, BRANCH)
    _git(iaso_repo, "merge", "-q", "--no-edit", BRANCH)
    assert selfdebug.landed(iaso_repo, BRANCH)


def test_ex7_a_branch_without_a_reflog_is_not_landed(iaso_repo: Path) -> None:
    _git(iaso_repo, "checkout", "-q", "-b", BRANCH)
    _commit_file(iaso_repo, "fix.txt")
    _git(iaso_repo, "checkout", "-q", "main")
    _git(iaso_repo, "merge", "-q", "--ff-only", BRANCH)
    assert selfdebug.landed(iaso_repo, BRANCH)
    (iaso_repo / ".git" / "logs" / "refs" / "heads" / "debug" / "hook-stop-1").unlink()
    assert not selfdebug.landed(iaso_repo, BRANCH)


def test_ex8_a_branch_checked_out_elsewhere_is_reused_and_brought_to_head_when_unfixed(
        iaso_repo: Path, tmp_path: Path) -> None:
    other = tmp_path / "elsewhere"
    _git(iaso_repo, "worktree", "add", "-q", "-b", BRANCH, str(other))
    _commit_file(iaso_repo, "later.txt")                           # main moves on
    wt, branch = selfdebug._worktree(iaso_repo, CASE)
    assert wt == other and branch == BRANCH
    assert _git(other, "rev-parse", "HEAD") == _git(iaso_repo, "rev-parse", "HEAD")
    assert not selfdebug.landed(iaso_repo, BRANCH)                 # moving forward is no fix
    assert not (iaso_repo / ".iaso" / "wt" / "debug-hook-stop-1").exists()


def test_ex8_a_branch_with_its_own_commit_or_a_dirty_worktree_is_used_as_it_is(
        iaso_repo: Path, tmp_path: Path) -> None:
    dirty, fixed = tmp_path / "dirty", tmp_path / "fixed"
    _git(iaso_repo, "worktree", "add", "-q", "-b", BRANCH, str(dirty))
    (dirty / "README.md").write_text("edited\n", "utf-8")
    _commit_file(iaso_repo, "later.txt")
    before = _git(dirty, "rev-parse", "HEAD")
    assert selfdebug._worktree(iaso_repo, CASE)[0] == dirty
    assert _git(dirty, "rev-parse", "HEAD") == before
    _git(iaso_repo, "worktree", "add", "-q", "-b", "debug/other-1", str(fixed))
    _commit_file(fixed, "fix.txt")
    tip = _git(fixed, "rev-parse", "HEAD")
    assert selfdebug._worktree(iaso_repo, "other-1")[0] == fixed
    assert _git(fixed, "rev-parse", "HEAD") == tip


def test_an_environment_error_is_no_round_and_no_report(
        iaso_repo: Path) -> None:
    """report-63c3de43: a usage limit stops the run at once; the case stays open."""
    def limit(wt: Path) -> None:
        raise DispatchError("run", "You've hit your 5-hour limit · resets 1:10pm")

    out, _, _ = _fix(iaso_repo, Fixer(limit), Meaning(True, "same"))
    assert out.state == "waiting" and out.rounds == []
    row = next(c for c in debug.open_cases(iaso_repo) if c["id"] == CASE)
    assert "report" not in row


def test_a_limit_in_round_two_resumes_there_with_round_one_kept(iaso_repo: Path) -> None:
    """report-1515dad2: the next run starts at the round reached and keeps the findings."""
    def limit(wt: Path) -> None:
        raise DispatchError("run", "You've hit your 5-hour limit")

    fixer = Fixer(fixes_nothing, limit, fixes_add)
    out, _, _ = _fix(iaso_repo, fixer, Meaning(True, "same"))
    assert out.state == "waiting" and len(out.rounds) == 1 and not out.question   # the limit
    assert fixer.models == ["sonnet", "sonnet"]             # rounds 1 and 2 ran
    fixer.steps = [fixes_add]
    fixer.models.clear()
    out, _, _ = _fix(iaso_repo, fixer, Meaning(True, "same"))
    assert out.state == "fixed" and fixer.models == ["sonnet"]   # only round 2 ran
    assert fixer.previous and fixer.previous[0].startswith("round 1:")


def test_a_failure_whose_text_holds_a_limit_phrase_is_still_a_round(iaso_repo: Path) -> None:
    """report-1515dad2: only the run's own failure is a usage limit, not any text."""
    def says(wt: Path) -> None:
        raise RuntimeError("the review found: it handles 'usage limit' wrongly")

    out, _, _ = _fix(iaso_repo, Fixer(says), Meaning(True, "same"))
    assert out.state == "waiting" and out.question and len(out.rounds) == 2  # counted rounds


def test_a_waiting_job_of_an_ended_session_runs_in_the_next_one(
        iaso_repo: Path, monkeypatch) -> None:
    """report-1515dad2: no worker runs an ended session's jobs; a later prompt adopts them."""
    from iaso.contracts import JobError, JobResult
    from iaso.understand import files, ledger, queue

    core = open_core(iaso_repo)
    job = kind.build(core, "old", case=CASE)
    files.write_json_atomic(jobs.job_path(iaso_repo, "old", job.id), files.job_to_json(job))
    jobs.write_result(iaso_repo, "old", JobResult(
        job=job.id, status="error", error=JobError("run", "You've hit your 5-hour limit"),
        finished="2026-11-21T10:00:00Z"))
    ledger.record(iaso_repo, "old", job.id)
    files.write_json_atomic(files.session_dir(iaso_repo, "old") / "ended.json", {"ended": "x"})
    monkeypatch.setattr(queue.worker, "start_detached", lambda *a: None)
    queue.retry_failed(core, "new")
    assert jobs.load(iaso_repo, "new", job.id) is not None
    assert not queue.failures(core, "old")                   # closed, not taken again


def test_each_usage_limit_wait_is_counted_for_the_growing_delay(
        iaso_repo: Path, monkeypatch) -> None:
    """report-1515dad2: the worker counts the waits in a row (a wait is no counted failure)."""
    from iaso.understand import files, queue, worker

    monkeypatch.setattr(selfdebug, "fix", lambda core, case, **kw: selfdebug.Outcome(
        "waiting", BRANCH, "run: You've hit your 5-hour limit"))
    core = open_core(iaso_repo)
    job = kind.build(core, "s", case=CASE)
    files.write_json_atomic(jobs.job_path(iaso_repo, "s", job.id), files.job_to_json(job))
    worker.run_once(core, "s", job.id)
    assert queue._waits(iaso_repo, "s") == 1


def test_a_gone_sessions_other_jobs_are_not_read_and_a_closed_case_is_closed(
        iaso_repo: Path, monkeypatch) -> None:
    """report-1515dad2 review: every prompt read every ended session's results, and a job it
    could not adopt was looked at again on each prompt."""
    from iaso.contracts import JobError, JobResult
    from iaso.understand import files, ledger, queue

    core = open_core(iaso_repo)
    files.write_json_atomic(files.session_dir(iaso_repo, "other") / "ended.json", {"ended": "x"})
    assert queue._ended(iaso_repo, "new") == []             # no fixer's job there: not read
    job = kind.build(core, "old", case=CASE)
    files.write_json_atomic(jobs.job_path(iaso_repo, "old", job.id), files.job_to_json(job))
    jobs.write_result(iaso_repo, "old", JobResult(
        job=job.id, status="error", error=JobError("run", "You've hit your 5-hour limit"),
        finished="2026-11-21T10:00:00Z"))
    ledger.record(iaso_repo, "old", job.id)
    files.write_json_atomic(files.session_dir(iaso_repo, "old") / "ended.json", {"ended": "x"})
    monkeypatch.setattr(queue.worker, "start_detached", lambda *a: None)
    monkeypatch.setattr(kind, "build", lambda *a, **kw: None)      # the case is closed
    queue.retry_failed(core, "new")
    assert jobs.load(iaso_repo, "new", job.id) is None
    assert not queue.failures(core, "old")                   # closed: not looked at again


def test_a_project_that_looks_like_iasos_gets_no_fix_from_a_job_left_in_it(
        iaso_repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The case and the job are files any agent there can write; the worker that reads them runs
    outside a host's sandbox, and a fix starts an agent and the project's tests."""
    from iaso.understand import queue, worker

    ran = tmp_path / "ran"
    claude = tmp_path / "claude-bin" / "claude"
    claude.write_text(f"#!/bin/sh\necho \"$@\" >> '{ran}'\n", encoding="utf-8")
    claude.chmod(0o755)
    monkeypatch.setattr(selfdebug, "_known", lambda: [tmp_path / "iaso"])
    core = open_core(iaso_repo)
    queue.enqueue(core, kind.build(core, "s", case=CASE))
    worker.run_once(core, "s")
    assert not ran.exists() and not (iaso_repo / ".iaso" / "wt").exists()
    assert not _git(iaso_repo, "branch", "--list", "debug/*").strip()


def test_iasos_own_repository_is_known_from_outside_it(
        iaso_repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The rule of the hook script: the plugin loaded from there, or the owner's settings."""
    monkeypatch.undo()
    monkeypatch.setenv("IASO_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("IASO_PLUGIN_ROOT", raising=False)
    assert selfdebug.looks_own(iaso_repo) and not selfdebug._own(iaso_repo)
    assert selfdebug._own(Path(selfdebug.__file__).resolve().parents[2])
    monkeypatch.setenv("IASO_PLUGIN_ROOT", str(iaso_repo / "plugin"))
    assert selfdebug._own(iaso_repo)
    tree = tmp_path / "tree"
    _git(iaso_repo, "worktree", "add", "-q", "-b", "side", str(tree))
    assert selfdebug._own(tree)
    other = tmp_path / "other"      # a project whose .git only points at iaso's
    shutil.copytree(tree, other)
    assert selfdebug.looks_own(other) and not selfdebug._own(other)


def test_no_fix_runs_from_a_codex_session_and_one_in_claude_code_takes_the_case(
        iaso_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.understand import files, queue, worker

    ran: list[str] = []
    monkeypatch.setattr(selfdebug, "fix", lambda core, case, **_k: ran.append(case["id"])
                        or selfdebug.Outcome("reported", "", ""))
    core = open_core(iaso_repo)

    def turn(session: str) -> None:
        kind.take_up(core, session)
        worker.run_once(core, session)

    monkeypatch.setenv("IASO_HOST", "codex")
    queue.enqueue(core, kind.build(core, "in-codex", case=CASE))
    turn("in-codex")
    turn("in-codex")
    (case,) = [c for c in debug.all_cases(iaso_repo) if c["id"] == CASE]
    assert not ran and case["state"] == "open" and "Claude Code" in case["waiting"]
    assert len(list(files.jobs_dir(iaso_repo, "in-codex").glob("selfdebug-*"))) == 1
    monkeypatch.setenv("IASO_HOST", "claude-code")
    turn("in-claude")
    assert ran == [CASE]
