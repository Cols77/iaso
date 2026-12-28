"""report 2026-12-28: a work copy leaves the log's files out (SR-400), and the reader took what is
not on disk for never logged: every confirmed record read as proposed there, to the judge too."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso import approvals, log, workcopy
from iaso.api import open_core
from logs.gitrepo import commit_all, run_git

pytestmark = pytest.mark.sr("SR-400")

SR = ("---\nid: SR-00{n}\ntitle: Requirement {n}\nstatement: s{n}\nexamples:\n"
      "  - {{id: EX-1, given: g, when: w, then: t}}\n---\n")


@pytest.fixture
def world(repo: Path) -> tuple[Path, Path]:
    """A project with two confirmed requirements, one approval archived, and a work copy."""
    for n in (1, 2, 3):
        (repo / f".iaso/requirements/SR-00{n}.md").write_text(SR.format(n=n), encoding="utf-8")
    approvals.approve(open_core(repo), ["SR-001"])
    log.archive(open_core(repo).paths, [e.name for e in open_core(repo).log_read(
        "events", ["approval"])])
    approvals.approve(open_core(repo), ["SR-002"])
    open_core(repo).log_append("events", "judgment", {"telemetry": "stays out"})
    run_git(repo, "add", "-A", "-f", ".iaso/log")
    commit_all(repo, "records")
    copy = workcopy.make(repo, "fix", "x", {"session": "s"}, free_gb=100)
    assert not (copy / ".iaso/log/approval").exists()
    return repo, copy


def states(root: Path) -> dict[str, str]:
    return {i: s.confirmation for i, s in open_core(root).status().items()}


def names(root: Path, kind: str) -> list[str]:
    """What each way of reading the log finds of ``kind``; they agree."""
    core = open_core(root)
    found = [e.name for e in core.log_read("events", [kind])]
    assert [e.name for e in open_core(root).events_of([kind])] == found
    last = log.last_of(core.paths, "events", [kind], lambda e: True)
    assert (last.name if last else None) == (found[-1] if found else None)
    return found


def test_a_copy_without_the_log_sees_the_records_main_confirmed(
        world: tuple[Path, Path]) -> None:
    main, copy = world
    assert states(copy) == states(main) == {
        "SR-001": "confirmed", "SR-002": "confirmed", "SR-003": "proposed"}
    assert names(copy, "approval") == names(main, "approval")
    assert names(copy, "judgment") == []                 # telemetry: most of the log, no use here
    assert not (copy / ".iaso/log/approval").exists()    # SR-400 EX-1: still left out
    assert run_git(copy, "status", "--porcelain").stdout == ""


def test_what_the_copy_logs_is_read_beside_what_was_left_out(world: tuple[Path, Path]) -> None:
    _main, copy = world
    before = names(copy, "approval")
    approvals.approve(open_core(copy), ["SR-003"])
    assert set(states(copy).values()) == {"confirmed"}
    run_git(copy, "add", "--sparse", "-A", ".iaso")
    run_git(copy, "commit", "-q", "--no-verify", "-m", "approved here")
    assert set(states(copy).values()) == {"confirmed"}
    assert len(names(copy, "approval")) == len(before) + 1


def test_what_the_branch_drops_or_takes_in_is_seen_at_the_next_read(
        world: tuple[Path, Path]) -> None:
    main, copy = world
    approvals.approve(open_core(main), ["SR-003"])
    assert log.archive(open_core(main).paths, [e.name for e in open_core(main).log_read(
        "events", ["approval"]) if ":" not in e.name][:1])   # the same archive, a line longer
    commit_all(main, "one more")
    assert states(copy)["SR-003"] == "proposed"          # not in this branch yet
    run_git(copy, "merge", "-q", "main")
    assert set(states(copy).values()) == {"confirmed"}
    assert sorted(names(copy, "approval")) == sorted(names(main, "approval"))
    run_git(copy, "reset", "-q", "--hard", "HEAD~1")
    assert states(copy)["SR-003"] == "proposed"


def test_a_message_comes_before_what_rests_on_it_in_the_same_second(
        world: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """The message stays in main (DEC-116), the approval citing it is committed: the copy joins
    the two by time, to the second."""
    main, copy = world
    monkeypatch.setattr(log.time, "time", lambda: 1_800_000_000.5)
    open_core(main).log_append("events", "prompt", {"text": "yes"})
    monkeypatch.setattr(log.time, "time", lambda: 1_800_000_000.6)
    approvals.approve(open_core(main), ["SR-003"])
    commit_all(main, "approved")
    run_git(copy, "merge", "-q", "main")
    for read in (open_core(copy).events(), open_core(copy).events_of(["prompt", "approval"])):
        late = [e.kind for e in read if e.at == "2027-01-15T08:00:00Z"
                and e.kind in ("prompt", "approval")]
        assert late == ["prompt", "approval"]


def test_an_entry_left_out_still_keeps_its_place_before_the_one_that_follows_it(
        world: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """After the clock was set back only the chain tells the order, and only an entry found
    genuine counts there (SR-539): one the copy leaves out is read to tell, and never missing."""
    main, copy = world
    for at in (1_900_000_000.0, 1_800_000_000.0):
        monkeypatch.setattr(log.time, "time", lambda at=at: at)
        open_core(main).log_append("events", "calibration", {"at": at})
    commit_all(main, "a clock set back")
    run_git(copy, "merge", "-q", "main")
    for root in (main, copy):
        core = open_core(root)
        order = [n for n, kind, _ in log.chain_order(core.paths, "events")
                 if kind == "calibration"]
        assert [n[:23] for n in order] == ["calibration/20300317T17", "calibration/20270115T08"]
        assert [e.name for e in core.events() if e.kind == "calibration"] == order
