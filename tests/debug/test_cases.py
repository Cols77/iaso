"""SR-519: every iaso failure leaves one debug case the moment it happens; ``iaso debug``
lists them beside the stale links, reruns each once and counts them. Models are stubbed."""

from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from core.stale_asked import asked

from iaso import debug, stale
from iaso.api import open_core
from iaso.contracts import Job, JobError, JobResult, Target
from iaso.hosts.claude_code import hookio
from iaso.links import CHANGED, NO_MODEL, AfterTests
from iaso.understand import worker

pytestmark = pytest.mark.sr("SR-519")

SR1 = """---
id: SR-001
title: Adds numbers
feature: FEAT-001
statement: add returns the sum{suffix}.
---
"""
LINK = "DEC-001#0"


@pytest.fixture
def stale_link(repo: Path, write_record) -> Path:
    """A decision pinned to SR-001, which was reworded since (the link is stale)."""
    write_record(repo, SR1.format(suffix=""))
    write_record(repo, "---\nid: DEC-001\ntitle: Round?\nquestion: Round?\nchosen: No\n"
                       "alternatives:\n- Yes\n---\n")
    open_core(repo).add_link("DEC-001", "decides", Target(record="SR-001"))
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-q", "-m", "setup"], cwd=repo, check=True,
                   capture_output=True)
    write_record(repo, SR1.format(suffix=" of two numbers"))
    return repo


def _repin(monkeypatch, step: AfterTests) -> list[str]:
    calls: list[str] = []

    def fake(core, record, **kw):
        calls.append(record)
        return step

    monkeypatch.setattr("iaso.links.repin_after_tests", fake)
    return calls


def _rows(repo: Path) -> dict[str, dict]:
    return {r["id"]: r for r in debug.all_cases(repo)}


def test_ex1_a_hook_error_is_one_case_and_the_turn_goes_on(repo: Path) -> None:
    def boom(ctx):
        raise RuntimeError("the hook broke")

    out = io.StringIO()
    for _ in range(2):  # the same error twice is still one case
        code = hookio.run_hook("stop", boom, stdin=io.StringIO(json.dumps({"cwd": str(repo)})),
                               stdout=out, root=repo)
        assert code == 0
    (row,) = debug.open_cases(repo)
    assert row["kind"] == "hook-error" and row["target"] == "stop"
    assert "the hook broke" in row["detail"] and "RuntimeError" in row["log"]
    assert row["state"] == "open" and "debug" not in out.getvalue()


def test_ex2_a_refused_link_is_one_case_naming_it_and_asks_nothing(
        stale_link: Path, monkeypatch) -> None:
    core = open_core(stale_link)
    _repin(monkeypatch, AfterTests(refused=[(LINK, "the meaning changed: rounded"),
                                            ("DEC-002#0", NO_MODEL)]))
    said = stale.settle_drift(core, "s1", [SimpleNamespace(record="SR-001")])
    (row,) = debug.open_cases(stale_link)
    assert row["kind"] == "stale-refused" and row["target"] == LINK
    assert "rounded" in row["detail"] and said == []  # no model: held, no case (SR-220 EX-5)
    assert asked(stale_link, "s1") == []


def test_ex2_a_judged_meaning_change_goes_to_the_owner_not_to_a_debug_case(
        stale_link: Path, monkeypatch) -> None:
    """The step handled the link (SR-300 EX-3: one owner question); that is no iaso failure,
    so no debug case is opened for iaso to fix (case DEC-262#0)."""
    from iaso.understand import judge as judge_mod
    from iaso.understand import repin as meaning_check

    class Changed:
        def same_meaning(self, **shown):
            return meaning_check.Meaning(False, "the line now carries no count")

    monkeypatch.setattr(meaning_check, "open_judge", lambda core: Changed())
    monkeypatch.setattr(meaning_check, "open_decider_tier", lambda core: None)
    core = open_core(stale_link)
    stale.settle_drift(core, "s1", [SimpleNamespace(record="DEC-001")])
    asked = judge_mod._logged_questions(stale_link, "s1")   # SR-609: whole, from the store
    assert [q["job"] for q in asked] == [f"debug:{LINK}"]
    assert debug.open_cases(stale_link) == []


@pytest.mark.sr("SR-300")
def test_a_changed_meaning_is_the_sessions_to_settle_no_case_no_question(
        stale_link: Path, monkeypatch) -> None:
    """DEC-668: the turn that made the link stale settles it: the debug workflow gets no
    case for it and no question is filed for the owner."""
    why = f"{CHANGED.format(reason='rounded')}; yours to settle"
    calls = _repin(monkeypatch, AfterTests(refused=[(LINK, why)]))
    stale.settle_drift(open_core(stale_link), "s1", [SimpleNamespace(record="SR-001")])
    assert calls == ["SR-001"]
    assert debug.open_cases(stale_link) == [] and asked(stale_link, "s1") == []


@pytest.mark.sr("SR-300")
def test_a_changed_link_beside_one_that_waits_for_the_judge_still_holds(
        stale_link: Path, monkeypatch) -> None:
    """Only the link without a verdict waits (SR-245); the changed one holds the turn, so the
    session settles it and it needs no case (DEC-668)."""
    _repin(monkeypatch, AfterTests(refused=[(LINK, CHANGED.format(reason="rounded")),
                                            ("SR-001#1", NO_MODEL)], unreachable="no model"))
    waiting: set[str] = set()
    stale.settle_drift(open_core(stale_link), "s1", [SimpleNamespace(record="SR-001")], waiting)
    assert waiting == {"SR-001#1"} and debug.open_cases(stale_link) == []


