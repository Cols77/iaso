"""SR-469 EX-1 (DEC-646): a conflict whose versions say the same thing in other words is settled
by iaso itself: main's wording is kept (whichever side main is in the merge) and the other
wording is noted on the record. A judge reads by meaning (no word rules); a difference in an
example or a decision's answer, an unreachable judge or a doubt leaves the conflict open for the
owner."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from iaso.contracts import IntentConflict, Job

KIND = "samemeaning"
NEVER = ("chosen", "body")   # a decision's answer; the notes are merged by text


def _same(core: Any, dispatcher: Any, name: str, ours: str, theirs: str) -> bool:
    from iaso.understand import agents
    from iaso.understand import schema as schema_check

    inputs = {"field": name, "ours": ours, "theirs": theirs}
    digest = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode("utf-8")).hexdigest()
    schema = json.loads((Path(__file__).resolve().parent.parent / "understand" / "schemas"
                         / f"{KIND}.json").read_text(encoding="utf-8"))
    job = Job(id=f"{KIND}-{digest[:16]}", kind=KIND, schema=schema["id"], inputs=inputs)
    answer = dict(dispatcher.run(job, system=agents.load(KIND),
                                 user=json.dumps(inputs, ensure_ascii=False, indent=1),
                                 schema=schema, on_step=lambda step: None))
    return not schema_check.problems(answer, schema) and answer.get("same_meaning") is True


def settle(core: Any, conflict: IntentConflict) -> bool:
    """Keep ours when every conflicting field is a text the judge reads as the same thing."""
    from iaso.mergedriver import conflicts as cf

    fields = conflict.fields
    if not fields or any(n in NEVER or "/" in n or not all(
            isinstance(v.get(s), str) for s in ("ours", "theirs") for v in [fields[n]])
            for n in fields):
        return False
    try:
        from iaso.understand.dispatch import configured

        dispatcher = configured(core)
        if dispatcher.available() is not None:
            return False
        if not all(_same(core, dispatcher, n, str(v["ours"]), str(v["theirs"]))
                   for n, v in fields.items()):
            return False
    except Exception:  # noqa: BLE001 - no judge, no settling: the owner is asked
        return False
    from iaso.boundary.premerge import default_branch_of
    from iaso.mergedriver.merge import main_is_theirs

    # DEC-646: main's wording is kept; git's "ours" is the branch when main is merged into it
    keep, other = (("theirs", "ours") if main_is_theirs(
        conflict.labels, default_branch_of(core.root)) else ("ours", "theirs"))
    label = conflict.labels[0 if other == "ours" else 1]
    note = "\n".join(f"Other wording of {cf.field_name(n)} ({label}): "
                     f"{cf.show_value(n, v.get(other))}" for n, v in fields.items())
    cf.apply_choice(core, conflict, keep, by="iaso-same-meaning")
    record, data, body = cf._read_record(core, conflict)
    kept = body.rstrip("\n") + "\n\n" if body.strip() else ""
    cf._write(core, record, data, kept + note + "\n")
    cf.stage_choice(core, record.path)   # apply_choice staged it before the note: stage again
    return True


def settle_all(core: Any) -> None:
    from iaso.mergedriver import conflicts as cf

    for conflict in cf.open_conflicts(core):
        settle(core, conflict)
