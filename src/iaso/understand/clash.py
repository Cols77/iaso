"""The clash job kind (SR-237): can a requirement just written be followed together with every live
one? The capture itself reads only the nearest by words, which found none of 21 planted clashes; the
decision model reads all of them, in the background, and the agent hears the likeliest few with its
next message. A hint: nothing is logged, held or asked, and no step waits for it."""

from __future__ import annotations

import contextlib
import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from iaso import query
from iaso.contracts import Applied, Job
from iaso.understand import files
from iaso.understand.verdict import Cascaded

kind = "clash"
SCHEMA_ID = "clash.v1"
schema: Mapping[str, Any] = json.loads(
    (Path(__file__).resolve().parent / "schemas" / "clash.json").read_text(encoding="utf-8"))
# Measured on 2 January 2027 against 360 live rules, the bar picked on one half of the cases and
# tried on the other: the clashing rule is told for 13 of 21 planted ones, with half a false line a
# new rule, and for 1 of 15 recent rules without a clash.
BAR, TOLD = 0.7, 3
RULE_MAX = 900      # characters of a rule the model is shown: what it was measured with


def build(core: Any, session: str, **context: Any) -> Job | None:
    """One job a requirement: a capture of many would run past a job's time limit."""
    inputs = _inputs(core, str(context.get("record") or ""))
    return inputs and files.make_job(kind, session, SCHEMA_ID, inputs)


def queue_for_capture(core: Any, ids: Iterable[str]) -> None:
    from iaso.stale import current_session
    from iaso.understand import queue

    session = current_session(core.root)
    for rid in ids:
        if job := build(core, session, record=rid):
            queue.enqueue(core, job)


def _inputs(core: Any, rid: str) -> dict[str, Any] | None:
    index = core.index()
    if rid not in index or index[rid].kind != "requirement" or rid in query.retired_ids(index):
        return None
    return {"record": rid, "text": _text(index[rid])}


def recompute(core: Any, job: Job) -> Mapping[str, Any] | None:
    return _inputs(core, job.inputs["record"])


def describe(job: Job) -> str:
    return f"reading {job.inputs['record']} against every requirement"


def _text(record: Any) -> str:
    return " ".join(f"{record.title}. {record.fields.get('statement') or ''}".split())[:RULE_MAX]


def _others(index: Mapping[str, Any], rid: str) -> dict[str, str]:
    """The live requirements ``rid`` is read against: not those a decision of its own intent
    already settled."""
    def to(record: Any, how: str) -> set[str]:
        return {k.target.record for k in record.links if k.kind == how and k.target.record}

    mine = {rid} | to(index[rid], "derives_from")
    skip = {rid} | query.retired_ids(index)
    for record in index.values():
        if record.kind == "decision" and to(record, "derives_from") & mine:
            skip |= to(record, "decides")
    return {r.id: _text(r) for r in index.values() if r.kind == "requirement" and r.id not in skip}


def cascade(core: Any, job: Job, guard: Any = None, **_: Any) -> Cascaded:
    from iaso.judgment import JudgmentUnavailable, get_backend
    from iaso.judgment.decider import DeciderBackend
    from iaso.understand import dispatch

    found: dict[str, float] = {}
    # shortcut: a model that cannot be reached loses this hint (the capture says it was not there);
    # a job that waits for it would be tried again and told as a failed check
    with contextlib.suppress(JudgmentUnavailable):
        judge = get_backend(core, hook=False)
        if isinstance(judge, DeciderBackend):
            if guard is not None:
                judge.client = dispatch.Unlocked(judge.client, guard, "judge")
            found = judge.clashes(job.inputs["text"],
                                  _others(core.index(), job.inputs["record"]))
    likely = sorted(found, key=found.__getitem__, reverse=True)[:TOLD]
    return Cascaded({"rules": [{"id": i, "p": found[i]} for i in likely if found[i] >= BAR]},
                    "decision-model")


def apply(core: Any, job: Job, answer: Mapping[str, Any]) -> Applied:
    from iaso.understand import worker

    index, new = core.index(), job.inputs["record"]
    named = [f"{r['id']} ({index[r['id']].title})" for r in answer["rules"] if r["id"] in index]
    if named:
        worker.say(Path(core.root), job.session, f"iaso: only a hint: {new} may clash with "
                   f"{'; '.join(named)}. Read them: where both can't be followed, replace or "
                   "reword the one the owner's request settles; else leave them")
    return Applied(job=job.id)
