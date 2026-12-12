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
    from iaso.api import open_core
    from iaso.understand import summary, worker
    worker.start_detached = lambda root, session: None
    root = Path(sys.argv[1]); mode = sys.argv[2]
    core = open_core(root)
    summary.queue_after_stop(root, "s-rss", {"turn_start": 1.0, "prompt_digest": "x"}, None)
    if mode == "full":
        from iaso.understand import judge
        judge.open_anywhere(core)
        core.status(sorted(core.index()))
    summary.after_stop(core, "s-rss")
    print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
""")


def _peak(root: Path, mode: str) -> int:
    import os
    env = {**os.environ, "PYTHONPATH": str(Path(summary.__file__).parents[2])}
    out = subprocess.run([sys.executable, "-c", MEASURE, str(root), mode], env=env,
                         capture_output=True, text=True, check=True, timeout=120)
    return int(out.stdout.split()[-1])


def test_idle_turn_end_peak_is_far_below_the_full_one(core) -> None:
    """SR-554 EX-1: the memory an idle turn end costs is a small fraction of the full one."""
    summary.queue_after_stop(core.root, SESSION, TURN, None)
    summary.after_stop(core, SESSION)
    quiet, full = _peak(core.root, "quiet"), _peak(core.root, "full")
    assert quiet < 0.5 * full, (quiet, full)
