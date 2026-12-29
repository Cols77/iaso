"""SR-620: the verification plan the owner agrees before the plan gate. One line per live
requirement and per assumption of the intent: what is checked, by what, when. The owner's
changes (made through the question tool) and a probe's result are stored in the loop file; the
plan gate holds while the plan was not shown after its last change."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

BY = ("tests", "probe", "evaluator", "owner")
WHEN = ("before planning", "at build", "before landing")
RUNS_ON = ("this-machine", "cloud-vm", "docker", "unavailable")
BY_WORDS = {"tests": "automated tests", "probe": "a try in the real environment",
            "evaluator": "an independent evaluator", "owner": "you"}
WHEN_WORDS = {"before planning": "before anything is built", "at build": "while it is built",
              "before landing": "before it lands"}
PLAN_YES, PLAN_CHANGE = "Yes, check it this way", "Change a check"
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


def _rows(core: Any, intent: str) -> dict[str, str]:
    """Every line of the plan: id -> default check. The requirements, then every assumption:
    the intent's own labelled ``assumptions`` (``INT-###/A-n``) and the decisions deriving from
    it that carry a check, so no assumption can be left without a line (SR-621)."""
    from iaso.readback import _items
    from iaso.understand.cmd_intent import requirements_of

    index = core.index()
    rows = {rid: str(index[rid].fields.get("check") or index[rid].title)
            for rid in [*requirements_of(core, intent), *assumptions_of(core, intent)]}
    for n, (item_id, text) in enumerate(_items(index[intent].fields.get("assumptions")), start=1):
        rows[f"{intent}/{item_id or f'A-{n}'}"] = text
    return rows


def _line(check: str, held: Mapping[str, Any]) -> dict[str, Any]:
    row = {"check": check, "by": "tests", "when": "at build", **held}
    if row.get("env"):      # SR-622: depends on the real environment, so a probe first
        row.update(by="probe", when="before planning")
    return row


def lines(core: Any, intent: str, data: Mapping[str, Any]) -> list[str]:
    held = (data.get("verification") or {}).get("lines") or {}
    out = []
    for rid, check in _rows(core, intent).items():
        row = _line(check, held.get(rid, {}))
        line = f"{rid}: {row['check']} | by {row['by']} | when {row['when']}"
        if row.get("env") is False:   # said to the owner, who can disagree
            line += " | needs no real environment"
        if row.get("summary"):
            line += f" | saw: {row['summary']} (output: {row.get('output') or 'none'})"
        out.append(line)
    return out


def change(core: Any, intent: str, data: dict[str, Any], rid: str, **fields: Any) -> None:
    if rid not in _rows(core, intent):
        raise ValueError(f"{rid} is no requirement or assumption of {intent}")
    if fields.get("by") and fields["by"] not in BY:
        raise ValueError(f"--by is one of {', '.join(BY)}")
    if fields.get("when") and fields["when"] not in WHEN:
        raise ValueError(f"--when is one of {', '.join(WHEN)}")
    if fields.get("runs_on") and fields["runs_on"] not in RUNS_ON:
        raise ValueError(f"--runs-on is one of {', '.join(RUNS_ON)}")
    row = data.setdefault("verification", {}).setdefault("lines", {}).setdefault(rid, {})
    row.update({k: v for k, v in fields.items() if v or v is False})


def ask_skip(core: Any, intent: str, data: dict[str, Any], rid: str, reason: str,
             cost: str, unchecked: str) -> dict[str, Any]:
    """SR-622: the question-tool question asking to skip a probe; the owner's yes (a logged
    answer to exactly this text) is the only skip."""
    change(core, intent, data, rid)
    text = (f"Skip the probe of {rid} before the plan gate? Why: {reason}. Cost of running it: "
            f"{cost}. What stays unchecked: {unchecked}.")
    data["verification"]["lines"].setdefault(rid, {})["skip"] = text
    return skip_question(text, "Probe skip", (SKIP_YES, "the plan gate passes without this probe"),
                         (SKIP_NO, "run the probe first"))


def skip_question(text: str, header: str, yes: tuple[str, str],
                  no: tuple[str, str]) -> dict[str, Any]:
    """The question-tool question that lets the owner skip a step; only their yes skips it."""
    return {"questions": [{"question": text, "header": header, "multiSelect": False,
                           "options": [{"label": label, "description": what}
                                       for label, what in (yes, no)]}]}


def _skipped(core: Any, row: Mapping[str, Any]) -> bool:
    return bool(row.get("skip")) and answer(core, row["skip"]) == SKIP_YES


def question(core: Any, intent: str, data: Mapping[str, Any]) -> dict[str, Any]:
    """The question-tool question that puts the whole plan to the owner, in their words: one
    line per requirement and assumption (what, by what, when, and what a try showed)."""
    index = core.index()
    held = (data.get("verification") or {}).get("lines") or {}
    rows = []
    for rid, check in _rows(core, intent).items():
        row = _line(check, held.get(rid, {}))
        record = index[rid.split("/")[0]]
        what = str(record.title if record.kind == "requirement" else
                   check if record.kind == "intent" else record.fields.get("question") or check)
        text = what if record.kind == "requirement" else f"Assumed: {what}"
        if row["check"] != what:
            text += f" - check: {row['check']}"
        text += f" ({BY_WORDS[row['by']]}, {WHEN_WORDS[row['when']]})"
        if row.get("summary"):
            text += f" - seen: {row['summary']}"
        rows.append(f"- {text}")
    return {"questions": [{
        "question": "Is this how each thing should be checked?\n" + "\n".join(rows),
        "header": "Checks", "multiSelect": False,
        "options": [{"label": PLAN_YES, "description": "these checks are the plan"},
                    {"label": PLAN_CHANGE, "description": "say which check, and how you want it "
                                                          "checked instead"}]}]}


def answer(core: Any, asked: str, *, session: str = "", since: str = "") -> str | None:
    """The owner's last question-tool answer to exactly ``asked``, in any checkout (a loop opened
    in main keeps its answers in main's log): of ``session`` when named, not before ``since``."""
    from iaso.api import open_core
    from iaso.understand import cmd_intent
    from iaso.understand.judge import question_key
    from iaso.words import events_of

    key = question_key(asked)
    found = [(str(e.at), str(e.payload.get("answer") or ""))
             for n, checkout in enumerate(cmd_intent._checkouts(Path(core.root)))
             for e in events_of(core if n == 0 else open_core(checkout), ("question-answer",))
             if e.payload.get("via") == "question-tool" and not e.payload.get("non_answer")
             and session in ("", e.payload.get("session")) and str(e.at) >= since
             and question_key(str(e.payload.get("question") or "")) == key]
    return sorted(found, key=lambda row: row[0])[-1][1] if found else None   # a tie: the later


