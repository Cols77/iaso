"""report-64e2cb0f: status, drift, review and explain say only what they read.

- A checkout holding no record (every record stashed away) is not "aligned" with "drift: none".
- A record file the index cannot read is named as unreadable, not left out of every count.
- ``iaso review`` and ``iaso explain`` end on the same line naming the checkout they read.
- A job of one kind that fails again is the debug case already open, not one more idle loop.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso import cli, debug
from iaso.api import open_core
from iaso.commands import NO_RECORDS
from iaso.hosts.claude_code.snapshot import build_snapshot
from iaso.present.render import card_state, status_card

SR1 = """---
id: SR-001
title: add returns the sum of two numbers
statement: app.calc.add(a, b) returns a + b for integers.
examples:
- id: EX-1
  given: a = 1 and b = 2
  when: add(a, b) is called
  then: it returns 3
---
"""
FAILED = "judge failed three times in a row, each retry with a larger budget"


def _out(capsys, *argv: str) -> tuple[int, str]:
    capsys.readouterr()
    code = cli.main(list(argv))
    return code, capsys.readouterr().out


def test_no_records_is_not_aligned(repo: Path, capsys) -> None:
    """Item 3: after ``git stash -u`` took every record, nothing was checked."""
    snapshot = build_snapshot(open_core(repo))
    assert snapshot.records == 0   # the card keeps SR-263's states; its count says it
    code, out = _out(capsys, "status", "--root", str(repo))
    assert code == 0 and NO_RECORDS in out.splitlines()
    code, out = _out(capsys, "drift", "--root", str(repo))
    assert out.splitlines()[0] == f"drift: {NO_RECORDS}"
    code, out = _out(capsys, "review", "--root", str(repo))
    drift = out[out.index("3. drift:"):out.index("4. alignment")]
    assert NO_RECORDS in drift and "  none" not in drift.splitlines()


def test_the_card_keeps_sr263s_five_states() -> None:
    """SR-263 names five states: an unreadable record file is drift, never aligned."""
    old = {"requirements_total": 1, "requirements_confirmed": 1, "tests": "ok"}
    assert card_state(old) == "aligned"
    assert card_state({**old, "records": 3}) == "aligned"
    assert card_state({**old, "records": 3, "unreadable": 1}) == "drift"


def test_a_garbage_record_is_named_unreadable(repo: Path, write_record, capsys) -> None:
    """Item 3: a garbage DEC-001 is unreadable, in status, drift, review and the card."""
    write_record(repo, SR1)
    garbage = repo / ".iaso" / "decisions" / "DEC-001.md"
    garbage.parent.mkdir(parents=True, exist_ok=True)
    garbage.write_text("not a record any more\n", encoding="utf-8")
    snapshot = build_snapshot(open_core(repo))
    assert snapshot.unreadable == 1 and snapshot.state == "drift"
    assert "1 record file unreadable" in status_card(snapshot)
    code, out = _out(capsys, "status", "--root", str(repo))
    assert "unreadable record file, counted nowhere above: .iaso/decisions/DEC-001.md" in out
    assert NO_RECORDS not in out
    code, out = _out(capsys, "drift", "--root", str(repo))
    assert code == 1 and "unreadable record file: .iaso/decisions/DEC-001.md" in out
    assert "drift: none" not in out
    code, out = _out(capsys, "review", "--root", str(repo))
    assert "  unreadable record file: .iaso/decisions/DEC-001.md" in out


def test_review_and_explain_name_the_checkout_they_read(repo: Path, write_record,
                                                        capsys) -> None:
    """Item 2: both end on the same line, the folder and the branch read."""
    write_record(repo, SR1)

    def named(out: str) -> list[str]:
        return [line for line in out.splitlines() if line.startswith("read from the checkout")]

    code, out = _out(capsys, "review", "--root", str(repo))
    reviewed = named(out)
    code, out = _out(capsys, "explain", "--root", str(repo), "SR-001")
    assert code == 0 and len(reviewed) == 1 and named(out) == reviewed
    assert reviewed[0].startswith("read from the checkout at ")
    assert reviewed[0].endswith(f"{repo.name}, branch main")


def test_a_job_kind_failing_again_is_the_case_already_open(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Item 4: each failed job has its own id; the failure is one case and one loop."""
    monkeypatch.setattr("iaso.debug._queue_fix", lambda *a: None)
    first = debug.open_case(tmp_path, id="job-a1fc", kind="job-failed", target="a1fc",
                            detail=FAILED, session="s1")
    again = debug.open_case(tmp_path, id="job-b2ed", kind="job-failed", target="b2ed",
                            detail=FAILED, session="s2")
    assert first == again == "job-a1fc"
    assert [c["id"] for c in debug.all_cases(tmp_path)] == ["job-a1fc"]
    other = debug.open_case(tmp_path, id="job-c3", kind="job-failed", target="c3",
                            detail=FAILED.replace("judge", "evaluate"), session="s2")
    assert other == "job-c3"      # another kind of job: its own case


def test_cases_of_one_failure_opened_before_are_one_idle_loop(tmp_path: Path) -> None:
    """Item 4: the duplicates sessions already left count once in the loop list."""
    for job in ("a1fc", "b2ed", "c3aa"):
        debug._write_case(tmp_path, {
            "id": f"job-{job}", "kind": "job-failed", "target": job, "detail": FAILED,
            "state": "open", "symptom": debug._same(f"job-failed:{job}:{FAILED}")})
    debug._write_case(tmp_path, {"id": "hook-stop-1", "kind": "hook-error", "target": "stop",
                                 "detail": "ValueError: the list is empty", "state": "open"})
    rows = debug.loop_rows(tmp_path)
    assert sorted(r["id"] for r in rows) == ["hook-stop-1", "job-a1fc"]
    merged = next(r for r in rows if r["id"] == "job-a1fc")
    assert merged["progress"] == "open, fix not started (3 cases of the same failure)"
    assert "same" not in merged and not merged["live"]
