"""The worker (ENGINE): runs the queued jobs of one session, one worker per session.

It knows nothing about what a read, a judgment or a clarification means. For each job it asks
the kind to ``recompute`` the inputs from the logs (the queued file is never trusted), asks
the one configured dispatcher, checks the answer against the kind's schema, lets the kind
``apply`` it in memory and writes what that changed, then the result and the ledger entry.
A result is a record of what happened and is never read to apply anything.

The worker makes the token of ``worker.lock`` and holds it in its own environment as
``IASO_WORKER`` while it applies; the dispatcher's child process never gets it."""

from __future__ import annotations

import calendar
import concurrent.futures
import contextlib
import dataclasses
import json
import os
import re
import secrets
import signal
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

from iaso import background, proclist, timebox
from iaso.awareness import gitfiles
from iaso.cli import commit_records
from iaso.contracts import Applied, DispatchError, Job, JobError, JobResult, NoModel, is_infra
from iaso.understand import agents, dispatch, files, jobs, ledger
from iaso.understand import schema as schema_check

STALE_S = 30.0                  # a lock whose heartbeat is older is taken over
HEARTBEAT_S = 5.0
MIDWAY_S = 120.0     # a count older than this is not the pass in progress
_HELD: dict[tuple[str, str], str] = {}     # the locks this process holds: (root, session) -> token
ENDED_LOOK_S = 60.0             # a worker asks this often whether its session still runs
_SESSION_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
# an agent fixing code (median 906 s), by design
UNLIMITED = ("selfdebug",)
LATEST_ONLY = ("tidy",)      # reads every question, answer and request when it runs
PREPARING, ASKING = "preparing its inputs", "waiting for the model"
ALARM_GRACE_S = 1.0


def _end_of(job: Job, t0: float, limit_s: float) -> float | None:
    """The ``time.monotonic()`` by which ``job`` (started at ``perf_counter`` ``t0``) ends."""
    if job.kind in UNLIMITED:
        return None
    return time.monotonic() + limit_s - (time.perf_counter() - t0)


def _past(end: float | None) -> bool:
    return end is not None and time.monotonic() >= end


class _Overtime(BaseException):
    """A job's preparation ran past its limit (report-e8bbe3f7: one spun for hours). A
    BaseException, so no step inside that never raises swallows it."""


@contextlib.contextmanager
def _limited(end: float | None) -> Iterator[None]:
    """Until ``time.monotonic()`` reaches ``end`` (None: no limit): a model call takes no longer
    (``timebox``), and on the main thread plain Python is interrupted (``_Overtime``) where a
    timer signal exists. Raises ``_Overtime`` at once when the time is already gone."""
    if end is None:
        yield
        return
    left = end - time.monotonic()
    if left <= 0:
        raise _Overtime()
    main = threading.current_thread() is threading.main_thread()
    armed = hasattr(signal, "setitimer") and main
    fired = threading.Event()
    timer = None
    sigint = None
    if armed:
        def ring(signum: int, frame: Any) -> None:
            raise _Overtime()

        before = signal.signal(signal.SIGALRM, ring)
        # a moment after the model call's own timeout, so the host says why it timed out
        signal.setitimer(signal.ITIMER_REAL, left + ALARM_GRACE_S)
    elif main:
        # Windows has no timer signal: a timer thread interrupts the main thread, which also
        # wakes a sleeping ``time.sleep``, and the interrupt is read back as the time running out
        def interrupt() -> None:
            fired.set()
            # interrupt_main only flags the signal: a main thread asleep in ``time.sleep`` is
            # woken by the C handler of a raised SIGINT (it sets the interpreter's SIGINT event)
            signal.raise_signal(signal.SIGINT)

        # a raised SIGINT does nothing while SIGINT is ignored (a test runner's or a service's
        # worker) or at its default: it needs a Python handler to raise KeyboardInterrupt
        if not callable(signal.getsignal(signal.SIGINT)):
            sigint = signal.signal(signal.SIGINT, signal.default_int_handler)
        timer = threading.Timer(left + ALARM_GRACE_S, interrupt)
        timer.daemon = True
        timer.start()
    try:
        with timebox.until(left):
            yield
    except KeyboardInterrupt:
        if fired.is_set():
            raise _Overtime() from None
        raise
    finally:
        if timer is not None:
            timer.cancel()
        if sigint is not None:
            signal.signal(signal.SIGINT, sigint)
        if armed:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, signal.SIG_DFL if before is None else before)


# ---- when a worker leaves (report-f27227a7) -------------------------------------------------

class _Leave:
    """A worker stops between jobs once its session has ended; it never renews itself."""

    def __init__(self, root: Path, session: str) -> None:
        self.root = root
        self.session = session
        self.why = ""
        self._looked = time.monotonic() - ENDED_LOOK_S
        self._seen_in_claude = False

    @property
    def seen(self) -> bool:
        """True once the host listed the session as running: its end will be noticed."""
        return self._seen_in_claude

    def __call__(self) -> bool:
        if self.why:
            return True
        now = time.monotonic()
        if (files.session_dir(self.root, self.session) / "ended.json").is_file():
            self.why = "ended"
        elif _SESSION_ID.fullmatch(self.session) and now - self._looked >= ENDED_LOOK_S:
            from iaso.understand import loops

            self._looked = now
            running = loops.claude_sessions()
            if running is not None:
                present = self.session in running
                # Absence is meaningful only after this worker observed the session in Claude.
                # Codex and Hermes workers can use the same queue with their own session ids.
                if self._seen_in_claude and not present:
                    self.why = "ended"
                self._seen_in_claude |= present
        return bool(self.why)


