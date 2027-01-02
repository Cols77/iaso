"""SR-661: the issues people open on iaso's GitHub page, read by a session the owner said yes to.

A new session looks once, in the background, whether there are issues nobody checked, and asks
the owner whether it should look at them; never while another open session is at it. On their
yes each is checked by an agent that only reads and becomes a case file at once, so no issue is
read twice: closed with why when it is no defect, else ``offered``: no run starts on it
(``caseflow.held_by``) until the owner says yes to the one question about all of them. iaso
writes nothing on GitHub, and the issue's own text is kept nowhere."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from iaso import debug, selfdebug, timebox
from iaso.contracts import Applied, DispatchError, Job
from iaso.understand import files, jobs
from iaso.understand.verdict import Cascaded, Waiting

__all__ = ["Waiting", "apply", "build", "cascade", "describe", "kind", "recompute", "schema"]

kind = "issues"
stale_check = False
SCHEMA_ID = "issues.v1"
schema: dict[str, Any] = {"id": SCHEMA_ID, "type": "object", "required": ["state"],
                          "properties": {"state": {"type": "string"},
                                         "new": {"type": "array", "items": {"type": "integer"}}}}
VERDICTS = ("defect", "not-a-defect", "unclear", "suspicious")
READ_SCHEMA = {"type": "object", "required": ["verdict", "what", "why"],
               "additionalProperties": True,
               "properties": {"verdict": {"type": "string", "enum": list(VERDICTS)},
                              **{k: {"type": "string"} for k in ("what", "cause", "steps", "why")}}}
CASE = "github-issue"       # the case's kind
LOOK, NOT_NOW = "Yes, look at them (Recommended)", "Not now"
BODY_MAX = 8000


def queue_look(core: Any, session: str) -> None:
    """At the start of a session in iaso's own repository: see whether issues wait."""
    from iaso.understand import queue

    if session and selfdebug._own(Path(core.root)):
        queue.enqueue(core, build(core, session))


def queue_read(core: Any, session: str) -> None:
    """Queue the check, once the owner said yes to this session's question."""
    from iaso.understand import queue

    root = Path(core.root)
    if (ask := _question(root, session)) and not _taken(root, session) \
            and selfdebug.picked(core, {"question": ask})[0] == LOOK:
        queue.enqueue(core, build(core, session, step="read"))


