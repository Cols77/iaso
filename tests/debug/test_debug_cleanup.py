"""INT-157: open cases sharing a symptom are linked to the oldest at a landing, none closed
(SR-518), plain iaso debug lists the cases fast and runs nothing (SR-519 EX-6), and iaso debug
done --reason closes a stale or duplicate case without counting it proven (SR-520). Git is real;
models are absent."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import pytest
from boundary.test_landing import docs, land_branch

from iaso import debug, links
from iaso.boundary import landing
from iaso.verify import runner, testmap

JOB = "the judge job failed three times in a row"
REASON = "fixed in main by another branch"


def put_case(root: Path, case_id: str, age: int, **row: str) -> None:
    """A case written as older code wrote it (no merge on write); ``age`` orders them."""
    debug._write_case(root, {"id": case_id, "state": "open", **row})
    stamp = 1_700_000_000 + age
    os.utime(debug._case_path(root, case_id), (stamp, stamp))


def rows(root: Path) -> dict[str, dict]:
    return {r["id"]: r for r in debug.all_cases(root)}


def landing_runs(root: Path) -> None:
    sha, before = land_branch(root, lambda r: docs(r, "x.md"))
    landing.land(root, sha, before)


@pytest.mark.sr("SR-518")
def test_sr518_ex1_24_failed_judge_jobs_link_to_the_oldest_open_case(repo: Path) -> None:
    ids = [f"job-failed-{chr(97 + n // 10)}{chr(97 + n % 10)}" for n in range(24)]
    for n, case_id in enumerate(ids):      # each with its own job id, filed before the rule
        put_case(repo, case_id, n, kind="job-failed", target=f"judge-{case_id[-2:]}", detail=JOB,
                 symptom=debug._same(f"job-failed:judge-{case_id[-2:]}:{JOB}"))
    landing_runs(repo)
    found = rows(repo)
    assert all(r["state"] == "open" for r in found.values())      # nothing is closed
    assert sorted(found[ids[0]]["duplicates"]) == sorted(ids[1:])
    assert all(found[i]["duplicate_of"] == ids[0] for i in ids[1:])
    assert "duplicate_of" not in found[ids[0]]


@pytest.mark.sr("SR-518")
def test_sr518_ex2_two_open_cases_with_different_symptoms_both_stay_open(repo: Path) -> None:
    put_case(repo, "hook-a", 1, kind="hook-error", target="stop", detail="the stop hook broke")
    put_case(repo, "hook-b", 2, kind="hook-error", target="prompt", detail="a file is missing")
    landing_runs(repo)
    assert {i for i, r in rows(repo).items() if r["state"] == "open"} == {"hook-a", "hook-b"}


@pytest.mark.sr("SR-518")
def test_sr518_ex3_a_resolved_case_is_never_merged(repo: Path) -> None:
    put_case(repo, "job-old", 1, kind="job-failed", target="judge-a", detail=JOB)
    debug._update(repo, ["job-old"], state="resolved", proven="2026-12-01")
    put_case(repo, "job-new", 2, kind="job-failed", target="judge-b", detail=JOB)
    landing_runs(repo)
    found = rows(repo)
    assert found["job-old"]["state"] == "resolved" and "closed" not in found["job-old"]
    assert found["job-new"]["state"] == "open" and "duplicate_of" not in found["job-new"]


@pytest.mark.sr("SR-519")
def test_sr519_ex6_plain_debug_lists_hundreds_of_cases_in_seconds_and_runs_nothing(
        repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    for n in range(300):      # ids hold no word "200" or "100" of their own
        put_case(repo, f"c{n:03d}x", n, kind="report", target="flagged", detail=f"defect {n}")
    debug._update(repo, [f"c{n:03d}x" for n in range(200, 300)], state="resolved",
                  proven="2026-12-01")

    def ran(*a: object, **k: object) -> None:
        raise AssertionError("plain iaso debug ran a rerun, a test, the test map or a model")

    for where, name in ((debug, "_pass"), (debug, "on_branch"), (debug, "_elsewhere"),
                        (links, "repin_after_tests"), (testmap, "build_map"),
                        (runner, "run_pytest")):
        monkeypatch.setattr(where, name, ran)
    start = time.monotonic()
    debug.run("debug", ["--root", str(repo)])
    assert time.monotonic() - start < 5
    out = capsys.readouterr().out
    assert "c000x" in out and "c299x" in out
    assert re.search(r"\b200\b[^\n]*open|open[^\n]*\b200\b", out)
    assert re.search(r"\b100\b[^\n]*resolved|resolved[^\n]*\b100\b", out)


def close_as_stale(root: Path) -> dict:
    debug.open_case(root, id="report-x", kind="report", target="flagged",
                    detail="the merge check said nothing", session="s1")
    debug.run("debug", ["--root", str(root), "done", "report-x", "--reason", REASON])
    return rows(root)["report-x"]


@pytest.mark.sr("SR-520")
def test_sr520_ex1_done_with_a_reason_closes_the_case_listed_with_it_never_proven(
        repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    row = close_as_stale(repo)
    assert debug.state(row) == "closed" and row.get("closed") == REASON      # SR-657
    assert "proven" not in row
    assert not any(key.startswith("proven:") for key, _ in debug.lines(repo, "s1"))
    capsys.readouterr()
    debug.run("debug", ["--root", str(repo)])
    (listed,) = [ln for ln in capsys.readouterr().out.splitlines() if "report-x" in ln]
    assert "closed" in listed and REASON in listed


@pytest.mark.sr("SR-520")
def test_sr520_ex2_a_closed_case_seen_again_reopens_with_its_history(repo: Path) -> None:
    close_as_stale(repo)
    debug.open_case(repo, id="report-x", kind="report", target="flagged",
                    detail="the merge check said nothing", session="s2")
    row = rows(repo)["report-x"]
    assert row["state"] == "open" and REASON in json.dumps(row.get("history", []))


@pytest.mark.sr("SR-520")
def test_sr520_a_case_with_a_running_fixer_is_not_closed(
        repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    put_case(repo, "busy", 1, kind="report", target="flagged", detail="a fault")
    debug._update(repo, ["busy"], stage="fix", pid=os.getpid())
    debug.run("debug", ["--root", str(repo), "done", "busy", "--reason", REASON])
    assert rows(repo)["busy"]["state"] == "open"
    assert "fixer is running" in capsys.readouterr().out


@pytest.mark.sr("SR-518")
def test_sr518_the_stored_opening_time_decides_the_oldest_not_the_file_time(repo: Path) -> None:
    for case_id, opened in (("early", 100.0), ("late", 200.0)):
        put_case(repo, case_id, 1, kind="hook-error", target="stop", detail="the same break",
                 opened=opened)
    os.utime(debug._case_path(repo, "early"), (1_800_000_000, 1_800_000_000))   # touched last
    debug.merge_duplicates(repo)
    found = rows(repo)
    assert found["late"]["duplicate_of"] == "early" and "duplicate_of" not in found["early"]
