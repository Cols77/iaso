"""SR-620: the verification plan the owner agrees before the plan gate. One line per live
requirement and per assumption of the intent: what is checked, by what, when. The owner's
changes (made through the question tool) and a probe's result are stored in the loop file; the
plan gate holds while the plan was not shown after its last change."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

BY = ("tests", "probe", "evaluator", "owner")
WHEN = ("before planning", "at build", "before landing")
RUNS_ON = ("this-machine", "cloud-vm", "docker", "unavailable")
SKIP_YES, SKIP_NO = "Yes, skip this probe", "No, the probe must run"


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
    if fields.get("runs_on") and fields["runs_on"] not in RUNS_ON:
        raise ValueError(f"--runs-on is one of {', '.join(RUNS_ON)}")
    row = data.setdefault("verification", {}).setdefault("lines", {}).setdefault(rid, {})
    row.update({k: v for k, v in fields.items() if v})


def ask_skip(core: Any, intent: str, data: dict[str, Any], rid: str, reason: str,
             cost: str, unchecked: str) -> dict[str, Any]:
    """SR-622: the question-tool question asking to skip a probe; the owner's yes (a logged
    answer to exactly this text) is the only skip."""
    change(core, intent, data, rid)
    text = (f"Skip the probe of {rid} before the plan gate? Why: {reason}. Cost of running it: "
            f"{cost}. What stays unchecked: {unchecked}.")
    data["verification"]["lines"].setdefault(rid, {})["skip"] = text
    return {"questions": [{"question": text, "header": "Probe skip", "multiSelect": False,
                           "options": [{"label": SKIP_YES, "description": "the plan gate passes "
                                        "without this probe"},
                                       {"label": SKIP_NO, "description": "run the probe first"}]}]}


def _skipped(core: Any, row: Mapping[str, Any]) -> bool:
    return bool(row.get("skip")) and any(
        e.kind == "question-answer" and e.payload.get("question") == row["skip"]
        and e.payload.get("answer") == SKIP_YES and not e.payload.get("non_answer")
        for e in core.events())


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
            and (not row.get("summary") or row.get("runs_on") == "unavailable")
            and not _skipped(core, row)]
