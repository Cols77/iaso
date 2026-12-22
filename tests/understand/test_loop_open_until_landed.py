"""INT-177 SR-222 EX-8..EX-10: a loop is closed only once its branch has landed and every check
after the merge is done; ``iaso loops`` lists it as open until then, naming what it waits for."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from conftest import git

from iaso.api import open_core
from iaso.capture import proof
from iaso.contracts import Target
from iaso.understand import cmd_intent, loops
from understand.test_intent_loop import DIGEST, SESSION, _findings, _run
from understand.test_loops import LIVE
from understand.test_read_job import int_text, record_text

pytestmark = pytest.mark.sr("SR-222")


def _built(repo: Path, write_record: Any, tmp_path: Path, *, post: bool) -> None:
    """On branch intent/x: INT-001 with SR-040, every gate passed, its proof shown (or, with
    ``post``, agreed for after the merge), and ``intent done`` accepted; committed, not landed."""
    git(repo, "checkout", "-q", "-b", "intent/x")
    write_record(repo, int_text(1))
    write_record(repo, record_text(40))
    open_core(repo).add_link("SR-040", "derives_from", Target(record="INT-001"))
    cmd_intent.open_loop(repo, SESSION, DIGEST)
    low = _findings(tmp_path)
    for stage in ("clarify", "plan"):
        assert _run(repo, "gate", stage, "--intent", "INT-001", "--findings", low) == 0
    if post:
        proof.set_plan(open_core(repo), "SR-040", "see it from main", "command", True,
                       post_reason="the plugin loads only from main")
    else:
        (repo / "out.txt").write_text("it worked\n", encoding="utf-8")
        proof.set_plan(open_core(repo), "SR-040", "run it", "command")
        proof.set_evidence(open_core(repo), "SR-040", "out.txt", "it printed it", True)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "build")
    assert _run(repo, "done", "--intent", "INT-001") == 0


def _land(repo: Path) -> None:
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "--no-verify", "-m", "land", "intent/x")


def test_ex8_a_built_loop_whose_branch_has_not_landed_is_open_waiting_for_the_landing(
        repo: Path, write_record: Any, tmp_path: Path) -> None:
    _built(repo, write_record, tmp_path, post=False)
    row, = loops.listing(repo, agents=LIVE)["rows"]
    assert row["intent"] == "INT-001" and "landing" in row["waits"]


def test_ex9_a_landed_loop_with_an_after_merge_check_not_run_is_open_naming_it(
        repo: Path, write_record: Any, tmp_path: Path) -> None:
    _built(repo, write_record, tmp_path, post=True)
    _land(repo)
    row, = loops.listing(repo, agents=LIVE)["rows"]
    assert "SR-040" in row["waits"]


def test_ex10_a_landed_loop_whose_after_merge_checks_passed_is_closed(
        repo: Path, write_record: Any, tmp_path: Path) -> None:
    _built(repo, write_record, tmp_path, post=True)
    _land(repo)
    (repo / "after.txt").write_text("it worked after the merge\n", encoding="utf-8")
    proof.set_evidence(open_core(repo), "SR-040", "after.txt", "it printed it", True)
    assert loops.listing(repo, agents=LIVE)["rows"] == []
