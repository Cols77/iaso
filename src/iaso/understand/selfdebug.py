"""The selfdebug job kind (SR-326): the self-debug workflow of one debug case, run by the
worker in the background. No dispatcher answers it: ``cascade`` runs ``iaso.selfdebug.fix``
(its fixer is the model call) and ``Waiting`` holds the job when no judge can be reached."""

from __future__ import annotations

from typing import Any

from iaso import debug, selfdebug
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
    return files.make_job(kind, session, SCHEMA_ID, {"case": case}) if case else None


def recompute(core: Any, job: Job) -> dict[str, Any] | None:
    """Nothing left to do once the case is resolved (or no longer exists)."""
    return dict(job.inputs) if any(c["id"] == job.inputs.get("case")
                                   for c in debug.open_cases(core.root)) else None


def describe(job: Job) -> str:
    return "fixing a defect in iaso"


def cascade(core: Any, job: Job, guard: Any = None, **context: Any) -> Cascaded:
    case = next(c for c in debug.open_cases(core.root) if c["id"] == job.inputs["case"])
    out = selfdebug.fix(core, case, guard=guard)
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
