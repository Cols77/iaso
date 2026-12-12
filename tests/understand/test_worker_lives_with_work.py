"""SR-530: a background worker starts when its session queues a job and exits once its queue has
stayed empty for the quiet spell (``worker.linger_s()``), whether or not the session is still
open; it never renews itself while idle."""

from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path

import pytest

from iaso import background
from iaso.api import Core
from iaso.contracts import Applied
from iaso.understand import dispatch, files, jobs, loops, queue, worker
from understand.fakes import FakeDispatcher, FakeKind, fake_kinds

pytestmark = pytest.mark.sr("SR-530")

QUIET = 0.4         # the quiet spell in these tests; the real one is about 120 s
LIMIT = 15.0        # a worker still alive after this long never leaves


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> FakeDispatcher:
    dispatcher = FakeDispatcher()
    monkeypatch.setattr(dispatch, "configured", lambda core, **kw: dispatcher)
    monkeypatch.setattr(worker, "LINGER_S", QUIET)
    monkeypatch.setattr(worker, "WAIT_LOOK_S", 0.05)
    monkeypatch.setattr(worker, "ENDED_LOOK_S", 0.0)
    return dispatcher


def _session(repo: Path) -> str:
    session = str(uuid.uuid4())
    files.session_dir(repo, session).mkdir(parents=True, exist_ok=True)
    return session


def _listed(monkeypatch: pytest.MonkeyPatch, *sessions: str) -> None:
    """The host says these sessions are open (and idle)."""
    monkeypatch.setattr(loops, "claude_sessions",
                        lambda: {s: {"status": "idle", "cwd": ""} for s in sessions})


def _run(repo: Path, session: str) -> threading.Thread:
    thread = threading.Thread(target=lambda: worker.run_loop(Core(repo), session, stay=True),
                              daemon=True)
    thread.start()
    return thread


def _ended(repo: Path, *sessions: str) -> None:
    """Test cleanup: end the sessions so that a worker that stays is let go."""
    for session in sessions:
        (files.session_dir(repo, session) / "ended.json").write_text("{}", encoding="utf-8")


def _exits(repo: Path, thread: threading.Thread, *sessions: str) -> bool:
    thread.join(LIMIT)
    alive = thread.is_alive()
    _ended(repo, *sessions)
    thread.join(5)
    return not alive


def test_ex1_an_idle_worker_of_an_open_session_exits_after_the_quiet_spell(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _session(repo)
    _listed(monkeypatch, session)
    assert _exits(repo, _run(repo, session), session), "the idle worker stayed for an open session"


def test_ex2_six_open_idle_sessions_leave_no_worker(repo: Path,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    sessions = [_session(repo) for _ in range(6)]
    _listed(monkeypatch, *sessions)
    threads = [_run(repo, s) for s in sessions]
    deadline = time.monotonic() + LIMIT
    for thread in threads:
        thread.join(max(0.1, deadline - time.monotonic()))
    left = [t for t in threads if t.is_alive()]
    _ended(repo, *sessions)
    for thread in threads:
        thread.join(5)
    assert not left, f"{len(left)} of 6 idle workers still run for open sessions"


def test_ex3_a_job_queued_as_the_worker_decides_to_exit_still_runs(
        repo: Path, monkeypatch: pytest.MonkeyPatch, quick: FakeDispatcher) -> None:
    session = _session(repo)
    _listed(monkeypatch, session)
    ran: list[str] = []
    fake_kinds(monkeypatch, {"a": FakeKind(
        "a", apply=lambda core, job, answer: ran.append(job.id) or Applied(job=job.id))})
    quick.script = {"a": {"ok": True}}
    # no process is started here: the queued job's own request finds the leaving worker's mark
    # fresh and starts none, so the leaving worker (or a successor it hands over to) must run it
    monkeypatch.setattr(worker, "start_detached", lambda root, s: None)
    monkeypatch.setattr(background, "ensure_worker", lambda root, s: True)
    job = jobs.new_job("a", session, "a.v1", {"n": 1})
    real_wait = worker._wait_for_work
    fired: list[bool] = []

    def wait_then_queue(*args, **kwargs):      # the job comes in the moment the worker leaves
        if fired:
            return real_wait(*args, **kwargs)
        fired.append(True)
        queue.enqueue(Core(repo), job)
        return False

    monkeypatch.setattr(worker, "_wait_for_work", wait_then_queue)
    thread = _run(repo, session)
    exited = _exits(repo, thread, session)
    done = jobs.result(repo, session, job.id) is not None
    assert exited and fired
    assert done, "the job was left in the queue with no worker to run it"


def test_ex4_a_session_killed_without_its_end_marker_is_left_after_the_quiet_spell(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _session(repo)
    answers = iter([{session: {"status": "idle", "cwd": ""}}])
    # seen once, then the host cannot say: no end marker is ever written
    monkeypatch.setattr(loops, "claude_sessions", lambda: next(answers, None))
    assert _exits(repo, _run(repo, session), session), "the worker of a killed session stayed"


def test_ex5_a_worker_running_a_job_past_its_life_is_neither_renewed_nor_stopped(
        repo: Path, monkeypatch: pytest.MonkeyPatch, quick: FakeDispatcher) -> None:
    session = _session(repo)
    _listed(monkeypatch, session)
    monkeypatch.setattr(worker, "MAX_LIFE_S", 0.3, raising=False)
    applied: list[str] = []

    def slow(core, job):
        time.sleep(1.5)        # the job outlives the worker's life
        return dict(job.inputs)

    fake_kinds(monkeypatch, {"a": FakeKind(
        "a", recompute=slow,
        apply=lambda core, job, answer: applied.append(job.id) or Applied(job=job.id))})
    quick.script = {"a": {"ok": True}}
    renewed: list[str] = []
    monkeypatch.setattr(worker, "_renew", lambda *a, **k: renewed.append("renew"), raising=False)
    job = jobs.new_job("a", session, "a.v1", {"n": 1})
    queue.enqueue(Core(repo), job)
    thread = _run(repo, session)
    exited = _exits(repo, thread, session)
    result = jobs.result(repo, session, job.id)
    assert result is not None and result.status == "ok" and applied == [job.id]
    assert not renewed, "the worker renewed itself"
    assert exited


def test_ex6_a_job_queued_as_the_worker_drops_its_mark_starts_a_worker(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _session(repo)
    _listed(monkeypatch, session)
    started: list[str] = []
    monkeypatch.setattr(worker, "start_detached",
                        lambda root, s: started.append(s) if started or dropped else None)
    dropped: list[bool] = []
    real_drop = worker._Present.drop

    def queue_then_drop(self) -> None:       # the window: the last queue look is behind us
        queue.enqueue(Core(repo), jobs.new_job("a", session, "a.v1", {"n": 1}))
        real_drop(self)
        dropped.append(True)    # a request made before this found the mark and started none

    monkeypatch.setattr(worker._Present, "drop", queue_then_drop)
    assert _exits(repo, _run(repo, session), session)
    assert started, "the job was left in the queue with no worker started"
