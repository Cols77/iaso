"""SR-500: every path outside a normal session has its guard table, in its own requirement: for
each of the six guards, kept, replaced by what, or dropped and why (with the owner's yes). The
audit reads this repository's own records."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso.api import open_core

pytestmark = pytest.mark.sr("SR-500")
ROOT = Path(__file__).resolve().parents[2]
PATHS = ["self-fix", "landing-job", "intent-build", "land-workflow", "codex-host",
         "hermes-host", "evaluator"]


def test_the_audit_lists_every_path_outside_a_normal_session_self_fix_first() -> None:
    from iaso import guards

    assert list(guards.OUTSIDE_PATHS) == PATHS          # one requirement id each, self-fix first
    assert all(sr.startswith("SR-") for sr in guards.OUTSIDE_PATHS.values())


@pytest.mark.parametrize("path", PATHS)
def test_ex1_each_path_states_each_guard_kept_replaced_or_dropped(path: str) -> None:
    from iaso import guards

    record = open_core(ROOT).index()[guards.OUTSIDE_PATHS[path]]
    table = guards.table(record)
    assert list(table) == list(guards.NORMAL_GUARDS)    # no guard unsaid
    for guard, (state, detail) in table.items():
        assert state in ("kept", "replaced", "dropped"), (path, guard)
        assert state == "kept" or detail.strip(), (path, guard)   # by what, or why


@pytest.mark.parametrize("path", PATHS)
def test_ex2_a_dropped_guard_carries_the_owners_yes(path: str) -> None:
    from iaso import guards

    core = open_core(ROOT)
    for guard, (state, _) in guards.table(core.index()[guards.OUTSIDE_PATHS[path]]).items():
        if state == "dropped":
            assert guards.owner_yes(core, path, guard), f"{path} drops {guard} without a yes"


def test_ex3_a_path_that_only_changes_records_still_needs_its_table() -> None:
    from iaso import guards

    assert guards.needs_table("changes records only through an existing command")
    assert guards.needs_table("an improvement to the debug command that commits a fix")
