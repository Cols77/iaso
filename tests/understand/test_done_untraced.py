"""SR-506 (INT-155, DEC-756): ``intent done`` refuses while the loop's branch changes source no
requirement owns, naming each path, and records the branch as closed by a loop when it passes.
The loop file and the proofs are stubbed; git is real."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

import pytest

from iaso.api import open_core
from iaso.capture import proof
from iaso.contracts import Target
from iaso.understand import cmd_intent

pytestmark = pytest.mark.sr("SR-506")

INT = "---\nid: INT-001\ntitle: Grounded\nquote: q\nreadback: Ground the work.\n---\n"
SR = "---\nid: SR-001\ntitle: Thing\nstatement: The thing works.\n---\n"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.fixture
def loop(repo: Path, write_record, monkeypatch):
    write_record(repo, INT)
    write_record(repo, SR)
    open_core(repo).add_link("SR-001", "derives_from", Target(record="INT-001"))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "records")
    _git(repo, "checkout", "-q", "-b", "intent/thing")
    monkeypatch.setattr(cmd_intent, "requirements_of", lambda c, i: ["SR-001"])
    monkeypatch.setattr(cmd_intent, "_intent", lambda c, i: None)
    monkeypatch.setattr(cmd_intent, "_find", lambda *a: (Path("x"), {"stages": {}, "digest": "d"}))
    monkeypatch.setattr(cmd_intent, "_passed", lambda d, s: True)
    monkeypatch.setattr(cmd_intent, "_session", lambda a, r: "s")
    monkeypatch.setattr(cmd_intent, "_owed", lambda c, r: [])
    monkeypatch.setattr(proof, "unverified", lambda c, r: [])
    for name in ("_stop", "save", "reset_head", "_clean_up", "_draw_proofs"):
        monkeypatch.setattr(cmd_intent, name, lambda *a, **k: None)
    return repo


def _build(root: Path, rel: str, text: str = "def mul(a, b):\n    return a * b\n") -> str:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", f"build {rel}")
    return _git(root, "rev-parse", "HEAD")


def _done(root: Path) -> int:
    return cmd_intent.cmd_done(open_core(root), argparse.Namespace(intent="INT-001"))


def _closed(root: Path) -> list:
    return [e.payload for e in open_core(root).events() if e.kind == "intent-closed"]


def test_ex1_a_branch_with_untraced_source_is_refused_naming_it(loop: Path, capsys) -> None:
    _build(loop, "src/mul.py")
    assert _done(loop) != 0
    err = capsys.readouterr().err
    assert "src/mul.py" in err and "untraced" in err
    assert _closed(loop) == []


def test_ex2_once_a_requirement_owns_it_the_loop_closes_and_records_its_branch(
        loop: Path) -> None:
    head = _build(loop, "src/mul.py")
    open_core(loop).add_link("SR-001", "implemented_by", Target(path="src/mul.py"))
    _git(loop, "add", "-A")
    _git(loop, "commit", "-q", "-m", "link")
    head = _git(loop, "rev-parse", "HEAD")
    assert _done(loop) == 0
    [row] = _closed(loop)
    assert row["intent"] == "INT-001" and row["branch"] == "intent/thing"
    assert row["head"] == head


def test_ex3_tests_docs_and_records_alone_never_hold_it(loop: Path, capsys) -> None:
    _build(loop, "tests/test_mul.py", "def test_x():\n    assert True\n")
    _build(loop, "docs/mul.md", "mul\n")
    assert _done(loop) == 0
    assert "untraced" not in capsys.readouterr().err
