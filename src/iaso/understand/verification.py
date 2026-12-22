"""SR-620: the verification plan the owner agrees before the plan gate. One line per live
requirement and per assumption of the intent: what is checked, by what, when. The owner's
changes (made through the question tool) and a probe's result are stored in the loop file; the
plan gate holds while the plan was not shown after its last change."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

BY = ("tests", "probe", "evaluator", "owner")
WHEN = ("before planning", "at build", "before landing")


def assumptions_of(core: Any, intent: str) -> list[str]:
    """Live decisions deriving from ``intent`` that carry a check (SR-621)."""
    from iaso.query import superseded_ids

    index = core.index()
    gone = superseded_ids(index)
    return sorted(r.id for r in index.values() if r.kind == "decision" and r.id not in gone
                  and r.fields.get("check")
                  and any(link.kind == "derives_from" and link.target.record == intent
                          for link in r.links))


def lines(core: Any, intent: str, data: Mapping[str, Any]) -> list[str]:
    from iaso.understand.cmd_intent import requirements_of

    held = (data.get("verification") or {}).get("lines") or {}
    index = core.index()
    out = []
    for rid in [*requirements_of(core, intent), *assumptions_of(core, intent)]:
        rec = index[rid]
        row = {"check": str(rec.fields.get("check") or rec.title), "by": "tests",
               "when": "at build", **held.get(rid, {})}
        line = f"{rid}: {row['check']} | by {row['by']} | when {row['when']}"
        if row.get("summary"):
            line += f" | saw: {row['summary']} (output: {row.get('output') or 'none'})"
        out.append(line)
    return out


def change(core: Any, intent: str, data: dict[str, Any], rid: str, **fields: str | None) -> None:
    from iaso.understand.cmd_intent import requirements_of

    if rid not in [*requirements_of(core, intent), *assumptions_of(core, intent)]:
        raise ValueError(f"{rid} is no requirement or assumption of {intent}")
    if fields.get("by") and fields["by"] not in BY:
        raise ValueError(f"--by is one of {', '.join(BY)}")
    if fields.get("when") and fields["when"] not in WHEN:
        raise ValueError(f"--when is one of {', '.join(WHEN)}")
    row = data.setdefault("verification", {}).setdefault("lines", {}).setdefault(rid, {})
    row.update({k: v for k, v in fields.items() if v})


def show(core: Any, intent: str, data: dict[str, Any]) -> list[str]:
    shown = lines(core, intent, data)
    data.setdefault("verification", {})["shown"] = shown
    return shown


def holds(core: Any, intent: str, data: Mapping[str, Any]) -> list[str]:
    """What keeps the plan gate closed: reasons, empty when the plan is agreed."""
    held = data.get("verification") or {}
    if held.get("shown") is None:
        return ["the verification plan is not agreed: it was never shown to the owner "
                "(iaso intent verify --show)"]
    if held["shown"] != lines(core, intent, data):
        return ["the verification plan is not agreed: it changed since the owner saw it "
                "(iaso intent verify --show)"]
    return [f"{rid}: the probe before planning has no recorded result"
            for rid, row in (held.get("lines") or {}).items()
            if row.get("by") == "probe" and row.get("when", "at build") == "before planning"
            and not row.get("summary")]