# ---- the lock -------------------------------------------------------------------------------

def budget_scale_for(root: Path, session: str) -> int:
    """SR-325 EX-5, DEC-260: one more than the failures in a row, so each retry of a failed
    job gets a larger budget than the last (the dispatcher's timeout is scaled by it). No
    job is retried after ``GIVE_UP`` failures, so other jobs' failures raise it no further."""
    from iaso.understand import queue

    return 1 + min(queue.consecutive_failures(root, session), queue.GIVE_UP)


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        kernel = ctypes.windll.kernel32           # type: ignore[attr-defined]
        handle = kernel.OpenProcess(0x1000, False, pid)    # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5 or kernel.GetLastError() == 5   # access denied
        try:
            code = ctypes.c_ulong()
            return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and \
                code.value == 259                 # STILL_ACTIVE
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _key(root: Path, session: str) -> tuple[str, str]:
    return (str(Path(root).resolve()), session)


def _lock_is_held(root: Path, session: str, path: Path) -> bool:
    """True when the lock on disk belongs to a worker that is alive and recently heard from."""
    raw = files.read_json(path)
    if not isinstance(raw, Mapping):
        try:
            return time.time() - path.stat().st_mtime < 5.0     # being written right now
        except OSError:
            return False
    try:
        pid, beat = int(raw.get("pid") or 0), float(raw.get("heartbeat") or 0)
    except (TypeError, ValueError):
        return False
    if pid == os.getpid() and _key(root, session) not in _HELD:
        return False                              # ours from an earlier run that never let go
    return time.time() - beat < STALE_S and _pid_alive(pid)


def acquire(root: Path, session: str) -> str | None:
    """Take the session's worker lock: its new token, or None when a live worker holds it. A
    stale lock (its process gone, or silent for ``STALE_S``) is taken over."""
    root = Path(root)
    key = _key(root, session)
    if key in _HELD:
        return None
    path = files.lock_path(root, session)
    token = secrets.token_hex(16)
    body = json.dumps({"pid": os.getpid(), "heartbeat": time.time(), "token": token})
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(3):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if _lock_is_held(root, session, path):
                return None
            try:
                path.unlink()
            except OSError:
                return None
            continue
        except OSError:
            return None
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(body)
        _HELD[key] = token
        return token
    return None


def heartbeat(root: Path, session: str, token: str) -> None:
    try:
        files.write_json_atomic(files.lock_path(root, session), {
            "pid": os.getpid(), "heartbeat": time.time(), "token": token})
    except OSError:
        pass                                      # a missed beat is made up by the next one


def release(root: Path, session: str, token: str) -> None:
    _HELD.pop(_key(Path(root), session), None)
    path = files.lock_path(Path(root), session)
    raw = files.read_json(path)
    if isinstance(raw, Mapping) and raw.get("token") == token:
        with contextlib.suppress(OSError):
            path.unlink()


@contextlib.contextmanager
def _beating(root: Path, session: str, token: str) -> Iterator[None]:
    """Keep the held lock's heartbeat fresh for as long as the work inside takes: a step with no
    model call out (the turn's upkeep, a recompute over the whole log) can outlast ``STALE_S``,
    and a silent lock is taken over by a second worker while the first still runs."""
    stop = threading.Event()

    def beat() -> None:
        while not stop.wait(HEARTBEAT_S):
            heartbeat(root, session, token)
            proclist.touch()

    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    proclist.touch(job=session)             # SR-531: holding a job, the sweep leaves it be
    try:
        yield
    finally:
        stop.set()
        thread.join(5)
        proclist.touch(job="")


@contextlib.contextmanager
def _as_worker(token: str) -> Iterator[None]:
    old = os.environ.get("IASO_WORKER")
    os.environ["IASO_WORKER"] = token
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("IASO_WORKER", None)
        else:
            os.environ["IASO_WORKER"] = old


# ---- starting one ---------------------------------------------------------------------------

def start_detached(root: Path, session: str) -> None:
    """Ask for a worker for ``session``: a detached process that then waits for the session's
    work until the session ends (``run_loop(stay=True)``), unless a live one has the lock or
    waits already. So a session has one such process, not one for each job or hook
    (report-1619d3a3). Never waits and never raises (a hook calls this)."""
    root = Path(root)
    if os.environ.get("PYTEST_CURRENT_TEST") and not os.environ.get("IASO_FAKE_DISPATCH"):
        return None          # a test that queues a job does not start a process of its own
    try:
        path = files.lock_path(root, session)
        if path.exists() and _lock_is_held(root, session, path):
            return None
        background.ensure_worker(root, session)     # no console window
    except OSError:
        return None
    return None


# ---- the waiting worker (report-1619d3a3) ---------------------------------------------------

WAIT_LOOK_S = 0.5               # a waiting worker looks this often for new work
LINGER_S = 120.0                # it waits this long when it cannot tell that its session runs
CHILD_WAIT_S = 900.0            # at its end it waits this long for a process it started
COMMIT_TRIES = 20               # a commit another git keeps from the index is tried this often


def linger_s() -> float:
    try:
        return float(os.environ.get("IASO_WORKER_LINGER_S") or LINGER_S)
    except ValueError:
        return LINGER_S


