"""SR-531: every process iaso starts through its one launch helper (``background.launch``) is
written in one per-user list (``iaso.proclist``, one file per pid in ``proclist.list_dir()``,
kept in ``IASO_PROCLIST_DIR`` when set); any iaso step sweeps it (``proclist.sweep()``): a listed
process that holds no job and whose heartbeat is stale is stopped, an entry whose process is gone
is dropped, a job holder and a reused pid are never stopped."""

from __future__ import annotations

import importlib
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.sr("SR-531")

SLEEP = [sys.executable, "-c", "import time; time.sleep(120)"]


@pytest.fixture
def plist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("IASO_PROCLIST_DIR", str(tmp_path / "procs"))
    return importlib.import_module("iaso.proclist")


@pytest.fixture
def procs():
    started: list[subprocess.Popen] = []

    def start() -> subprocess.Popen:
        proc = subprocess.Popen(SLEEP)
        started.append(proc)
        return proc

    yield start
    for proc in started:
        proc.kill()
        proc.wait()


def _entry(plist, pid: int) -> Path:
    return Path(plist.list_dir()) / f"{pid}.json"


def _stale(plist, pid: int, **changes) -> None:
    """Make the listed process silent for a long time (and change other fields)."""
    path = _entry(plist, pid)
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw.update({"heartbeat": time.time() - 100 * 3600, **changes})
    path.write_text(json.dumps(raw), encoding="utf-8")


def _register(plist, pid: int, *, host: str = "claude-code", job: str = "") -> None:
    plist.register(pid, host=host, session="s1", repo="/r", kind="worker", job=job)


def _stopped(proc: subprocess.Popen) -> bool:
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        return False
    return True


def test_ex1_a_stuck_worker_with_no_job_is_stopped_and_unlisted(plist, procs) -> None:
    proc = procs()
    _register(plist, proc.pid)
    _stale(plist, proc.pid)
    plist.sweep()
    assert _stopped(proc) and not _entry(plist, proc.pid).exists()


def test_ex2_a_codex_worker_started_by_the_launch_helper_is_listed_and_swept(
        plist, tmp_path: Path, procs) -> None:
    from iaso import background

    proc = background.launch(SLEEP, root=tmp_path, session="x", host="codex", kind="worker")
    procs_alive = [proc]
    try:
        raw = json.loads(_entry(plist, proc.pid).read_text(encoding="utf-8"))
        assert raw["host"] == "codex" and raw["session"] == "x" and raw["kind"] == "worker"
        _stale(plist, proc.pid)
        plist.sweep()
        assert _stopped(proc) and not _entry(plist, proc.pid).exists()
    finally:
        for p in procs_alive:
            p.kill()
            p.wait()


def test_ex3_a_worker_holding_a_job_is_never_stopped(plist, procs) -> None:
    proc = procs()
    _register(plist, proc.pid, job="job-1")
    _stale(plist, proc.pid)
    plist.sweep(free_memory_mb=1)          # a machine nearly out of memory changes nothing
    assert proc.poll() is None and _entry(plist, proc.pid).exists()


def test_ex4_an_entry_of_a_process_that_exited_is_dropped_and_nothing_is_stopped(
        plist, procs) -> None:
    gone, other = procs(), procs()
    _register(plist, gone.pid)
    _register(plist, other.pid, job="job-2")
    gone.kill()
    gone.wait()
    plist.sweep()
    assert not _entry(plist, gone.pid).exists()
    assert other.poll() is None


def test_ex5_a_reused_pid_is_never_stopped(plist, procs) -> None:
    unrelated = procs()
    _register(plist, unrelated.pid)
    # the entry was written by a process that had this pid before: another start time
    _stale(plist, unrelated.pid, started=1.0)
    plist.sweep()
    assert unrelated.poll() is None
    assert not _entry(plist, unrelated.pid).exists()


def test_a_silent_room_server_is_not_swept(plist, procs) -> None:
    proc = procs()
    plist.register(proc.pid, kind="room")
    _stale(plist, proc.pid)
    plist.sweep()
    assert proc.poll() is None and _entry(plist, proc.pid).exists()


def test_the_launch_helper_lists_what_it_starts(plist) -> None:
    from iaso import background

    proc = background.launch(SLEEP, root=Path.cwd(), kind="map", job="map")
    try:
        assert json.loads(_entry(plist, proc.pid).read_text())["kind"] == "map"
    finally:
        proc.kill()
        proc.wait()


def test_an_iaso_command_sweeps(plist, procs, tmp_path: Path,
                                monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso import cli

    proc = procs()
    _register(plist, proc.pid)
    _stale(plist, proc.pid)
    assert cli.main(["--version"]) == 0 and proc.poll() is None   # no step, no sweep
    monkeypatch.chdir(tmp_path)
    cli.main(["brief", "--root", str(tmp_path)])
    assert _stopped(proc) and not _entry(plist, proc.pid).exists()


def test_start_time_without_proc_is_read_from_the_system(plist, procs) -> None:
    """macOS and Windows have no /proc and psutil is no dependency: the start time still comes
    back, the same each time, and a process that is gone has none (else the sweep would drop
    every entry there and never stop a stuck worker)."""
    proc = procs()
    first = plist._started_by_system(proc.pid)
    assert first is not None and first <= time.time() + 2
    assert plist._started_by_system(proc.pid) == first
    proc.kill()
    proc.wait()
    assert plist._started_by_system(proc.pid) is None
