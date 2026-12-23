"""SR-593: one access table names every kind of file, its owner and the stages it may be
written at; the guards decide from it and a refusal names the row. Acceptance tests of plan
item P1: they fail until ``iaso.access`` exists."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.sr("SR-593")

ROOT = Path(__file__).resolve().parents[2]


def test_ex1_build_stage_code_row_allows_a_source_file() -> None:
    from iaso import access

    got = access.decide("src/iaso/links.py", "build")
    assert got.allowed and got.row == "code"


def test_ex2_any_stage_a_command_writing_the_log_is_refused_naming_row_and_owner() -> None:
    from iaso import access

    for stage in ("clarify", "plan", "build", "done"):
        got = access.decide_command("echo x > .iaso/log/approval/a.json", stage)
        assert not got.allowed
        assert got.row == "log" and "iaso" in got.message and "log" in got.message


def test_ex3_every_tracked_path_has_an_owner() -> None:
    from iaso import access

    tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True,
                             check=True).stdout.split()
    assert tracked, "git ls-files returned nothing"
    unowned = access.unowned(tracked)
    assert unowned == [], f"no access row names: {unowned[:20]}"


def test_table_has_a_row_per_kind_with_owner_and_stages() -> None:
    from iaso import access

    names = {r.name for r in access.ROWS}
    assert {"code", "tests", "records", "plans", "log", "owner_store", "main_checkout"} <= names
    assert all(r.owner and r.stages is not None for r in access.ROWS)


def test_existing_guards_are_rows_of_the_table() -> None:
    """The guards keep their behaviour but read the table: guard.py's log refusal and the main
    checkout guard come back through access.decide with the same wording as before."""
    from iaso import access, guard

    old = guard.denied("Write", {"file_path": ".iaso/log/approval/a.json"})
    assert old
    new = access.decide(".iaso/log/approval/a.json", "build")
    assert not new.allowed and new.row == "log" and old in new.message