class _Present:
    """The mark of a session's waiting worker (``background.PRESENT``), kept fresh by a thread
    for as long as the worker lives, working or waiting: who asks for a worker starts none
    while it is fresh. ``lost`` once another live worker holds the mark."""

    def __init__(self, root: Path, session: str) -> None:
        self.path = files.session_dir(root, session) / background.PRESENT
        self.root, self.session = root, session
        self.lost = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _beat(self) -> bool:
        # on Windows a venv's python.exe is a launcher: the pid the starting hook marked is the
        # launcher's, our parent, and the mark is ours
        own = (os.getppid(),) if os.name == "nt" else ()
        if background.worker_waits(self.root, self.session, own):
            self.lost = True
            return False
        try:
            if self.path.parent.is_dir():       # a removed session folder is not made again
                files.write_json_atomic(self.path, {"pid": os.getpid(),
                                                    "heartbeat": time.time()})
                proclist.touch()
        except OSError:
            pass
        return True

    def claim(self) -> bool:
        """Take the mark; False when another live worker waits for this session already."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self._beat():
            return False

        def beat() -> None:
            while not self._stop.wait(HEARTBEAT_S):
                if not self._beat():
                    return

        self._thread = threading.Thread(target=beat, daemon=True)
        self._thread.start()
        return True

    def drop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(5)
        raw = files.read_json(self.path)
        if isinstance(raw, Mapping) and raw.get("pid") == os.getpid():
            with contextlib.suppress(OSError):
                self.path.unlink()


def _asked(root: Path, session: str) -> list[Path]:
    try:
        return sorted(background.asked_dir(root, session).glob("*.json"))
    except OSError:
        return []


def _checkout(root: Path, named: Any) -> str:
    """``named`` as the request says it, when it is a checkout of this repository. Any program can
    write the request, one in a host's sandbox too, and this worker is outside it."""
    if not gitfiles.beside(root, str(named)):
        raise ValueError(f"{named} is no checkout of this repository")
    return str(named)


def do_asked(root: Path, session: str, children: list[Any]) -> None:
    """Do what the session's hooks left for its worker (``background.ask``): a commit of the
    records a hook wrote is made here; a process (the session start's queueing of waiting
    records, a test map build) is started here, kept in ``children`` and waited for by this
    worker, so its end leaves nothing behind. Only these named requests are done: a request
    file never says what to run. Never raises."""
    for note in _asked(root, session):
        raw = files.read_json(note)
        with contextlib.suppress(OSError):
            note.unlink()
        if not isinstance(raw, Mapping):
            continue
        try:
            what = raw.get("what")
            if what == "commit":
                from iaso import log

                where = _checkout(root, raw["key"])
                lines = log.commit_asked(where, dict(raw.get("records") or {}),
                                         [str(n) for n in raw.get("written") or []])
                tries = int(raw.get("tries") or 0) + 1
                if log.busy_index(lines) and tries < COMMIT_TRIES:
                    # another git held the index: asked again at the next look, not dropped
                    files.write_json_atomic(note, {**raw, "tries": tries})
                    continue
                from iaso.hosts.claude_code.hookio import log_error

                for line in lines:  # nobody reads the worker's output
                    log_error(Path(where), "records-commit", line)
            elif what == "backlog":
                from iaso.understand import backlog

                children.append(background.launch(
                    backlog.spawn_argv(root, session), root=root, session=session,
                    kind="backlog", job="backlog", drop=("IASO_WORKER", "IASO_JOB")))
            elif what == "map":
                from iaso.verify.api import map_build_argv

                where = _checkout(root, raw.get("map_root") or root)
                children.append(background.launch(
                    map_build_argv(where), root=where, session=session, kind="map",
                    job="map", drop=("IASO_WORKER", "IASO_JOB")))
        except Exception as exc:  # noqa: BLE001 - the worker goes on; the hooks' log says why
            from iaso.hosts.claude_code.hookio import log_error

            log_error(root, "worker", f"a hook's request ({raw.get('what')}) failed: {exc}")


def _reap(children: list[Any], wait_s: float = 0.0) -> None:
    """Collect the ended processes this worker started; with ``wait_s``, wait that long for
    the rest to end."""
    end = time.monotonic() + wait_s
    while True:
        children[:] = [c for c in children if c is not None and c.poll() is None]
        if not children or time.monotonic() >= end:
            return
        time.sleep(0.2)


def _signs(root: Path, session: str) -> tuple[Any, ...]:
    """What changes when work arrives for the session: a job queued, a result removed for a
    retry, a turn end's note, a hook's request."""
    from iaso.understand.summary import AFTER_STOP

    folder = files.session_dir(root, session)

    def changed(path: Path) -> int:
        try:
            return path.stat().st_mtime_ns
        except OSError:
            return 0

    return (changed(files.jobs_dir(root, session)), changed(files.results_dir(root, session)),
            changed(background.asked_dir(root, session)), (folder / AFTER_STOP).exists())


def _wait_for_work(root: Path, session: str, signs: tuple[Any, ...], here: _Present,
                   leave: _Leave, children: list[Any]) -> bool:
    """Wait, holding no lock, until the session's work differs from ``signs`` (True). False
    when the worker is to go: its session ended, another worker took its place, the
    session's folder is gone, or nothing came for ``linger_s()`` (SR-530)."""
    from iaso import hostrecord

    began, looked = time.monotonic(), 0.0
    while True:
        _reap(children)
        if time.monotonic() - looked >= hostrecord.SETTLES_S:   # SR-745
            hostrecord.look_all(root)
            looked = time.monotonic()
        # the request files themselves too: a folder's time can miss a write in the same tick
        if _signs(root, session) != signs or _asked(root, session):
            return True
        if here.lost or leave() or not files.session_dir(root, session).is_dir():
            return False
        if not children and time.monotonic() - began >= linger_s():
            return False
        time.sleep(WAIT_LOOK_S)


