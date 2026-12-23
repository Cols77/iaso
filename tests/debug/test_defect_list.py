"""SR-658: the cases of every work copy are one list, and none is lost with its copy."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from mergedriver.mdhelpers import run_git

from iaso import debug, selfdebug, workcopy
from iaso.api import open_core


@pytest.fixture
def copies(repo: Path) -> list[Path]:
    """The main checkout and two work copies of it."""
    return [repo, *(workcopy.make(repo, "intent", n, {}) for n in ("a", "b"))]


def _file(root: Path, case_id: str, **row) -> None:
    folder = debug._folder(root)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{case_id}.json").write_text(json.dumps(
        {"id": case_id, "kind": "job-failed", "target": "t", "detail": case_id,
         "state": "open", "opened": 1.0, **row}), "utf-8")


def test_a_new_case_is_written_in_the_main_checkout_from_any_copy(copies) -> None:
    main, a, _ = copies
    debug.open_case(a, id="hook-1", kind="job-failed", target="t", detail="boom", session="s")
    assert [c["id"] for c in debug.cases_in(main)] == ["hook-1"] and debug.cases_in(a) == []


def test_ex1_the_cases_of_three_checkouts_are_each_listed_once_from_any(copies) -> None:
    main, a, b = copies
    for root, case_id in ((main, "in-main"), (a, "in-a"), (b, "in-b"), (b, "twice")):
        _file(root, case_id)
    _file(main, "twice", detail="the main one")
    for root in copies:
        rows = {c["id"]: c for c in debug.all_cases(root)}
        assert sorted(rows) == ["in-a", "in-b", "in-main", "twice"]
        assert rows["twice"]["detail"] == "the main one"
    debug._update(main, ["in-b"], stage="held")     # written where the file is, no second copy
    assert debug.cases_in(b)[0]["stage"] == "held"
    assert "in-b" not in [c["id"] for c in debug.cases_in(main)]


def test_ex7_a_case_outlives_the_copy_it_was_filed_in(copies) -> None:
    main, a, _ = copies
    _file(a, "old-one")
    from iaso.boundary import landing

    landing.carry_local_entries(main, a)    # what the sweep does before it removes a copy
    run_git(main, "worktree", "remove", "--force", str(a))
    assert [c["id"] for c in debug.all_cases(main)] == ["old-one"]


def test_a_case_another_live_worker_is_fixing_is_not_fixed_twice(copies, monkeypatch) -> None:
    main, a, _ = copies
    monkeypatch.setattr(selfdebug, "_own", lambda _root: True)
    _file(main, "busy", stage="fix", round=1, pid=os.getppid())
    out = selfdebug.fix(open_core(a), debug.all_cases(a)[0], fixer=lambda **_: 1 / 0)
    assert out.state == "refused" and "another worker" in out.detail
