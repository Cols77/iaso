"""report-8e07785e: a link pinned to a record wording that was reworded again before its commit
(SR-451#1, DEC-593#1) was refused by ``repin --after-tests`` for good ("could not be found in
git"). The pinned wording is now kept when the pin is made (SR-166 EX-2, the record side too),
and a pin made before that reads the record as committed together with the link."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from iaso.api import open_core
from iaso.contracts import Target
from iaso.links import repin_after_tests
from iaso.understand.repin import Meaning

pytestmark = pytest.mark.sr("SR-166")

SR1 = """---
id: SR-001
title: Adds numbers
feature: FEAT-001
statement: add returns the sum.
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


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True,
                          text=True).stdout


def _reword(repo: Path, old: str, new: str) -> None:
    sr = repo / ".iaso" / "requirements" / "SR-001.md"                # the links stay
    sr.write_text(sr.read_text("utf-8").replace(old, new), "utf-8")


def _forget_kept(repo: Path) -> None:
    """A pin made before the record side was kept."""
    (Path(_git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").strip())
     / "iaso" / "pin_blobs.json").unlink(missing_ok=True)


class Judge:
    def __init__(self) -> None:
        self.asked: list[dict] = []

    def same_meaning(self, **shown):
        self.asked.append(shown)
        return Meaning(True, "still the sum", 0.9)


def _resolve(repo: Path, link: str, judge: Judge):
    return repin_after_tests(open_core(repo), link, runner=lambda paths: (True, "ran"),
                             judge=judge, decider=None, diagnoser=None, session="s1")


def _code_link(repo: Path, write_record, *, kept: bool) -> None:
    """SR-451#1: pinned on the first wording, reworded before the commit, reworded again."""
    write_record(repo, SR1)
    (repo / "src").mkdir()
    (repo / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n", "utf-8")
    open_core(repo).add_link("SR-001", "implemented_by", Target(path="src/calc.py", symbol="add"))
    if not kept:
        _forget_kept(repo)
    _reword(repo, "the sum.", "the sum of two numbers.")               # before the commit
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "the link, with the wording edited again")
    _reword(repo, "of two numbers.", "of its two numbers.")


def test_a_requirement_pinned_on_a_wording_never_committed_is_judged_from_the_kept_copy(
        repo: Path, write_record) -> None:
    _code_link(repo, write_record, kept=True)
    sonnet = Judge()
    result = _resolve(repo, "SR-001#0", sonnet)
    assert result.refused == [] and [c["link"] for c in result.changes] == ["SR-001#0"]
    (shown,) = sonnet.asked
    assert "add returns the sum." in shown["requirement_before"]       # the pinned wording
    assert "add returns the sum of its two numbers." in shown["requirement"]


def test_an_older_pin_with_no_kept_copy_reads_the_wording_committed_with_its_link(
        repo: Path, write_record) -> None:
    _code_link(repo, write_record, kept=False)
    sonnet = Judge()
    result = _resolve(repo, "SR-001#0", sonnet)
    assert result.refused == [] and [c["link"] for c in result.changes] == ["SR-001#0"]
    (shown,) = sonnet.asked
    assert "add returns the sum of two numbers." in shown["requirement_before"]


def test_a_decision_pinned_on_a_wording_never_committed_reads_the_one_committed_with_it(
        repo: Path, write_record) -> None:
    """DEC-593#1: the decision's link sits in the decision's file, the wording in the record's."""
    write_record(repo, SR1)
    write_record(repo, DEC1)
    open_core(repo).add_link("DEC-001", "decides", Target(record="SR-001"))
    _forget_kept(repo)
    _reword(repo, "the sum.", "the sum of two numbers.")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "the link")
    _reword(repo, "of two numbers.", "of its two numbers.")
    sonnet = Judge()
    result = _resolve(repo, "DEC-001#0", sonnet)
    assert result.refused == [] and [c["link"] for c in result.changes] == ["DEC-001#0"]
    (shown,) = sonnet.asked
    assert "add returns the sum of two numbers." in shown["before"]
    assert "add returns the sum of its two numbers." in shown["after"]


def test_a_decision_pin_kept_when_made_reads_the_pinned_wording(repo: Path, write_record) -> None:
    write_record(repo, SR1)
    write_record(repo, DEC1)
    open_core(repo).add_link("DEC-001", "decides", Target(record="SR-001"))
    _reword(repo, "the sum.", "the sum of two numbers.")              # never committed
    sonnet = Judge()
    assert _resolve(repo, "DEC-001#0", sonnet).refused == []
    assert "add returns the sum." in sonnet.asked[0]["before"]
