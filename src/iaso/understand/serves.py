"""The serves job kind (SR-201): does a commit work for the requirements its trailer names? The
commit only queues the reading; the Haiku level reads the message, the files and the start of the
change next to each rule, and the agent is told at its next message of a rule the commit has
nothing to do with (owner, 1 January 2027: 1 false alarm in 49 where the decision model, given the
file names, gave 20). A hint: nothing is logged, held or asked."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from iaso.contracts import Applied, Job
from iaso.understand import files

kind = "serves"
SCHEMA_ID = "serves.v1"
schema: Mapping[str, Any] = json.loads(
    (Path(__file__).resolve().parent / "schemas" / "serves.json").read_text(encoding="utf-8"))
CHANGE_MAX = 6000       # characters of the change shown: what it was measured with
RULE_MAX = 4000


def build(core: Any, session: str, **context: Any) -> Job | None:
    from iaso.understand.judge import record_text

    index, paths = core.index(), list(context.get("paths") or ())
    wanted = [i for i in context.get("ids") or () if i in index
              and index[i].kind == "requirement"]
    if not wanted or not paths:
        return None
    return files.make_job(kind, session, SCHEMA_ID, {
        "commit": {"message": str(context.get("message") or "")[:CHANGE_MAX],
                   "files": _staged(core, paths, "--stat"), "change": _staged(core, paths)},
        "rules": [{"id": i, "text": record_text(index[i])[:RULE_MAX]} for i in wanted]})


def _staged(core: Any, paths: Sequence[str], *how: str) -> str:
    """The commit being written: its change, or with ``--stat`` its files; no file that may hold
    a secret."""
    from iaso.judgment.state import is_secret_path

    shown = [f":(literal){p}" for p in paths if not is_secret_path(p)][:500]
    if not shown:
        return ""
    done = subprocess.run(["git", "diff", "--cached", "--no-color", "--no-ext-diff", *how, "--",
                           *shown], cwd=core.root, capture_output=True)
    return done.stdout.decode("utf-8", "replace")[:CHANGE_MAX]


def recompute(core: Any, job: Job) -> Mapping[str, Any] | None:
    return job.inputs       # the commit as it was written: no later change is part of it


def describe(job: Job) -> str:
    return "reading what a commit works for"


def apply(core: Any, job: Job, answer: Mapping[str, Any]) -> Applied:
    from iaso.understand import worker

    asked = {r["id"] for r in job.inputs["rules"]}
    off = [str(r["id"]) for r in answer["rules"]
           if r["label"] == "unrelated" and r["id"] in asked]
    if off:
        title = str(job.inputs["commit"]["message"]).strip().split("\n")[0][:80]
        worker.say(Path(core.root), job.session, f'iaso: warning: the commit "{title}" names '
                   f"{', '.join(off)} but seems to have nothing to do with it; if so, name the "
                   "right rule in the next commit")
    return Applied(job=job.id)