# ---- running jobs ---------------------------------------------------------------------------

def say(root: Path, session: str, line: str) -> None:
    """A once-per-window line for the agent: it waits in the session's notes for the next
    prompt hook (``prompt.agent_notes``), as the stop hook's warnings do: in the checkout the
    session's hooks run in, which may not be the one whose job says it."""
    from iaso.understand import loops

    root = loops.session_root([w.path for w in loops.checkouts(Path(root))], session, None,
                              Path(root))
    path = files.session_dir(Path(root), session) / "agent_notes.json"
    notes = files.read_json(path)
    with contextlib.suppress(OSError):
        files.write_json_atomic(path, [*(notes if isinstance(notes, list) else []), line])


def _note(core: Any, kind: str, job: str, detail: str) -> None:
    core.log_append("events", "job-note", {"kind": kind, "job": job, "detail": detail})


def _noted(core: Any, job: str, detail_part: str) -> bool:
    from iaso import log

    return any(e.payload.get("job") == job and detail_part in str(e.payload.get("detail", ""))
               for e in log.read(core.paths, "events", ["job-note"]))


def _write_applied(core: Any, session: str, applied: Applied) -> None:
    """What applying changed, written by the worker: log entries, then notes."""
    from itertools import groupby

    from iaso import log
    for stream, group in groupby(applied.entries, key=lambda e: log.stream_of(str(e["kind"]))):
        core.log_append_many(stream, [(str(e["kind"]), dict(e["payload"])) for e in group])
    for text in applied.notes:
        _note(core, "worker", applied.job, text)


FAILED_STEP = "{step} did not finish"


class _Ticker:
    """Says the step again every ``interval`` seconds while a model call is out, and keeps the
    lock's heartbeat fresh."""

    def __init__(self, pass_: _Pass, reporter: Any, step: str, interval: float,
                 counts: tuple[int, int] = (0, 0)) -> None:
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True, args=(
            pass_, reporter, step, max(0.05, interval), counts))

    def _loop(self, pass_: _Pass, reporter: Any, step: str, interval: float,
              counts: tuple[int, int]) -> None:
        last_beat = time.monotonic()
        while not self._stop.wait(interval):
            try:
                reporter.update(step, *counts)
                if time.monotonic() - last_beat >= HEARTBEAT_S:
                    heartbeat(pass_.root, pass_.session, pass_.token)
                    last_beat = time.monotonic()
            except Exception:  # noqa: BLE001 - a missed tick is made up by the next one
                pass

    def __enter__(self) -> _Ticker:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join(5)