def show(core: Any, intent: str, data: dict[str, Any]) -> list[str]:
    shown = lines(core, intent, data)
    asked = question(core, intent, data)
    data.setdefault("verification", {}).update(
        shown=shown, question=asked["questions"][0]["question"])
    return [*shown, json.dumps(asked)]


def unchecked(core: Any, intent: str, data: Mapping[str, Any]) -> list[tuple[str, str]]:
    """SR-621: every assumption of the plan with no result yet, and its check. One the owner let
    go unprobed is settled by their yes."""
    index = core.index()
    held = (data.get("verification") or {}).get("lines") or {}
    out = []
    for rid, check in _rows(core, intent).items():
        record, row = index[rid.split("/")[0]], held.get(rid, {})
        if record.kind == "requirement" or row.get("summary") or _skipped(core, row) \
                or (record.kind == "decision" and record.fields.get("result")):
            continue
        out.append((rid, str(row.get("check") or check)))
    return out


def holds(core: Any, intent: str, data: Mapping[str, Any], session: str) -> list[str]:
    """What keeps the plan gate closed: reasons, empty when the plan is agreed."""
    held = data.get("verification") or {}
    if held.get("shown") is None:
        return ["the verification plan is not agreed: it was never shown to the owner "
                "(iaso intent verify --show)"]
    rows = held.get("lines") or {}
    unsaid = [rid for rid in _rows(core, intent) if core.index()[rid.split("/")[0]].kind
              != "requirement" and rows.get(rid, {}).get("env") is None
              and rows.get(rid, {}).get("by") != "probe"]
    if unsaid:      # SR-622: the agent says it for each assumption, before the owner sees the plan
        return [f"{rid}: say whether this assumption depends on the real environment (a terminal, "
                "another host, another operating system): verify --line <ID> --env, or --no-env"
                for rid in unsaid]
    if held["shown"] != lines(core, intent, data):
        return ["the verification plan is not agreed: it changed since the owner saw it "
                "(iaso intent verify --show)"]
    said = answer(core, held.get("question") or "", session=session)
    if said is None:
        return ["the verification plan is not agreed: the owner has not answered it. Put the "
                "question verify --show prints to them in the question tool, word for word"]
    if said != PLAN_YES:
        return [f"the verification plan is not agreed: the owner answered {said!r}. Make the "
                "change they want (verify --line <ID> --check --by --when), then --show and put "
                "the new question to them"]
    return [f"{rid}: the probe before planning has no recorded result (run it in that "
            "environment itself: for a terminal, one that draws, not output sent to a file)"
            for rid, row in rows.items()
            if (row.get("env") or (row.get("by") == "probe"
                                   and row.get("when", "at build") == "before planning"))
            and (not row.get("summary") or row.get("runs_on") == "unavailable")
            and not _skipped(core, row)]
