# ruff: noqa: F811
"""SR-708 (INT-184): the background fixer never discards work it did not write, and leaves a
case alone while a session works in its copy. The agents are scripted; git is real."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from debug.flow import FINDS, Flow, leaves_test
from debug.test_selffix import (  # noqa: F401 - fixtures
    BRANCH,
    CASE,
    _git,
    fixes_add,
    iaso_repo,
    no_real_models,
)

from iaso import debug, selfdebug, workcopy
from iaso.api import open_core
from iaso.paths import state_dir

pytestmark = pytest.mark.sr("SR-708")
SESSION = "s1"


def _kept(repo: Path) -> list[str]:
    return _git(repo, "for-each-ref", "--format=%(refname)", selfdebug.UNDONE).split()


def _holds(repo: Path, path: str, text: str) -> bool:
    return any(path in _git(repo, "ls-tree", "-r", "--name-only", ref).split()
               and text in _git(repo, "show", f"{ref}:{path}") for ref in _kept(repo))


def _session(repo: Path) -> Path:
    home = state_dir(repo) / "session" / SESSION
    home.mkdir(parents=True, exist_ok=True)
    return home


def _takes(repo: Path) -> Path:
    """The session takes the case's copy with the one work-copy command."""
    _session(repo)
    return workcopy.make(repo, "debug", CASE, {"session": SESSION})


def _their_edits(wt: Path) -> None:
    (wt / "src" / "iaso" / "calc.py").write_text("def add(a, b):\n    return a - b  # mine\n")
    (wt / "src" / "iaso" / "mine.py").write_text("mine = 1\n")


def test_ex1_what_was_unsaved_in_the_copy_is_still_there_after_a_slip(iaso_repo: Path) -> None:
    wt = workcopy.make(iaso_repo, "debug", CASE, {"case": CASE})
    entry = state_dir(wt) / "log" / "events" / "mine.json"

    def slips(copy: Path) -> None:
        (copy / "src" / "iaso" / "mine.py").write_text("slip = 1\n")
        (copy / "src" / "iaso" / "slip.py").write_text("slip = 1\n")

    def looks(copy: Path) -> None:
        assert (copy / "src" / "iaso" / "mine.py").read_text() == "mine = 1\n"
        assert "# mine" in (copy / "src" / "iaso" / "calc.py").read_text()
        assert not (copy / "src" / "iaso" / "slip.py").exists()
        assert entry.read_text() == "{}"
        fixes_add(copy)

    flow = Flow(iaso_repo, looks)
    flow.diagnoser.effect = slips

    def found(copy: Path) -> None:      # someone's unsaved work, there when the diagnosis starts
        _their_edits(copy)
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_text("{}")

    debug._update(iaso_repo, [CASE], check={"happens": "yes", "why": "seen"})
    found(wt)
    out = flow.run(rounds=1)
    assert "diagnosis changed a file" in out.detail, out.detail
    assert _holds(iaso_repo, "src/iaso/slip.py", "slip = 1")      # taken out, and still in git
    assert _git(iaso_repo, "stash", "list") == ""


def test_ex2_what_the_check_on_main_leaves_is_kept(iaso_repo: Path) -> None:
    flow = Flow(iaso_repo, fixes_add, check=FINDS)

    def both(wt: Path) -> None:
        leaves_test(wt)
        (wt / "src" / "iaso" / "meanwhile.py").write_text("x = 1\n")

    flow.check.effect = both
    out = flow.run()
    assert out.state == "fixed", out.detail
    assert _git(flow.wt, "branch", "--show-current").strip() == BRANCH
    assert _holds(iaso_repo, "src/iaso/meanwhile.py", "x = 1")


