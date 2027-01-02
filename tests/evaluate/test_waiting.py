"""SR-726: one command starts a proof check, goes on with it and gives its answer."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from iaso import background
from iaso.evaluate import cli, proofcheck, waiting

pytestmark = pytest.mark.sr("SR-726")
SRC = Path(waiting.__file__).parents[2]
# a check of its own process: it answers once the file "go" is there
CHECK = """
import sys, time
from pathlib import Path
from iaso.evaluate import waiting
waiting.BEAT_S = 0.05
root = Path(sys.argv[1])
def work():
    while not (root / "go").exists():
        time.sleep(0.02)
    return (root / "go").read_text(), 0
waiting.run(root, sys.argv[2:], work)
"""


@pytest.fixture
def started(repo, monkeypatch):
    """Every check really started, as processes of their own; ended after the test."""
    procs: list[subprocess.Popen] = []

    def start(root, ids, options) -> None:
        procs.append(subprocess.Popen(
            [sys.executable, "-c", CHECK, str(root), *ids],
            **{**background.popen_options(root),
               "env": {**os.environ, "PYTHONPATH": str(SRC)}}))

    for name, value in (("SILENT_S", 3.0), ("POLL_S", 0.02), ("start", start)):
        monkeypatch.setattr(waiting, name, value)
    monkeypatch.setattr(proofcheck, "grouped", lambda core, ids: {})
    yield procs
    for p in procs:
        p.kill()
        p.wait()


def _call(root: Path, capsys, seconds: str = "0.2", *ids: str) -> tuple[int, str]:
    code = cli.run("evaluate", ["proof", *(ids or ("SR-001",)), "--root", str(root),
                                "--seconds", seconds])
    return code, capsys.readouterr().out


def _answer(root: Path, text: str) -> None:
    (root / "new").write_text(text)
    (root / "new").replace(root / "go")


def test_ex1_the_call_returns_the_verdict_when_the_check_ends_in_time(
        repo, started, capsys) -> None:
    _answer(repo, "iaso: SR-001 verified: says hello")
    assert _call(repo, capsys, "20") == (0, "iaso: SR-001 verified: says hello\n")


def test_ex2_the_same_command_goes_on_with_the_check_that_works(repo, started, capsys) -> None:
    code, said = _call(repo, capsys)
    assert code == 3 and "still running: the check of SR-001" in said
    assert "Run the same command again" in said
    assert _call(repo, capsys)[0] == 3 and len(started) == 1
    _answer(repo, "iaso: SR-001 verified: says hello")
    code, said = _call(repo, capsys, "20")      # it may have ended just before and say so
    assert code == 0 and said.endswith("iaso: SR-001 verified: says hello\n")
    assert len(started) == 1


def test_ex3_an_answer_nobody_read_is_given_then_a_new_check_starts(
        repo, started, capsys) -> None:
    assert _call(repo, capsys)[0] == 3
    _answer(repo, "iaso: SR-001 not verified: old")
    started[0].wait(20)
    code, said = _call(repo, capsys)
    assert code == 0 and "ended 0s ago" in said and "not verified: old" in said
    (repo / "go").unlink()
    code, said = _call(repo, capsys)        # read by now: this one checks anew
    assert code == 3 and "old" not in said and len(started) == 2


def test_ex4_two_calls_at_once_start_one_check(repo, started, capsys) -> None:
    calls = [threading.Thread(target=waiting.check, args=(repo, ids, (), 20)) for ids in
             (["SR-001", "SR-002"], ["SR-002", "SR-001"], ["SR-001", "SR-002"])]
    for c in calls:
        c.start()
    time.sleep(0.5)
    _answer(repo, "iaso: both verified")
    for c in calls:
        c.join()
    assert len(started) == 1 and capsys.readouterr().out == "iaso: both verified\n" * 3
    assert _call(repo, capsys, "20", "SR-003")[0] == 0 and len(started) == 2    # another one's


def test_ex5_a_check_that_died_is_said_and_the_next_call_starts_a_new_one(
        repo, started, capsys) -> None:
    assert _call(repo, capsys)[0] == 3
    os.kill(started[0].pid, getattr(signal, "SIGKILL", signal.SIGTERM))
    started[0].wait()
    code, said = _call(repo, capsys, "0")       # however short the limit: never "still running"
    assert code == 1 and "SR-001 ended without a verdict" in said
    _answer(repo, "iaso: SR-001 verified: says hello")
    assert _call(repo, capsys)[0] == 0 and len(started) == 2


def test_ex6_where_the_host_ends_what_a_command_leaves_the_call_stays(
        repo, started, capsys, monkeypatch) -> None:
    monkeypatch.setattr(waiting, "_ends_with_the_command", lambda: True)
    threading.Timer(1.0, _answer, (repo, "iaso: SR-001 verified: says hello")).start()
    assert _call(repo, capsys, "0.1")[0] == 0


def test_ex6_after_one_died_the_call_stays_with_the_next(repo, started, capsys) -> None:
    """A sandbox iaso does not know: without this, every call would start one that dies."""
    assert _call(repo, capsys)[0] == 3
    started[0].kill()
    started[0].wait()
    assert _call(repo, capsys)[0] == 1
    threading.Timer(1.0, _answer, (repo, "iaso: SR-001 verified: says hello")).start()
    assert _call(repo, capsys, "0.1")[0] == 0


@pytest.mark.skipif(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0,
                    reason="a folder nobody can write needs POSIX and no root")
def test_ex7_no_check_starts_where_its_verdict_could_not_be_saved(repo, started, capsys) -> None:
    (repo / ".git").chmod(0o555)
    try:
        code, said = _call(repo, capsys)
    finally:
        (repo / ".git").chmod(0o755)
    assert code == 2 and "no check was started" in said and not started


def test_what_is_refused_starts_nothing(repo, started, capsys, monkeypatch) -> None:
    def no(core, ids):
        raise ValueError("the owner did not pick the evaluator for SR-001")

    monkeypatch.setattr(proofcheck, "grouped", no)
    code, said = _call(repo, capsys)
    assert code == 2 and "did not pick the evaluator" in said and not started


def test_the_check_gets_the_call_s_options_and_its_own_process(repo, monkeypatch) -> None:
    seen = []
    monkeypatch.setattr(background, "launch", lambda argv, **kw: seen.append((argv, kw)))
    (repo / ".iaso/cache/proof-checks").mkdir(parents=True)
    waiting.start(repo, ["SR-001"], ["--max-minutes", "2"])
    argv, kw = seen[0]
    assert argv[4:] == ["evaluate", "proof-run", "SR-001", "--root", str(repo),
                        "--max-minutes", "2"] and kw["job"] == "SR-001"