def ask_look(root: Path, session: str, answered: Callable[[dict[str, Any]], bool],
             every: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """Whether this session should look at the issues nobody checked; None when another does."""
    ask = _question(root, session, every)
    return None if ask is None or answered({"question": ask}) or _taken(root, session) else ask


def unseen(root: Path, session: str, every: list[dict[str, Any]] | None = None) -> int:
    """How many open issues nobody looked at, as this session's own check found them."""
    found = jobs.result(root, session, build(None, session).id) if session else None
    new = (found.answer or {}).get("new") if found and found.status == "ok" else None
    known = {str(r["id"]) for r in (debug.all_cases(root) if every is None else every)} \
        if new else set()
    return sum(f"github-{n}" not in known for n in new or ())


def _question(root: Path, session: str,
              every: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    left = unseen(root, session, every)
    return {"session": session, "here": True,
            "question": "Some issues opened on IASO's GitHub page have not been looked at yet. "
                        "Should this session look at them?",
            "options": [{"label": LOOK, "description":
                         f"{left} to check, in the background, by an agent that can only read. "
                         "You are then asked which real defects to fix; nothing is written on "
                         "GitHub. Recommended: nobody is on them."},
                        {"label": NOT_NOW, "description": "This session does not ask again; the "
                                                          "next new session does."}]
            } if left else None


def _taken(root: Path, session: str) -> bool:
    """Whether another open session is checking the issues now."""
    from iaso import coordinator

    job = build(None, "", step="read").id
    for home in debug._homes(root):
        for path in files.session_dir(home, session).parent.glob(f"*/jobs/{job}.json"):
            other = path.parent.parent.name
            done = jobs.result(home, other, job)
            if other != session and not (done and done.status == "ok") \
                    and not coordinator.ended(root, other):
                return True
    return False


def build(core: Any, session: str, **context: Any) -> Job:
    return files.make_job(kind, session, SCHEMA_ID, {"step": context.get("step") or "look"})


def recompute(core: Any, job: Job) -> dict[str, Any] | None:
    """Nothing outside iaso's own repository, whatever the job file says."""
    return dict(job.inputs) if selfdebug._own(Path(core.root)) else None


def describe(job: Job) -> str:
    return "reading issues on iaso's GitHub page"


def apply(core: Any, job: Job, answer: Any) -> Applied:
    return Applied(job=job.id)


def fetch() -> list[dict[str, Any]]:
    """The open issues, oldest first; raises when GitHub cannot be read."""
    gh = shutil.which("gh")
    if gh is None:
        raise OSError("the gh command was not found")
    done = subprocess.run([gh, "issue", "list", "-R", selfdebug.ISSUES_REPO, "--state", "open",
                           "--limit", "100", "--json", "number,title,body"],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    if done.returncode:
        raise OSError((done.stderr.strip().splitlines() or ["gh failed"])[-1])
    return sorted(json.loads(done.stdout or "[]"), key=lambda i: int(i["number"]))


def unread(root: Path, guard: Any = None) -> list[dict[str, Any]]:
    with selfdebug._out(guard):
        issues = fetch()
    known = {str(r["id"]) for r in debug.all_cases(root)}
    return [i for i in issues if f"github-{int(i['number'])}" not in known]


def read(core: Any, session: str, reader: Callable[..., dict[str, Any]] | None = None,
         guard: Any = None) -> str:
    """Check the new issues, each kept as soon as it is read; returns how it ended, in words."""
    root = Path(core.root)
    reader = reader or selfdebug.FixerDispatcher(
        agent="issuereader", schema=READ_SCHEMA, mode="default", tools=selfdebug.READ_ONLY,
        session=session, root=root)
    new = unread(root, guard)
    _, model = selfdebug._first_model(core.config, None, core.root)
    whole = timebox.left()
    for n, issue in enumerate(new):
        if n and whole and (timebox.left() or 0) < whole / 2:
            # SR-451: the job ends within its limit; what was read is kept, the rest waits
            raise Waiting(f"{n} of {len(new)} read, the rest next time")
        given = {"number": int(issue["number"]), "title": str(issue.get("title") or "")[:300],
                 "body": str(issue.get("body") or "")[:BODY_MAX]}
        try:
            with selfdebug._out(guard):
                said = reader(round=0, worktree=root, model=model, previous=[], issue=given)
        except Exception as exc:  # noqa: BLE001 - one issue that breaks stops no other
            if selfdebug._limit(exc) == "machine":
                # the job waits and goes on with the rest when the limit is over
                raise Waiting(f"{n} of {len(new)} read, then a limit was met") from exc
            if timebox.left() == 0:
                raise DispatchError("timeout", f"reading issue #{given['number']}") from exc
            continue
        if said.get("verdict") in VERDICTS:
            _keep(root, given["number"], said, session)
    return f"{len(new)} read"


def _keep(root: Path, number: int, said: dict[str, Any], session: str) -> None:
    said = {k: " ".join(str(said.get(k) or "").split())[:400] for k in READ_SCHEMA["properties"]}
    now = round(time.time(), 3)
    row = {"id": f"github-{number}", "kind": CASE, "target": f"#{number}", "session": session,
           "detail": said["what"] or f"issue #{number}", "filed_by": "GitHub", "opened": now,
           "since": now, "symptom": f"{CASE} {number}",
           "log": f"Checked from https://github.com/{selfdebug.ISSUES_REPO}/issues/{number}, in "
                  f"the reader's own words.\nHow to see it: {said['steps'] or 'not said'}\n"
                  f"Cause it names: {said['cause'] or 'none'}"}
    if said["verdict"] == "defect":
        row.update(state="open", stage="owner", offered=True)
    else:
        why = said["why"] or "no reason given"
        row.update(state="resolved", closed=f"{said['verdict'].replace('-', ' ')}: {why}")
    debug._write_case(root, row)


def cascade(core: Any, job: Job, guard: Any = None, **context: Any) -> Cascaded:
    from iaso.judgment import notice_once

    try:
        if job.inputs.get("step") == "read":
            return Cascaded({"state": read(core, job.session, guard=guard)}, kind)
        new = [int(i["number"]) for i in unread(Path(core.root), guard)]
        return Cascaded({"state": f"{len(new)} new", "new": new}, kind)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        # nothing waits for it: the next new session looks again (SR-661 EX-4)
        why = " ".join(str(exc).split())[:200]
        line = notice_once(Path(core.root), "github-issues", "iaso: the issues on iaso's GitHub "
                           f"page could not be read ({why}); nothing waits for them, and the "
                           "next new session looks again") or ""
        return Cascaded({"state": f"not read: {why}"}, kind, line=line)