class _Pass:
    """One pass over a session's queue (the worker holds the lock)."""

    def __init__(self, core: Any, session: str, token: str) -> None:
        self.core = core
        self.root = Path(core.root)
        self.session = session
        self.token = token
        self.seen: set[str] = set()
        self.ran: list[str] = []
        self.queued: dict[str, Job] = {}
        self.guard = threading.Lock()      # SR-387: one thread writes at a time

    # -- bookkeeping the owner never sees
    def report_unledgered(self) -> None:
        for job_id in ledger.unledgered(self.root, self.session):
            if not _noted(self.core, job_id, "ledger"):
                _note(self.core, "worker", job_id,
                      "a result is there that the worker did not write (no ledger entry); "
                      "it confirms nothing and the job is run again")

    def _count(self, job: Job, result: JobResult) -> None:
        """``failures.json``: up by one on an error result, back to 0 on an ok one; ``jobs``
        counts each failing job's own, which another job's success leaves alone."""
        from iaso.understand import queue

        path = files.failures_path(self.root, self.session)
        data = files.read_json(path)
        data = data if isinstance(data, Mapping) else {}
        own = queue.job_failures(self.root, self.session)
        if result.status == "ok":
            own.pop(job.id, None)
            new = {"v": 1, "consecutive": 0, "last": data.get("last")}
        elif result.error and is_infra(f"{result.error.step}: {result.error.message}"):
            return      # the environment failed (limit, no claude, API down): not the job's failure
        else:
            own[job.id] = own.get(job.id, 0) + 1
            new = {"v": 1, "consecutive": int(data.get("consecutive") or 0) + 1,
                   "last": {"job": job.id, "kind": job.kind,
                            "step": result.error.step if result.error else "",
                            # what went wrong: without it the case names a step and no cause
                            "message": result.error.message if result.error else "",
                            "at": jobs.now()}}
        files.write_json_atomic(path, {**new, "jobs": own})
        # SR-325 EX-5: the third failure in a row is one case
        if new["consecutive"] == 3 or own.get(job.id) == queue.GIVE_UP:
            from iaso import debug

            debug.open_case(self.root, id=f"job-{job.id}", kind="job-failed", target=job.id,
                            detail=f"{job.kind} failed three times in a row, each retry with "
                                   "a larger budget",
                            log=json.dumps(new["last"]), by="hook")

    def _wait_more(self) -> None:
        path = files.failures_path(self.root, self.session)
        data = files.read_json(path)
        data = dict(data) if isinstance(data, Mapping) else {"v": 1, "consecutive": 0}
        files.write_json_atomic(path, {**data, "waits": int(data.get("waits") or 0) + 1})

    def _finish(self, job: Job, result: JobResult, *, counted: bool = True) -> None:
        ledger.record(self.root, self.session, job.id)
        jobs.write_result(self.root, self.session, result)
        if counted:             # a job that only waits is neither a failure nor a reset
            self._count(job, result)
        if result.error and is_infra(f"{result.error.step}: {result.error.message}"):
            self._wait_more()   # report-1515dad2: the host wait grows with each wait in a row
        self.ran.append(job.id)

    def _step_text(self, job: Job) -> str:
        from iaso.understand.kinds import KINDS

        try:
            return str(KINDS[job.kind].describe(job))
        except Exception:  # noqa: BLE001 - a kind with no words says its name
            return job.kind

    def _progress(self, job: Job) -> Any:
        from iaso.progress import Reporter

        return Reporter(self.root, self.session, job.kind)

    def _error(self, job: Job, step: str, message: str, started: str, t0: float,
               dispatcher: str = "", *, counted: bool = True) -> None:
        try:
            self._progress(job).failed(FAILED_STEP.format(step=self._step_text(job)))
        except Exception:  # noqa: BLE001 - the line is a courtesy
            pass
        self._finish(job, JobResult(
            job=job.id, status="error", error=JobError(step, message), dispatcher=dispatcher,
            started=started, finished=jobs.now(), run_s=round(time.perf_counter() - t0, 3)),
            counted=counted)

    # -- order
    def process(self, job: Job) -> None:
        if job.id in self.seen or jobs.result(self.root, self.session, job.id) is not None:
            return
        self.seen.add(job.id)
        started, t0 = jobs.now(), time.perf_counter()
        if job.needs:
            need = jobs.result(self.root, self.session, job.needs)
            if need is None and job.needs in self.queued:
                self.process(self.queued[job.needs])
                need = jobs.result(self.root, self.session, job.needs)
            if need is None and job.needs not in self.queued:
                _note(self.core, job.kind, job.id,
                      f"it needs {job.needs}, which has no job file and no result; "
                      "treated as satisfied")
            elif need is None or need.status != "ok":
                self._error(job, "needs", "the job it waits for did not end well", started, t0)
                return
        try:
            self.execute(job, started, t0)
        finally:
            commit_records(self.core.root)

    # -- one job
    def _limit_s(self) -> float:
        """``understand.job_limit_s``, times the budget scale: each retry after a failure in a
        row gets a longer limit, as its model call gets a larger budget (SR-325 EX-5)."""
        return (float(getattr(self.core.config.understand, "job_limit_s", 300))
                * budget_scale_for(self.root, self.session))

    def execute(self, job: Job, started: str, t0: float) -> None:
        job_limit = self._limit_s()
        end = _end_of(job, t0, job_limit)
        phase = PREPARING
        try:
            with _limited(end):
                prep = self._prepare(job, started, t0)
                if prep is None:
                    return
                module, job, reporter, step, counts = prep
                phase = ASKING
                interval = float(getattr(self.core.config.understand, "progress_interval_s", 1)
                                 or 1)
                with _Ticker(self, reporter, step, interval, counts):
                    got = self._call(module, job)
        except _Overtime:
            self._overtime(job, job_limit, phase, started, t0)
            return
        if got[0] == "err" and _past(end):
            self._overtime(job, job_limit, ASKING, started, t0, got[2])
            return
        self._conclude(module, job, reporter, got, started, t0)    # apply is never cut short

    def _overtime(self, job: Job, job_limit: float, phase: str, started: str, t0: float,
                  cause: str = "") -> None:
        """The job ran past its limit (report-e8bbe3f7: a preparation spun for hours): an error
        result naming the slow step. It counts as one failure in a row like any other, so the
        third in a row opens the case (the owner, 2026-11-22); a ``cause`` naming the
        environment (a usage limit, the API down) is kept, and then it counts for nothing."""
        why = f"; {cause}" if cause and is_infra(cause) else ""
        self._error(job, "deadline", f"the job ran past its {job_limit:g} s limit while "
                                     f"{phase}{why}", started, t0)

    def _prepare(self, job: Job, started: str, t0: float) -> tuple[Any, Job, Any, str,
                                                                   tuple[int, int]] | None:
        """What execute does before the model call; None when the job ended here."""
        from iaso.understand.kinds import KINDS

        try:
            module = KINDS[job.kind]
        except (KeyError, ImportError) as exc:
            self._error(job, "kind", f"no job kind {job.kind!r} ({exc})", started, t0)
            return None
        reporter = self._progress(job)
        step = self._step_text(job)
        counts = self._carried(reporter)
        with contextlib.suppress(Exception):
            reporter.update(step, *counts)
        try:
            recomputed = module.recompute(self.core, job)
        except Exception as exc:  # noqa: BLE001 - a kind that fails is an error result
            self._error(job, "inputs", f"{type(exc).__name__}: {exc}", started, t0)
            return None
        if recomputed is None:
            self._clear(reporter)
            _note(self.core, job.kind, job.id, "nothing left to check; no model was asked")
            self._finish(job, JobResult(job=job.id, status="ok", started=started,
                                        finished=jobs.now(),
                                        run_s=round(time.perf_counter() - t0, 3)))
            return None
        if files.canonical(recomputed) != files.canonical(job.inputs):
            _note(self.core, job.kind, job.id,
                  "the inputs in the job file differ from the ones recomputed from the logs; "
                  "the recomputed ones are used")
            job = dataclasses.replace(job, inputs=dict(recomputed),
                                      inputs_digest=files.digest_of(recomputed))
        step = self._step_text(job)
        with contextlib.suppress(Exception):
            reporter.update(step, *counts)
        return module, job, reporter, step, counts

    def _conclude(self, module: Any, job: Job, reporter: Any, got: tuple[Any, ...],
                  started: str, t0: float) -> None:
        """What execute does after the call: the line, the schema check, apply, the result."""
        if got[-1]:
            self._say(got[-1])
        if got[0] in ("err", "wait"):
            if got[3]:    # SR-217 EX-4: a configured dispatcher failed: said once
                self._unreached(module)
            self._error(job, got[1], got[2], started, t0, got[3], counted=got[0] == "err")
            return
        _, answer, dname, left, _line = got
        answer = schema_check.prune(answer, module.schema)   # fields iaso never reads go
        found = schema_check.problems(answer, module.schema)
        if found:
            self._error(job, "schema", "; ".join(found[:3]), started, t0, dname)
            return
        try:
            with _as_worker(self.token):
                _write_applied(self.core, self.session,
                               module.apply(self.core, job, dict(answer)))
            if left:
                self._hold(job, left)
        except Exception as exc:  # noqa: BLE001 - the kind or the log refused
            self._error(job, "apply", f"{type(exc).__name__}: {exc}", started, t0,
                        dname)
            return
        self._clear(reporter)
        self._finish(job, JobResult(
            job=job.id, status="ok", answer=dict(answer), dispatcher=dname,
            started=started, finished=jobs.now(), run_s=round(time.perf_counter() - t0, 3)))

    def _hold(self, job: Job, left: Any) -> None:
        """SR-185: the records nobody could judge stay a job of their own, for the next run."""
        again = files.make_job(job.kind, job.session, job.schema,
                               {**job.inputs, "records": list(left)}, needs=job.needs,
                               created=jobs.now())
        files.write_json_atomic(jobs.job_path(self.root, job.session, again.id),
                                files.job_to_json(again))

    def _say(self, line: str) -> None:
        say(self.root, self.session, line)

    def _say_once(self, line: str) -> None:
        """SR-217 EX-4: a line said once in the session window (``Told``)."""
        from iaso.understand.summary import Told, _iso

        told = Told(self.root, self.session, _iso(time.time()))
        if line and line not in told.notices:
            told.notices.add(line)
            told.dirty = True
            told.save()
            self._say(line)

    def _unreached(self, module: Any) -> None:
        if getattr(module, "UNREACHABLE", ""):
            self._say_once(module.UNREACHABLE)

    def _call(self, module: Any, job: Job, guard: Any = None) -> tuple[Any, ...]:
        """SR-462: the job is asked on the provider of the session that queued it."""
        from iaso.understand.dispatch import providers

        seen = providers.session_in_use.set(job.session or self.session)
        try:
            return self._ask(module, job, guard)
        finally:
            providers.session_in_use.reset(seen)

    def _ask(self, module: Any, job: Job, guard: Any = None) -> tuple[Any, ...]:
        """SR-387: the one way to ask. No side effect on results, the ledger, failures.json, the
        progress file or the session's lines, so it may run in a thread: ``("ok", answer,
        dispatcher, left, line)`` or ``("err", step, message, dispatcher, line)``; ``"wait"``
        in place of ``"err"`` when no judge could be asked (it counts for nothing). With a
        ``guard`` (a Lock the calling thread holds) it is let go only while the model is out."""
        cascade = getattr(module, "cascade", None)
        if cascade is not None:             # SR-182: the kind chooses who answers
            # SR-325 EX-5: the cascade's own dispatcher gets the larger budget of a retry too
            scale = dispatch.budget_scale.set(budget_scale_for(self.root, self.session))
            try:
                done = cascade(self.core, job, system=agents.load(job.kind),
                               schema=module.schema, **({"guard": guard} if guard else {}))
            except module.Waiting as wait:
                # nobody could be asked: the job waits, which is no failure of the job
                how = "err" if getattr(wait, "asked", False) else "wait"
                return how, "dispatch", str(wait.cause), "", wait.line or ""
            except DispatchError as exc:
                return "err", exc.step, exc.message, "", ""
            except Exception as exc:  # noqa: BLE001 - any failure of a judge is the job's
                return "err", "run", f"{type(exc).__name__}: {exc}", "", ""
            finally:
                dispatch.budget_scale.reset(scale)
            return "ok", done.answer, done.dispatcher, done.left, done.line or ""
        scale = dispatch.budget_scale.set(budget_scale_for(self.root, self.session))
        try:
            dispatcher = dispatch.configured(self.core, role="reader")
        except NoModel as exc:
            # no model is set up: a larger budget cannot help, so it is no failure of the job
            return "wait", "dispatch", str(exc), "", ""
        finally:
            dispatch.budget_scale.reset(scale)
        reason = dispatcher.available()
        if reason:
            return "err", "dispatch", reason, dispatcher.name, ""
        if guard:
            dispatcher = dispatch.Unlocked(dispatcher, guard)
        try:
            answer = dispatcher.run(
                job, system=agents.load(job.kind),
                user=json.dumps(job.inputs, ensure_ascii=False, sort_keys=True, indent=1),
                schema=module.schema, on_step=lambda text: None)
        except DispatchError as exc:
            return "err", exc.step, exc.message, dispatcher.name, ""
        except Exception as exc:  # noqa: BLE001 - any failure of a dispatcher is the job's
            return "err", "run", f"{type(exc).__name__}: {exc}", dispatcher.name, ""
        return "ok", dict(answer), dispatcher.name, (), ""

    def _threaded(self, module: Any, job: Job, end: float | None) -> tuple[Any, ...]:
        """_call in a pool thread. Everything the kinds and dispatchers write while asking (the
        log, records, caches, judge state) happens under ``self.guard``, which only the model
        call itself lets go of, so two threads never write at once. The model call ends by
        ``end`` (``timebox``: no signal reaches a pool thread)."""
        limit = (contextlib.nullcontext() if end is None
                 else timebox.until(max(end - time.monotonic(), 0.0)))
        with self.guard, limit:
            return self._call(module, job, self.guard)

    def _batch(self, queue: list[Job], limit: int) -> list[Job]:
        """SR-387: up to ``limit`` jobs, in queue order, that wait for nothing still to run."""
        out: list[Job] = []
        for job in queue:
            if jobs.result(self.root, self.session, job.id) is not None:
                continue
            if job.needs:
                need = jobs.result(self.root, self.session, job.needs)
                if need is None or need.status != "ok":
                    continue
            if job.kind in UNLIMITED:
                continue        # SR-388: a fix runs alone: a batch's answers all wait for its last
            out.append(job)
            if len(out) == limit:
                break
        return out

    def _run_batch(self, batch: list[Job], limit: int) -> None:
        ready = []
        job_limit = self._limit_s()
        for job in batch:
            self.queued[job.id] = job
            self.seen.add(job.id)
            started, t0 = jobs.now(), time.perf_counter()
            end = _end_of(job, t0, job_limit)
            try:
                with _limited(end):
                    prep = self._prepare(job, started, t0)
            except _Overtime:
                self._overtime(job, job_limit, PREPARING, started, t0)
                continue
            if prep is not None:
                ready.append((job, prep, started, t0, end))
        if not ready:
            return
        _, (module, sent, reporter, step, counts), _, _, _ = ready[0]
        interval = float(getattr(self.core.config.understand, "progress_interval_s", 1) or 1)
        with concurrent.futures.ThreadPoolExecutor(max_workers=limit) as pool, \
                _Ticker(self, reporter, f"{step} ({len(ready)} checks out)", interval, counts):
            futures = [pool.submit(self._threaded, p[0], p[1], end) for _, p, _, _, end in ready]
            answers = [f.result() for f in futures]
        for (job, (module, sent, reporter, _step, _counts), started, t0, end), got in zip(
                ready, answers, strict=True):
            if got[0] == "err" and _past(end):
                self._overtime(job, job_limit, ASKING, started, t0, got[2])
                continue
            # an earlier answer of the batch may have changed the logs (a kind that settles
            # its own job says stale_check = False)
            if got[0] == "ok" and getattr(module, "stale_check", True):
                try:
                    now = module.recompute(self.core, sent)
                except Exception:  # noqa: BLE001 - execute reports it
                    now = None
                if now is None or files.canonical(now) != files.canonical(sent.inputs):
                    self.execute(job, jobs.now(), time.perf_counter())
                    continue
            self._conclude(module, sent, reporter, got, started, t0)
        self._clear(ready[0][1][2])

    def _carried(self, reporter: Any) -> tuple[int, int]:
        """The count a pass of many jobs (the backlog) left on the line a moment ago, so the
        next job goes on from it instead of starting the count again."""
        shown = files.progress_from_json(files.read_json(reporter.path))
        if shown is None or not self._midway(shown, reporter.kind):
            return 0, 0
        return shown.done, shown.total

    @staticmethod
    def _midway(shown: Any, kind: str) -> bool:
        if shown.state != "running" or shown.kind != kind or not 0 <= shown.done < shown.total:
            return False
        try:
            age = time.time() - calendar.timegm(time.strptime(shown.updated, "%Y-%m-%dT%H:%M:%SZ"))
        except (TypeError, ValueError):
            return False
        return age < MIDWAY_S

    def _clear(self, reporter: Any) -> None:
        """The line goes when the job ends, unless the job's own ``apply`` left an end line
        (state done, words in the step) or a count of a pass with more jobs to run: those are
        for the status line to show."""
        shown = files.progress_from_json(files.read_json(reporter.path))
        if shown is not None and shown.state == "done" and shown.step:
            return
        if shown is not None and self._midway(shown, reporter.kind):
            return
        with contextlib.suppress(OSError):
            reporter.path.unlink()

    def _replace_older(self, waiting: list[Job]) -> list[Job]:
        """Of the waiting jobs of a kind in ``LATEST_ONLY``, only the newest runs: the older
        ones are closed as replaced, no failure (report-4aae9912: a waiting tidy is a model call
        the newer one makes again, since tidy reads everything from the logs when it runs)."""
        from iaso.understand.queue import CLOSED

        newest: dict[str, Job] = {}
        for job in waiting:
            if job.kind in LATEST_ONLY and (job.kind not in newest or (
                    job.created, job.id) > (newest[job.kind].created, newest[job.kind].id)):
                newest[job.kind] = job
        needed = {j.needs for j in waiting if j.needs}
        out: list[Job] = []
        for job in waiting:
            if job.kind not in newest or job is newest[job.kind] or job.id in needed:
                out.append(job)
                continue
            at = jobs.now()
            jobs.write_result(self.root, self.session, JobResult(
                job=job.id, status="error", started=at, finished=at, error=JobError(
                    CLOSED, f"replaced by the newer {job.kind} job {newest[job.kind].id}")))
            ledger.record(self.root, self.session, job.id)
        return out

    def run(self, job_id: str | None, leave: Callable[[], bool] | None = None) -> list[str]:
        self.report_unledgered()
        # a finished job is skipped by process() anyway: only the unfinished ones are read
        self.queued = {j.id: j for j in jobs.pending(self.root, self.session)}
        if job_id is not None:
            for job in [self.queued[job_id]] if job_id in self.queued else []:
                self.process(job)
            return self.ran
        # the queue is read again before each job: an answer queued meanwhile goes before the
        # backlog pass's remaining jobs (jobs.queued sorts those last)
        seen: set[str] = set()
        limit = int(self.core.config.understand.parallel_calls)
        while True:
            if leave is not None and leave():
                break            # the session ended or the worker is old: the rest stays queued
            waiting = self._replace_older(
                [j for j in jobs.pending(self.root, self.session) if j.id not in seen])
            if not waiting:
                break
            waiting.sort(key=lambda j: j.kind in UNLIMITED)     # a fix once nothing else waits
            # report-470898e5: a record another process changed meanwhile is read as it is now
            self.core.store.invalidate()
            if limit > 1 and len(batch := self._batch(waiting, limit)) > 1:
                seen.update(j.id for j in batch)
                try:
                    self._run_batch(batch, limit)
                finally:    # as after a single job: a worker ended now leaves nothing unsaved
                    commit_records(self.core.root)
                continue
            job = waiting[0]
            seen.add(job.id)
            self.queued[job.id] = job
            self.process(job)
        return self.ran