def test_ex2_a_record_edit_put_back_is_kept(iaso_repo: Path) -> None:
    def edits(wt: Path) -> None:
        fixes_add(wt)
        path = next((wt / ".iaso" / "decisions").glob("DEC-001*.md"))
        path.write_text(path.read_text("utf-8") + "rationale: words\n", "utf-8")

    out = Flow(iaso_repo, edits).run(rounds=1)
    assert out.state == "fixed", out.detail
    name = next((iaso_repo / ".iaso" / "decisions").glob("DEC-001*.md")).name
    assert _holds(iaso_repo, f".iaso/decisions/{name}", "rationale: words")


def test_ex2_the_repin_copy_keeps_what_it_held(iaso_repo: Path) -> None:
    wt, _ = selfdebug._worktree(iaso_repo, "repin")
    _their_edits(wt)
    assert debug.on_branch(open_core(iaso_repo), lambda c: None) == (None, "")
    assert _holds(iaso_repo, "src/iaso/mine.py", "mine = 1")
    _their_edits(wt)

    def breaks(core) -> None:
        (wt / "src" / "iaso" / "half.py").write_text("half = 1\n")
        raise RuntimeError("no")

    assert "failed: no" in debug.on_branch(open_core(iaso_repo), breaks)[1]
    assert _holds(iaso_repo, "src/iaso/half.py", "half = 1")


def test_ex3_no_fixer_runs_while_a_session_has_the_copy_and_it_runs_once_that_ends(
        iaso_repo: Path) -> None:
    wt = _takes(iaso_repo)
    _their_edits(wt)
    flow = Flow(iaso_repo, fixes_add)
    out = flow.run()
    assert out.state == "waiting" and flow.ran == []
    assert "session" in debug.casestate.waits_on(flow.row) and debug.state(flow.row) == "waiting"
    assert (wt / "src" / "iaso" / "mine.py").exists() and _kept(iaso_repo) == []
    (_session(iaso_repo) / "ended.json").write_text("{}")
    assert flow.run().state != "waiting" and flow.fixer.models


@pytest.mark.parametrize("at", ["check", "diagnosis", "fix", "review"])
def test_ex4_taken_over_during_a_run_it_ends_and_leaves_the_copy(iaso_repo: Path, at: str) -> None:
    def takes(wt: Path) -> None:
        _takes(iaso_repo)
        _their_edits(wt)

    flow = Flow(iaso_repo, takes if at == "fix" else fixes_add)
    for name, stage in (("check", flow.check), ("diagnosis", flow.diagnoser),
                        ("review", flow.reviewer)):
        if name == at:
            stage.effect = takes
    out = flow.run()
    assert out.state == "waiting" and flow.ran[-1] == at, out.detail
    assert (flow.wt / "src" / "iaso" / "mine.py").read_text() == "mine = 1\n"
    assert "# mine" in (flow.wt / "src" / "iaso" / "calc.py").read_text()
    assert _git(iaso_repo, "rev-list", "--count", f"main..{BRANCH}").strip() == "0"
    assert flow.row["pid"] == 0 and "session" in flow.row["waiting"]


def test_ex5_what_was_kept_goes_after_two_weeks(iaso_repo: Path, monkeypatch) -> None:
    wt = workcopy.make(iaso_repo, "debug", CASE, {"case": CASE})
    old = f"{int(time.time()) - 15 * 86400} +0000"
    _their_edits(wt)
    for name in ("GIT_COMMITTER_DATE", "GIT_AUTHOR_DATE"):
        monkeypatch.setenv(name, old)
    _git(wt, "add", "-A")
    sha = _git(wt, "stash", "create").strip()
    for name in ("GIT_COMMITTER_DATE", "GIT_AUTHOR_DATE"):
        monkeypatch.delenv(name)
    _git(wt, "update-ref", f"{selfdebug.UNDONE}debug-x/old", sha)
    (wt / "src" / "iaso" / "mine.py").write_text("mine = 2\n")
    selfdebug._undo(wt)
    assert len(_kept(iaso_repo)) == 1 and _holds(iaso_repo, "src/iaso/mine.py", "mine = 2")
    assert not (wt / "src" / "iaso" / "mine.py").exists()
