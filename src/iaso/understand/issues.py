"""SR-661: the issues people open on iaso's GitHub page, read while a coordinator works.

At the coordinator's turn, at most once an hour, one background job fetches the open issues and
has each new one checked by an agent that only reads. Each becomes a case file at once, so no
issue is read twice: closed with why when it is no defect, else ``offered``: no run starts on it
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

from iaso import debug, selfdebug
from iaso.contracts import Applied, Job
from iaso.understand import files, jobs
from iaso.understand.verdict import Cascaded, Waiting

__all__ = ["Waiting", "apply", "build", "cascade", "describe", "kind", "recompute", "schema"]

kind = "issues"
stale_check = False
SCHEMA_ID = "issues.v1"
schema: dict[str, Any] = {"id": SCHEMA_ID, "type": "object", "required": ["state"],
                          "properties": {"state": {"type": "string"}}}
VERDICTS = ("defect", "not-a-defect", "unclear", "suspicious")
READ_SCHEMA = {"type": "object", "required": ["verdict", "what", "why"],
               "additionalProperties": True,
               "properties": {"verdict": {"type": "string", "enum": list(VERDICTS)},
                              **{k: {"type": "string"} for k in ("what", "cause", "steps", "why")}}}
CASE = "github-issue"       # the case's kind
AT_ONCE = 5                 # shortcut: the rest at the next hour; raise it if issues pile up
BODY_MAX = 8000


def queue_read(core: Any, session: str) -> None:
    """Queue this hour's look, at a turn of the coordinator in iaso's own repository."""
    from iaso import coordinator
    from iaso.understand import queue

    root = Path(core.root)
    if not session or coordinator.named(root) != session or not selfdebug._own(root):
        return
    job = build(core, session)
    if not jobs.job_path(root, session, job.id).exists():
        queue.enqueue(core, job)


def build(core: Any, session: str, **context: Any) -> Job:
    return files.make_job(kind, session, SCHEMA_ID,
                          {"hour": time.strftime("%Y-%m-%dT%H", time.gmtime())})


def recompute(core: Any, job: Job) -> dict[str, Any] | None:
    return dict(job.inputs)


def describe(job: Job) -> str:
    return "reading new issues on iaso's GitHub page"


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


def read(core: Any, session: str, reader: Callable[..., dict[str, Any]] | None = None,
         guard: Any = None) -> str:
    """Check the new issues, each kept as soon as it is read; returns how it ended, in words."""
    root = Path(core.root)
    reader = reader or selfdebug.FixerDispatcher(
        agent="issuereader", schema=READ_SCHEMA, mode="default", tools=selfdebug.READ_ONLY,
        session=session, root=root)
    with selfdebug._out(guard):
        issues = fetch()
    known = {str(r["id"]) for r in debug.all_cases(root)}
    new = [i for i in issues if f"github-{int(i['number'])}" not in known]
    _, model = selfdebug._first_model(core.config, None)
    for n, issue in enumerate(new[:AT_ONCE]):
        given = {"number": int(issue["number"]), "title": str(issue.get("title") or "")[:300],
                 "body": str(issue.get("body") or "")[:BODY_MAX]}
        try:
            with selfdebug._out(guard):
                said = reader(round=0, worktree=root, model=model, previous=[], issue=given)
        except Exception as exc:  # noqa: BLE001 - one issue that breaks stops no other
            if selfdebug._limit(exc) == "machine":
                return f"{n} of {len(new)} read, then a limit was met"
            continue
        if said.get("verdict") in VERDICTS:
            _keep(root, given["number"], said, session)
    return f"{len(new)} new"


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
        return Cascaded({"state": read(core, job.session, guard=guard)}, kind)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        # nothing waits for it: the next hour looks again (SR-661 EX-4)
        why = " ".join(str(exc).split())[:200]
        line = notice_once(Path(core.root), "github-issues", "iaso: the issues on iaso's GitHub "
                           f"page could not be read ({why}); nothing waits for them, and iaso "
                           "looks again later") or ""
        return Cascaded({"state": f"not read: {why}"}, kind, line=line)
