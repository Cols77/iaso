"""SR-469 EX-1 (DEC-646): a conflict whose versions say the same thing in other words is settled
by iaso itself: main's wording is kept (whichever side main is in the merge) and the other
wording is noted on the record. A judge reads by meaning (no word rules); a difference in an
example or a decision's answer, an unreachable judge or a doubt leaves the conflict open for the
owner. Where the owner is not asked (``levels``), a second reading may apply the agent's
combined version."""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from iaso import levels
from iaso.contracts import IntentConflict, Job
from iaso.let_through import BY

KIND = "samemeaning"
KEEPS = "keepsboth"
NEVER = ("chosen", "body")   # a decision's answer; the notes are merged by text


def _says(dispatcher: Any, kind: str, answer_key: str, inputs: dict[str, Any]) -> bool:
    """The judge's plain yes to ``kind``'s one question; anything else is a no."""
    from iaso.understand import agents
    from iaso.understand import schema as schema_check

    digest = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode("utf-8")).hexdigest()
    schema = json.loads((Path(__file__).resolve().parent.parent / "understand" / "schemas"
                         / f"{kind}.json").read_text(encoding="utf-8"))
    job = Job(id=f"{kind}-{digest[:16]}", kind=kind, schema=schema["id"], inputs=inputs)
    answer = dict(dispatcher.run(job, system=agents.load(kind),
                                 user=json.dumps(inputs, ensure_ascii=False, indent=1),
                                 schema=schema, on_step=lambda step: None))
    return not schema_check.problems(answer, schema) and answer.get(answer_key) is True


def _fixed(value: Any) -> Any:
    """What a combined version may not touch in ``value``: everything but plain wording. An
    example's id and the owner's quote in it are not wording."""
    if isinstance(value, dict):
        return {k: v for k, v in value.items() if k not in ("given", "when", "then", "criterion")}
    plain = isinstance(value, str) or (isinstance(value, list)
                                       and all(isinstance(v, str) for v in value))
    return type(value) if plain else [value]


def _parts(value: Any, ends: str) -> list[str]:
    """``value``'s words cut after each of ``ends``; an example's or a list's texts one by one."""
    texts = [value] if isinstance(value, str) else \
        [str(v) for v in (value.values() if isinstance(value, dict) else value or [])]
    return [p for t in texts for p in re.split(rf"(?<=[{ends}])\s+", " ".join(t.split())) if p]


def _changed(base: Any, side: Any) -> list[dict[str, str]]:
    """The sentences one branch changed: ``was`` (empty: added) and ``now`` (empty: removed)."""
    old, new = _parts(base, ".;:"), _parts(side, ".;:")
    return [{"was": " ".join(old[i:j]), "now": " ".join(new[k:m])}
            for op, i, j, k, m in difflib.SequenceMatcher(None, old, new, False).get_opcodes()
            if op != "equal"]


def lost(versions: dict[str, Any], combined: Any) -> list[str]:
    """Each passage of the base that a branch kept and ``combined`` has neither word for word nor in
    a new passage with at least half its words. A branch rewriting a sentence can drop a part of it
    unnoticed, and the judge excuses that now and then: this is checked with no model."""
    def words(text: str) -> set[str]:
        return set(re.findall(r"[\w'-]+", text.casefold()))

    def passages(value: Any) -> list[str]:
        return [p.strip(" .;:,").casefold() for p in _parts(value, ".;:,")]

    base, now = passages(versions.get("base")), " ".join(_parts(combined, ".")).casefold()
    sides = [" ".join(_parts(versions[s], ".")).casefold() for s in ("ours", "theirs")]
    new = [words(p) for p in passages(combined) if p not in base]
    return [p for p in base if p and p not in now and any(p in s for s in sides) and not any(
        len(words(p) & n) >= max(2, len(words(p)) / 2) for n in new)]


def _keeps_inputs(field: str, versions: dict[str, Any], combined: Any) -> dict[str, Any]:
    base, sides = versions.get("base"), {s: versions[s] for s in ("ours", "theirs")}
    return {"field": field, "base": base, **sides, "combined": combined,
            **({f"{s}_changed": _changed(base, v) for s, v in sides.items()} if base else {})}


def combinable(core: Any, conflict: IntentConflict) -> bool:
    """One combined version may settle this clash: where the owner is not asked (``levels``), and
    never for a decision's answer, the notes, the owner's own words or a part one side removed."""
    return levels.level("ask.version", core.root) != levels.BLOCK and bool(conflict.fields) and all(
        n not in (*NEVER, "quote") and v.get("ours") is not None
        and _fixed(v["ours"]) == _fixed(v.get("theirs")) for n, v in conflict.fields.items())


def settle_combined(core: Any, conflict: IntentConflict) -> bool:
    """Apply the agent's combined version when the judge finds, field by
    field, that it keeps everything both sides ask for. A no or no judge: the owner is asked.
    Never where the owner already chose a side (``answer.settling``)."""
    from iaso.awareness.answer import settling
    from iaso.mergedriver import conflicts as cf

    values = (conflict.proposed or {}).get("fields")
    if not isinstance(values, dict) or not combinable(core, conflict) or any(
            _fixed(values.get(n)) != _fixed(v["ours"]) for n, v in conflict.fields.items()) \
            or settling(core, conflict) is not None:
        return False
    try:
        from iaso.understand.dispatch import configured

        dispatcher = configured(core)
        if dispatcher.available() is not None or not all(
                not lost(v, values.get(n)) and _says(dispatcher, KEEPS, "keeps_both", _keeps_inputs(
                    n, v, values.get(n))) for n, v in conflict.fields.items()):
            return False
    except Exception:  # noqa: BLE001 - no judge, no settling: the owner is asked
        return False
    cf.apply_choice(core, conflict, "combined", by=BY)
    return True


def settle(core: Any, conflict: IntentConflict) -> bool:
    """The clash is settled with no question: one meaning in two wordings, or both kept."""
    return _settle_same(core, conflict) or settle_combined(core, conflict)


def _settle_same(core: Any, conflict: IntentConflict) -> bool:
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
        if not all(_says(dispatcher, KIND, "same_meaning",
                         {"field": n, "ours": v["ours"], "theirs": v["theirs"]})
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