@pytest.mark.sr("SR-519")
def test_ex3_each_case_is_rerun_once_and_listed_with_the_counts(
        stale_link: Path, monkeypatch, capsys) -> None:
    debug.open_case(stale_link, id=LINK, kind="stale-refused", target=LINK, detail="refused")
    debug.open_case(stale_link, id="hook-x", kind="hook-error", target="stop", detail="boom")
    debug.open_case(stale_link, id="job-j", kind="job-failed", target="j", detail="read failed")
    calls = _repin(monkeypatch, AfterTests(refused=[(LINK, "still refused")]))
    assert debug.run("debug", ["--root", str(stale_link), "run"]) == 1
    out = capsys.readouterr().out
    assert calls == ["DEC-001"] and "3 cases, 0 resolved, 3 still" in out
    assert f"{LINK}: open: still refused" in out
    assert "hook-x: open: boom" in out and "job-j: open: read failed" in out


@pytest.mark.sr("SR-519")
def test_ex4_a_case_whose_rerun_passes_is_resolved_and_counted_next_time(
        stale_link: Path, monkeypatch, capsys) -> None:
    debug.open_case(stale_link, id=LINK, kind="stale-refused", target=LINK, detail="refused")
    _repin(monkeypatch, AfterTests(changes=[{"link": LINK, "tier": "tests pass"}]))
    assert debug.run("debug", ["--root", str(stale_link), "run"]) == 0
    assert _rows(stale_link)[LINK]["state"] == "resolved" and debug.open_cases(stale_link) == []
    capsys.readouterr()
    debug.run("debug", ["--root", str(stale_link)])       # the plain listing counts it
    assert "1 resolved" in capsys.readouterr().out
    debug.open_case(stale_link, id="hook-x", kind="hook-error", target="stop", detail="boom")
    debug.run("debug", ["--root", str(stale_link), "done", "hook-x"])
    assert debug.open_cases(stale_link) == []


def test_ex5_the_third_failure_in_a_row_is_one_case(repo: Path) -> None:
    run = worker._Pass(open_core(repo), "s1", "tok")
    job = Job(id="read-0123", kind="read", session="s1")
    bad = JobResult(job=job.id, status="error", error=JobError(step="dispatch", message="x"))
    for _ in range(2):
        run._count(job, bad)
    assert debug.open_cases(repo) == []
    run._count(job, bad)
    run._count(job, bad)
    (row,) = debug.open_cases(repo)
    assert row["kind"] == "job-failed" and row["target"] == "read-0123"
    assert "dispatch" in row["log"]


def test_ex5_the_case_of_a_failed_job_says_what_went_wrong(repo: Path, monkeypatch) -> None:
    """A judge job whose inputs raise: the case names the error, not only the step, since the
    fixer gets the case's log and not the session's result files."""
    from iaso.understand import judge

    def broken(core: object, job: Job) -> None:
        raise ValueError("record SR-9 is unreadable")

    monkeypatch.setattr(judge, "recompute", broken)
    run = worker._Pass(open_core(repo), "s1", "tok")
    for n in range(3):
        run.process(Job(id=f"judge-{n}", kind="judge", session="s1"))
    (row,) = debug.open_cases(repo)
    assert json.loads(row["log"])["step"] == "inputs"
    assert json.loads(row["log"])["message"] == "ValueError: record SR-9 is unreadable"


def test_ex1_one_cause_seen_by_two_processes_is_one_case(repo: Path) -> None:
    """The same traceback with another temp file's pid is the same case (one fix, not two)."""
    for pid in ("25132", "4410"):
        debug.hook_error(repo, "stop", f'File "x.py", line 3\nPermissionError: '
                                       f"'.status.json.{pid}.tmp' -> 'status.json'")
    assert len(debug.open_cases(repo)) == 1


OPEN = "the check before building is open in session {} but the log has no record of it"
A, B = "01a2147a-ca23-7681-b7f2-d3093f01668a", "0081d97f-9a1f-40f9-9955-c2b388c26d5e"


def _opened(root: Path, detail: str, session: str) -> None:
    debug.open_case(root, id=f"validate-{debug._same(detail)}", kind="validate", target="gate",
                    detail=detail, session=session)


def test_one_failure_met_by_two_sessions_is_one_case_that_names_both(repo: Path) -> None:
    for session in (A, B, B, A):
        _opened(repo, OPEN.format(session), session)
    (case,) = debug.all_cases(repo)
    assert case["session"] == A and A in case["detail"]
    assert [(s["session"], s["ids"]) for s in case["seen"]] == [(B, [B])]
    sha = "sha256:" + "ab" * 32
    assert debug._same(f"no entry {sha}") == debug._same("no entry sha256:" + "cd" * 32)


def test_two_failures_that_differ_in_a_file_or_record_name_stay_apart(repo: Path) -> None:
    texts = ["gate.py: no record", "gates.py: no record", "INT-1 is open", "SR-1 is open",
             "case deadbeef failed", "case cafebabe failed"]
    for text in texts:
        _opened(repo, text, A)
    assert sorted(c["detail"] for c in debug.all_cases(repo)) == sorted(texts)
