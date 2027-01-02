"""The selfdebug job kind (SR-326): the self-debug workflow of one debug case, run by the
worker in the background. No dispatcher answers it: ``cascade`` runs ``iaso.selfdebug.fix``
(its fixer is the model call) and ``Waiting`` holds the job when no judge can be reached."""

from __future__ import annotations

import concurrent.futures
import contextlib
import contextvars
import os
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from iaso import debug, heavy, selfdebug
from iaso.contracts import Applied, Job
from iaso.understand import files
from iaso.understand.verdict import Cascaded, Waiting

__all__ = ["Waiting", "apply", "build", "cascade", "describe", "kind", "recompute", "schema"]

kind = "selfdebug"
stale_check = False     # SR-388: the case settles itself; the worker must not run it again
SCHEMA_ID = "selfdebug.v1"
schema: dict[str, Any] = {"id": SCHEMA_ID, "type": "object", "required": ["state"],
                          "properties": {"state": {"type": "string"},
                                         "branch": {"type": "string"},
                                         "detail": {"type": "string"}}}


def build(core: Any, session: str, **context: Any) -> Job | None:
    case = context.get("case")
    if not case:
        return None
    given = {"case": case}
    if context.get("again"):
        given["again"] = context["again"]
    if context.get("pick"):
        given.update(pick=context["pick"], answer=context.get("answer", ""))
    return files.make_job(kind, session, SCHEMA_ID, given)


def _live(root: Any) -> list[dict[str, Any]]:
    """The cases a run can still do something for: open, or landed and not tried again there."""
    return [c for c in debug.all_cases(root)
            if c.get("state") == "open" or debug.state(c) == debug.LANDED]


def in_codex() -> bool:
    """A fix starts an agent and runs the project's tests. The worker of a Codex session is
    outside Codex's sandbox, and the agent inside it can write the case, the job and the tests:
    the case waits for a session in Claude Code (SR-740)."""
    return os.environ.get("IASO_HOST") == "codex"


FEW = 3     # the fixes of a session that wait or run at one time (SR-659)


def take_up(core: Any, session: str) -> None:
    """Queue the cases marked to be taken up again (``debug._queue_fix``), each once and a few at
    a time, in the order of the list; the rest at a later turn."""
    from iaso import casestate
    from iaso.understand import queue

    if in_codex():
        return
    marked = [c for c in casestate.order(_live(core.root)) if c.get("take_up")]
    results = files.results_dir(core.root, session)
    busy = sum(not (results / p.name).exists()
               for p in files.jobs_dir(core.root, session).glob(f"{kind}-*.json")) if marked else 0
    for case in marked[:max(FEW - busy, 0)]:
        job = build(core, session, case=case["id"], again=case["take_up"])
        debug._update(core.root, [case["id"]], take_up="")
        queue.enqueue(core, job)


def resume_picked(core: Any, session: str) -> list[str]:
    """SR-514: a case waiting at the model chooser whose question the owner answered in their
    session runs again, from the round it waited at, on the model they picked (``pick``). The
    next job is a new one (its inputs name the pick); a case nobody answered stays as it is.
    SR-656: the cases they leave parked run no more; SR-654: an answer about a behaviour gives
    its case the next step; SR-661: an issue of GitHub's they accept is taken up."""
    from iaso import caseflow
    from iaso.understand import issues, queue

    take_up(core, session)
    issues.queue_read(core, session)
    out: list[str] = []
    asked = [case for case in _live(core.root) if case.get("question") or case.get("asked")]
    answers = selfdebug.owner_answers(core) if asked else []   # the log once, not once per case
    for case in asked:
        pick, digest = selfdebug.picked(core, case, answers)
        if pick and debug.state(case) == debug.LANDED:
            caseflow.seen(core.root, case, pick, digest)
        elif pick and case.get("asked"):
            caseflow.answered(core.root, case, pick, digest)
        elif pick and case.get("offered"):
            caseflow.accepted(core.root, case, pick, digest)
        elif pick == caseflow.PARK:
            debug._update(core.root, [case["id"]], parked=True, question=None, waiting="",
                          again=False, consumed=[*(case.get("consumed") or ()), digest])
        elif case.get("question") and pick:
            job = build(core, session, case=case["id"], pick=pick, answer=digest)
            queue.enqueue(core, job)
            out.append(job.id)
    return out


