"""SR-726: the agent waits for a running proof check with iaso's own command."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from iaso.evaluate import cli, proofcheck, waiting

pytestmark = pytest.mark.sr("SR-726")
SRC = Path(waiting.__file__).parents[2]


@pytest.fixture(autouse=True)
def quick(monkeypatch) -> None:
    for name, value in (("BEAT_S", 0.05), ("SILENT_S", 1.5), ("POLL_S", 0.02),
                        ("GRACE_S", 0.3)):
        monkeypatch.setattr(waiting, name, value)


def _wait(root: Path, capsys, seconds: float) -> tuple[int, str]:
    code = cli.run("evaluate", ["wait", "--root", str(root), "--seconds", str(seconds)])
    return code, capsys.readouterr().out


def _check(root: Path, monkeypatch, run) -> int:
    monkeypatch.setattr(proofcheck, "evaluate_proofs", run)
    return cli.run("evaluate", ["proof", "SR-001", "--root", str(root)])


def _rows(verdict: str) -> list[dict]:
    return [{"id": "SR-001", "verdict": verdict, "summary": "says hello", "report": "r.md",
             "retry_left": True}]


@pytest.mark.parametrize(("verdict", "code"), [("verified", 0), ("not verified", 1)])
def test_ex1_the_wait_returns_the_verdict_of_the_running_check(
        repo, monkeypatch, capsys, verdict, code) -> None:
    go = threading.Event()

    def run(core, ids, **_):
        go.wait(10)
        return _rows(verdict)

    worker = threading.Thread(target=_check, args=(repo, monkeypatch, run))
    worker.start()
    until = time.monotonic() + 20
    while not waiting._runs(repo) and time.monotonic() < until:
        time.sleep(0.01)
    threading.Timer(0.3, go.set).start()
    got, said = _wait(repo, capsys, 20)
    worker.join()
    assert got == code and f"iaso: SR-001 {verdict}: says hello" in said
    again, old = _wait(repo, capsys, 20)     # asked again: the same answer, named as an old one
    assert again == code and f"iaso: SR-001 {verdict}: says hello" in old
    assert "the last one, of SR-001, ended 0s ago" in old


def test_ex2_a_check_still_at_work_after_the_limit_is_said_to_run(
        repo, monkeypatch, capsys) -> None:
    end = waiting.start(repo, ["SR-001"])
    began = time.monotonic()
    code, said = _wait(repo, capsys, 0.3)
    assert code == 3 and time.monotonic() - began < 1.5
    assert "still running: the check of SR-001" in said and "iaso evaluate wait again" in said
    end("iaso: SR-001 verified", 0)
    assert _wait(repo, capsys, 0.3)[0] == 0


def test_ex3_a_check_that_was_killed_is_said_to_have_ended_without_a_verdict(
        repo, capsys) -> None:
    child = subprocess.Popen(
        [sys.executable, "-c", "import sys, time; from iaso.evaluate import waiting; "
         "waiting.BEAT_S = 0.05; waiting.start(sys.argv[1], ['SR-001']); "
         "print('on', flush=True); time.sleep(60)", str(repo)],
        env={**os.environ, "PYTHONPATH": str(SRC)}, stdout=subprocess.PIPE)
    assert child.stdout.readline().strip() == b"on"
    assert _wait(repo, capsys, 0.3)[0] == 3
    child.kill()
    child.wait()
    # however short the limit: a dead check is never called running
    code, said = _wait(repo, capsys, 0.1)
    assert code == 1 and "SR-001 ended without a verdict" in said
    assert "iaso evaluate proof SR-001" in said
    assert "no proof check runs here" in _wait(repo, capsys, 0.1)[1]


def test_ex4_the_line_that_starts_a_check_names_the_wait(repo, monkeypatch, capsys) -> None:
    seen = []

    def run(core, ids, **_):
        seen.append(capsys.readouterr().out)        # said before the evaluator works
        return _rows("verified")

    assert _check(repo, monkeypatch, run) == 0
    assert "iaso evaluate wait" in seen[0]


@pytest.mark.parametrize("before", [True, False])
def test_ex5_a_check_started_in_the_same_moment_is_waited_for(
        repo, capsys, before) -> None:
    """The old answer, or none at all, is not taken for the check that is just starting."""
    if before:
        waiting.start(repo, ["SR-001"])("iaso: SR-001 not verified: old", 1)

    def later() -> None:
        end = waiting.start(repo, ["SR-001"])
        time.sleep(0.3)
        end("iaso: SR-001 verified: new", 0)

    timer = threading.Timer(0.1, later)
    timer.start()
    assert _wait(repo, capsys, 20) == (0, "iaso: SR-001 verified: new\n")
    timer.join()


def test_a_refused_check_is_told_to_the_one_who_waits(repo, monkeypatch, capsys) -> None:
    def run(core, ids, **_):
        raise ValueError("the owner did not pick the evaluator for SR-001")

    assert _check(repo, monkeypatch, run) == 2
    capsys.readouterr()
    code, said = _wait(repo, capsys, 5)
    assert code == 2 and "did not pick the evaluator" in said
