"""The rewordcheck job kind (SR-609 EX-2): the judge checks that the agent's wording of judge
questions (``iaso question reword``) asks the same thing as the questions it covers. When it
does not, the wording goes and the originals are asked in the judge's own words."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from iaso.contracts import Applied, Job
from iaso.understand import files

kind = "rewordcheck"
SCHEMA_ID = "rewordcheck.v1"
schema: Mapping[str, Any] = {
    "id": SCHEMA_ID, "type": "object", "required": ["same"],
    "properties": {"same": {"type": "boolean"}, "why": {"type": "string"}}}


def _inputs(core: Any, session: str, worded: Mapping[str, Any]) -> dict[str, Any] | None:
    from iaso.understand import judge

    covers = set(map(str, worded.get("covers") or ()))
    asked = [{"question": q.get("question"), "options": q.get("options")}
             for q in judge.unanswered_anywhere(core) if q.get("key") in covers]
    if not asked:
        from iaso import questions

        if core.paths.question_store() is not None:
            asked = [{"question": q.get("question") or q["key"], "options": q.get("options")}
                     for q in questions.open_(core.root)
                     if judge.question_key(q["key"]) in covers]
    if not asked:
        return None
    return {"wording": {"key": worded.get("key"), "question": worded.get("question"),
                        "options": worded.get("options")}, "originals": asked}


def build(core: Any, session: str, **context: Any) -> Job | None:
    worded = context.get("worded")
    if core is None or not isinstance(worded, Mapping):
        return None
    inputs = _inputs(core, session, worded)
    return None if inputs is None else files.make_job(kind, session, SCHEMA_ID, inputs)


def check_now(core: Any, job: Job) -> bool | None:
    """SR-609 EX-2: the judge's check before the wording can be shown: True when it asks the
    same thing, False when it asks something else, None when the judge cannot run now (the job
    is then queued, as for any judge that is down)."""
    from iaso.understand import agents, dispatch

    try:
        dispatcher = dispatch.configured(core)
        if dispatcher.available() is not None:
            return None
        answer = dispatcher.run(job, system=agents.load(kind),
                                user=json.dumps(job.inputs, ensure_ascii=False, indent=1),
                                schema=schema, on_step=lambda step: None)
    except Exception:  # noqa: BLE001 - no judge now: the queued job checks it
        return None
    same = answer.get("same") if isinstance(answer, Mapping) else None
    return same if isinstance(same, bool) else None


def recompute(core: Any, job: Job) -> Mapping[str, Any] | None:
    """The inputs rebuilt from the registered wording, the one an answer would bind to, and the
    open questions; None once it is no longer registered. What the job file says of it counts
    for nothing: any program of the project can write one."""
    if core is None:
        return None
    from iaso.understand import judge

    key = (job.inputs.get("wording") or {}).get("key")
    worded = next((w for w in judge.reworded(core.root, job.session) if w.get("key") == key), None)
    # an answer binds by the key: it has to be the key of the words the judge reads
    if worded is None or judge.question_key(worded.get("question")) != key:
        return None
    return _inputs(core, job.session, worded)


def describe(job: Job) -> str:
    return "checking that a reworded question asks the same thing"


def apply(core: Any, job: Job, answer: Mapping[str, Any]) -> Applied:
    if core is not None and recompute(core, job) != job.inputs:
        return Applied(job=job.id)      # registered anew while the judge read the earlier one
    if core is not None and answer.get("same") is True:
        from iaso.understand import judge

        judge.bind_checked(core, job.session, str((job.inputs.get("wording") or {}).get("key")))
    if core is not None and answer.get("same") is False:
        from iaso.understand import judge

        key = str((job.inputs.get("wording") or {}).get("key"))
        judge.drop_reworded(core.root, job.session, key)
        # logged as a withdrawn wording: it closes no question (not in WITHDRAWN_CLOSES)
        judge.withdraw(core, job.session, key, "reword-refused", why=str(answer.get("why") or ""))
    return Applied(job=job.id)