def recompute(core: Any, job: Job) -> dict[str, Any] | None:
    """Nothing left to do once the case is resolved (or no longer exists)."""
    return dict(job.inputs) if any(c["id"] == job.inputs.get("case")
                                   for c in _live(core.root)) else None


def describe(job: Job) -> str:
    return "fixing a defect in iaso"


@contextlib.contextmanager
def _turn(core: Any) -> Iterator[bool]:
    """SR-388: whether this fix may run now: one at a time, whichever session runs it. The
    system drops the lock when its process ends, however it ends."""
    cfg = core.config.debug
    where = Path(cfg.source) if cfg.self_fix and cfg.source else Path(core.root)
    with open(heavy.common_dir(where) / "iaso-fix.lock", "a+b") as fh:
        try:
            if sys.platform == "win32":
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True


def _in_the_background(call: Callable[[], Any]) -> Any:
    """``call`` at low priority, with every program it starts. On Linux the priority is the
    thread's, so the worker's own stays.
    shortcut: on another system the fix keeps the normal priority."""
    def lower() -> None:
        if sys.platform == "linux":
            os.nice(10)     # not 19: the time limits of its test runs still have to be met

    with concurrent.futures.ThreadPoolExecutor(1, initializer=lower) as pool:
        return pool.submit(contextvars.copy_context().run, call).result()


def cascade(core: Any, job: Job, guard: Any = None, **context: Any) -> Cascaded:
    case = next((c for c in _live(core.root) if c["id"] == job.inputs["case"]), None)
    if case is None or (job.inputs.get("pick") and not (
            case.get("question") or case.get("resume_pick"))):
        # settled meanwhile, or an earlier answer already resumed it: nothing to run
        return Cascaded({"state": "closed", "branch": "", "detail": "nothing waits for this pick"},
                        "selfdebug")
    if in_codex():
        if not job.inputs.get("pick"):      # an answer of the owner's is found again there
            debug._update(core.root, [case["id"]], take_up=str(time.time_ns()),
                          waiting="a session in Claude Code: no fix runs from one in Codex")
        return Cascaded({"state": "waiting", "branch": "", "detail":
                         "left for a session in Claude Code"}, "selfdebug")
    with _turn(core) as mine:
        if not mine:
            debug._update(core.root, [case["id"]], stage="turn")
            raise Waiting("another fix is running; this one waits its turn", "")
        return _fixed(core, job, case, guard)


def _fixed(core: Any, job: Job, case: dict[str, Any], guard: Any) -> Cascaded:
    if case.get("stage") == "turn":
        debug._update(core.root, [case["id"]], stage="")
    if job.inputs.get("answer"):    # this answer is taken: it never answers a later wait
        debug._update(core.root, [case["id"]], consumed=[
            *(case.get("consumed") or ()), job.inputs["answer"]])
    pick = {"pick": job.inputs["pick"]} if job.inputs.get("pick") else {}
    out = _in_the_background(lambda: selfdebug.fix(core, case, guard=guard, **pick))
    # report-5777d805: "waiting" (a usage limit, no claude) is no finished job either. Saved as
    # an ok result it never ran again; as a wait it is an uncounted failure that
    # ``queue.retry_failed`` runs again after the host wait (``queue.due``)
    if out.state == "waiting" and out.question:
        # SR-514: the model chooser waits for the owner's pick, not for the host: a rerun with
        # no pick would spend the same model again, so it is a finished job, never retried
        return Cascaded({"state": "waiting", "branch": out.branch, "detail": out.detail[:500]},
                        "selfdebug")
    if out.state in ("held", "waiting"):
        raise Waiting(out.detail, out.line)
    return Cascaded({"state": out.state, "branch": out.branch, "detail": out.detail[:500]},
                    "selfdebug")


def apply(core: Any, job: Job, answer: Any) -> Applied:
    return Applied(job=job.id)
