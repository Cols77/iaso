"""SR-554: a turn's end with nothing waiting starts no full background process and builds no
record-wide status; waiting upkeep still starts the worker."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from iaso import approvals
from iaso.api import open_core
from iaso.understand import files, judge, summary, worker
from understand.test_read_job import make_core, record_text

pytestmark = pytest.mark.sr("SR-554")

SESSION = "s-cheap"
TURN = {"turn_start": 1.0, "prompt_digest": "sha256:" + "0" * 64}


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    monkeypatch.setattr(worker, "start_detached", lambda root, session: calls.append(session))
    return calls


@pytest.fixture
def core(repo: Path, write_record):
    return make_core(repo, write_record, [record_text(1, "Reminders before a deadline")])


def _quiet_turn_end(core) -> None:
    """A first turn end, so the marks (told.json, status.json) exist and nothing is new."""
    summary.queue_after_stop(core.root, SESSION, TURN, None)
    summary.after_stop(core, SESSION)


def test_nothing_waiting_starts_no_worker(core, started) -> None:
    """SR-554 EX-1"""
    _quiet_turn_end(core)
    del started[:]
    summary.queue_after_stop(core.root, SESSION, TURN, None)
    assert started == []


def test_waiting_approval_starts_the_worker(core, started) -> None:
    """SR-554 EX-2: an approval logged since the last told mark is upkeep waiting."""
    _quiet_turn_end(core)
    c = open_core(core.root)
    c.log_append("events", "approval", {
        "records": approvals._records(c, ["SR-001"]), "by": "owner", "prompt_digest": None,
        "quote": None, "quote_digest": None, "affirmation": None, "stated_set": None,
        "note": ""})
    del started[:]
    summary.queue_after_stop(core.root, SESSION, TURN, None)
    assert started == [SESSION]


def test_open_judge_question_starts_the_worker(core, started) -> None:
    """SR-554 EX-2: a non-empty judge_questions.json anywhere is upkeep waiting."""
    _quiet_turn_end(core)
    other = files.session_dir(core.root, "s-other")
    other.mkdir(parents=True, exist_ok=True)
    (other / "judge_questions.json").write_text(
        json.dumps([{"key": "k", "question": "q?", "state": "open"}]), "utf-8")
    del started[:]
    summary.queue_after_stop(core.root, SESSION, TURN, None)
    assert started == [SESSION]


def test_no_open_questions_builds_no_statuses(core, monkeypatch) -> None:
    """SR-554 EX-1: with no open question the worker never computes every record's status."""
    _quiet_turn_end(core)
    calls: list[str] = []
    real = judge.open_anywhere
    monkeypatch.setattr(judge, "open_anywhere", lambda c: calls.append("open") or real(c))
    summary.queue_after_stop(core.root, SESSION, TURN, None)
    summary.after_stop(open_core(core.root), SESSION)
    assert calls == []


def test_counts_refresh_only_when_the_log_moved(core, monkeypatch) -> None:
    """SR-554 EX-1: refresh_counts is skipped while the log and index have not moved since
    status.json's built mark."""
    from iaso.hosts.claude_code import snapshot

    _quiet_turn_end(core)
    built: list[int] = []
    real = snapshot.build_snapshot
    monkeypatch.setattr(snapshot, "build_snapshot",
                        lambda *a, **k: built.append(1) or real(*a, **k))
    summary.queue_after_stop(core.root, SESSION, TURN, None)
    summary.after_stop(open_core(core.root), SESSION)
    assert built == []


def test_dead_pid_claims_are_dropped(core) -> None:
    """SR-554: a claim left by a dead worker is not kept as work left."""
    folder = files.session_dir(core.root, SESSION)
    folder.mkdir(parents=True, exist_ok=True)
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    claim = folder / f"after_stop.json.{dead.pid}"
    claim.write_text("{}", "utf-8")
    summary.queue_after_stop(core.root, SESSION, TURN, None)
    summary.after_stop(core, SESSION)
    assert not claim.exists()


MEASURE = textwrap.dedent("""
    import resource, sys
    from pathlib import Path
    from iaso.understand import summary, worker
    worker.start_detached = lambda root, session: sys.exit("a worker was started")
    turn = {"turn_start": 1.0, "prompt_digest": "x"}
    summary.queue_after_stop(Path(sys.argv[1]), sys.argv[2], turn, None)
    # VmHWM restarts at exec; ru_maxrss is inherited from the (large) test process that forked us
    hwm = [l for l in open("/proc/self/status") if l.startswith("VmHWM:")] \
        if sys.platform == "linux" else []
    peak = int(hwm[0].split()[1]) if hwm else resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print(peak // 1024 if sys.platform == "darwin" and not hwm else peak)
""")

# What the quiet turn end may cost: the hook's own process, interpreter and imports. The
# full one measured 553 MB on this repository (2026-12-12), so the bound is far below it.
QUIET_BUDGET_KB = 120 * 1024


def test_idle_turn_end_peak_is_far_below_the_full_one(core) -> None:
    """SR-554 EX-1: when nothing waits, the turn end costs only the hook's own process.

    No worker starts (the child exits if one would), so no record-wide status is built; its
    peak stays under a budget far below the 553 MB full turn end measured on a real project.
    A scratch repo cannot reproduce that full peak (its records are too few to weigh), so the
    full figure is measured on the real repository by scripts/measure_turn_end.py."""
    pytest.importorskip("resource", reason="peak memory is read with the POSIX resource module")
    _quiet_turn_end(core)
    import os
    env = {**os.environ, "PYTHONPATH": str(Path(summary.__file__).parents[2])}
    out = subprocess.run([sys.executable, "-c", MEASURE, str(core.root), SESSION], env=env,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert int(out.stdout.split()[-1]) < QUIET_BUDGET_KB