class Worker(_Pass):
    """A session's worker pass without the lock (the lock is the caller's)."""

    def __init__(self, core: Any, session: str, token: str = "") -> None:
        super().__init__(core, session, token)


def _run_locked(core: Any, session: str, token: str, job_id: str | None) -> list[str]:
    return _Pass(core, session, token).run(job_id)


def run_once(core: Any, session: str, job_id: str | None = None) -> list[str]:
    """Run the queued jobs of the session in the worker's order (or the one job given and its
    ``needs``); the ids run. Nothing runs when another live worker holds the session."""
    if core is None:
        return []
    root = Path(core.root)
    token = acquire(root, session)
    if token is None:
        return []
    try:
        with _beating(root, session, token):
            return _run_locked(core, session, token, job_id)
    finally:
        release(root, session, token)


def run_loop(core: Any, session: str, *, stay: bool = False) -> None:
    """Run jobs until none is left (the worker's loop). The lock is let go before the last look
    at the queue, so a job queued as the worker leaves starts a worker of its own.

    With ``stay`` (the detached worker) it does not go when the queue is empty: it lets the
    lock go and waits for the session's next work, until the session ends. A session then has
    one background process, which also does what its hooks leave (``do_asked``), instead of
    one process for each hook and job, each left behind when it ended with nothing to collect
    it (report-1619d3a3). Every process this worker started is waited for before it goes."""
    if core is None:
        return None
    root = Path(core.root)
    here: _Present | None = None
    if stay:
        here = _Present(root, session)
        if not here.claim():
            return None         # the session has its waiting worker
    children: list[Any] = []
    leave = _Leave(root, session)
    from iaso import gitfolder

    try:
        with gitfolder.serving(root) if stay else contextlib.nullcontext():
            _loop(core, session, here, children, leave)
    finally:
        if here is not None:
            here.drop()     # a hook now starts a new worker: no request waits on the reaping
            if not leave.why and jobs.pending(root, session):
                start_detached(root, session)   # SR-530: queued while this worker's mark stood
        do_asked(root, session, children)   # what a hook asked as this worker was leaving
        if children:
            proclist.touch(job="children")  # waiting on its own processes: not a silent one
        _reap(children, CHILD_WAIT_S)
    return None


def _reopened(core: Any) -> Any:
    """A fresh core for the work that came after a wait: nothing read before it is kept."""
    try:
        from iaso.api import open_core

        return open_core(Path(core.root))
    except Exception:  # noqa: BLE001 - the one at hand still works
        return core


def _loop(core: Any, session: str, here: _Present | None, children: list[Any],
          leave: _Leave | None = None) -> None:
    root = Path(core.root)
    from iaso.hosts.claude_code.hookio import no_links_out
    from iaso.understand.summary import AFTER_STOP, after_stop

    idle_looks = 0
    leave = leave or _Leave(root, session)
    while True:
        no_links_out(root, session)
        signs = _signs(root, session)       # before the look: work that comes during it shows
        do_asked(root, session, children)
        token = acquire(root, session)
        busy = token is None
        ran: list[str] = []
        if token is None:
            if here is None:
                return None
            # a command runs the session's jobs itself: this worker looks again when it is done
        else:
            try:
                with _beating(root, session, token):
                    try:
                        # SR-375: what a turn end left for the background, under the lock (done
                        # outside it, each turn end met no lock and started one more worker);
                        # looked at on every pass, since a stop that found this worker holding
                        # the lock started no worker of its own
                        if not leave():
                            after_stop(core, session)
                    except Exception:  # noqa: BLE001 - the jobs still run
                        pass
                    ran = [] if leave() else _Pass(core, session, token).run(None, leave)
            finally:
                release(root, session, token)
                forget = getattr(core, "forget_log", None)
                # the worker lives long: no pass keeps the log (report-30e224a3)
                if forget is not None:
                    forget()
        left = bool(jobs.pending(root, session)
                    or (files.session_dir(root, session) / AFTER_STOP).exists()
                    or _asked(root, session))
        staying = here is not None and not here.lost
        if leave():
            # report-f27227a7: an ended session's worker goes and leaves its queue
            return None
        if ran:
            idle_looks = 0
        elif here is None:
            if idle_looks >= 3 or not left:
                return None
            idle_looks += 1
            time.sleep(0.2)
        elif not staying:
            return None         # another worker waits for this session
        elif busy:
            time.sleep(WAIT_LOOK_S)
        elif left and idle_looks < 3:
            idle_looks += 1
            time.sleep(0.2)
        else:
            if not _wait_for_work(root, session, signs, here, leave, children):
                # the lock is free here: a job queued as the quiet spell ended still runs
                if leave() or not jobs.pending(root, session):
                    return None
            idle_looks = 0
            core = _reopened(core)
