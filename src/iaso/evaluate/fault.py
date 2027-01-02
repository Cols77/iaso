"""SR-727: what a refused proof is at fault for: the code, unless no correct code could meet one
example as it is worded. The evaluator says so and gives the right wording, a second model of the
Sonnet level reads it and must agree, and iaso corrects that one example itself, once. The agent
that built the work neither says it nor words it, and the owner's own words are theirs to change."""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any

from iaso.config import LEVELS

KIND = "examplefault"
YES = "Yes, change it"
SETTLED = "example-settled"
PARTS = ("given", "when", "then")
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["fault", "why"],
          "properties": {"fault": {"type": "string", "enum": ["code", "example"]},
                         "why": {"type": "string"}}}


def read(workspace: Path) -> dict[str, str]:
    """What the evaluator holds at fault: an example, with its right wording, or the code."""
    try:
        said, _ = json.JSONDecoder().raw_decode(
            (workspace / "verdict.json").read_text(encoding="utf-8").strip())
        return complete(said.get("example_fault")) or complete({"code": said.get("code_fault")})
    except (OSError, ValueError, AttributeError):
        return {}


def complete(said: Any) -> dict[str, str]:
    """``said`` when every part of it is there, or what it says of the ``code``; else empty, as
    nothing usable was named."""
    if not isinstance(said, Mapping):
        return {}
    if isinstance(said.get("code"), str) and said["code"].strip():
        return {"code": " ".join(said["code"].split())}
    kept = {k: str(said.get(k) or "").strip() for k in PARTS}   # as written: its spaces count
    kept |= {k: " ".join(str(said.get(k) or "").split()) for k in ("requirement", "example", "why")}
    return kept if all(kept.values()) else {}


def name(said: Mapping[str, str]) -> str:
    return f"{said['requirement']} {said['example']}" if said else ""


def found(core: Any, verdict: Any, members: Collection[str]) -> tuple[dict[str, str], str]:
    """The fault of a refused proof when it is an example's and may be corrected, else empty. Then
    also why the example the evaluator named is not taken to be at fault: the code is."""
    from iaso.capture.proof import NOT_VERIFIED

    said = verdict.fault
    if verdict.verdict != "not verified" or said.get("requirement") not in members:
        return {}, ""
    record = core.index().get(said["requirement"])
    if record is None or all(e.id != said["example"] for e in record.examples):
        return {}, ""
    against = ("that was said once already, so its wording stands unless the owner changes "
               "it") if any(
        e.kind == NOT_VERIFIED and e.payload.get("example") == name(said)
        for e in core.events()) else _against(core, record, said, verdict.summary)
    return ({}, f"the evaluator held {name(said)} at fault, but {against}") if against \
        else (dict(said), "")


def _against(core: Any, record: Any, said: Mapping[str, str], summary: str) -> str:
    """Why the code is at fault all the same, empty when a model of the Sonnet level says it is
    the example too: a small one alone called a real code fault an example's now and then. With
    nobody there to confirm it the code stays at fault."""
    from iaso.evaluate.proofcheck import subject
    from iaso.understand import agents, dispatch, files

    try:
        dispatcher = dispatch.configured(core, model=LEVELS[1])
        job = files.make_job(KIND, "", f"{KIND}.v1", {
            "requirement": subject(record), "what the evaluator saw": summary,
            "example held at fault": said["example"], "why": said["why"],
            "new wording": {k: said[k] for k in PARTS}})
        answer = dispatcher.run(job, system=agents.load(KIND), schema=SCHEMA,
                                user=json.dumps(job.inputs, ensure_ascii=False, indent=1),
                                on_step=lambda step: None)
        # a free model behind Hermes or OpenRouter is no Sonnet, whatever level was asked for
        small = dispatcher.name in ("hermes", "openrouter") and not any(
            level in dispatcher._served()[1] for level in LEVELS[1:])
    except Exception:  # noqa: BLE001
        return "no second model could confirm it"
    if small:
        return "a free model is not enough to confirm it"
    return "" if answer.get("fault") == "example" else \
        f"a second model did not agree: {' '.join(str(answer.get('why') or '').split())}"


def _question(title: str, example: Mapping[str, Any], said: Mapping[str, str]) -> str:
    return ("The independent check says no program can meet one example of "
            f"\"{title}\", and that example is in your words. Today: given "
            f"{example['given']}; when {example['when']}; then {example['then']}. May it "
            f"become: {_now(said)}? The reason: {said['why']}")


def _now(said: Mapping[str, str]) -> str:
    return "given {given}; when {when}; then {then}".format(**said)


def _put(core: Any, record: Any, said: Mapping[str, str], *drop: str) -> None:
    from iaso.capture.records import rewrite

    rewrite(core, record, {"examples": [
        {**{k: v for k, v in e.items() if k not in drop}, **{k: said[k] for k in PARTS},
         "by": "evaluator"} if e["id"] == said["example"] else dict(e)
        for e in record.fields["examples"]]})


def settle(core: Any, ids: Collection[str]) -> list[str]:
    """Before a check: put in each wording the owner said yes to, to exactly iaso's question. Their
    earlier sentence goes with it. Agents told to write it themselves did not manage to. ``ids``
    as typed, an intent's too; one yes counts once, also when they say the old wording again."""
    from iaso.capture.proof import NOT_VERIFIED
    from iaso.evaluate.proofcheck import grouped
    from iaso.understand import verification

    ids = {r.id for _, members in grouped(core, list(ids)).values() for r in members}
    events, done = list(core.events()), []
    used = {(e.payload.get("example"), e.payload.get("asked")) for e in events
            if e.kind == SETTLED}
    for event in events:
        said = {**(event.payload.get("wording") or {})}
        if event.kind != NOT_VERIFIED or said.get("requirement") not in ids \
                or (name(said), str(event.at)) in used:
            continue
        record = core.index().get(said["requirement"])
        example = next((e for e in record.fields["examples"] if e["id"] == said["example"]),
                       {}) if record else {}
        if example.get("quote") and verification.answer(
                core, _question(record.title, example, said), since=str(event.at)) == YES:
            _put(core, record, said, "quote")
            core.log_append("events", SETTLED, {"record": record.id, "example": name(said),
                                                "asked": str(event.at)})
            done.append(f"iaso: {name(said)} now has the wording the owner said yes to: "
                        f"{_now(said)}")
    return done


def correct(core: Any, said: Mapping[str, str]) -> str:
    """Put the right wording in the record, marked as the evaluator's (the judge reads the record
    again, as after any rewording), or ask the owner when the example carries their words. Returns
    what was done, for the agent."""
    from iaso import stages

    record = core.index()[said["requirement"]]
    example = next(e for e in record.fields["examples"] if e["id"] == said["example"])
    at = f"at fault: {name(said)}, not the code ({said['why']})"
    if example.get("quote"):
        stages.file_question(
            core.root, None, _question(record.title, example, said), record.id, "Example",
            [(YES, "the example gets the new wording and is checked again."),
             ("No, keep it", "the example stays as it is and the work has to meet it.")],
            why="as it reads, no program can meet it")
        return (f"{at}. It is in the owner's words: iaso puts its question to them when your turn "
                "ends, so change nothing and ask nothing of your own about it. Once they answered, "
                "run the check again: after a yes iaso puts the new wording in itself")
    _put(core, record, said)
    if any(getattr(e, k) != said[k] for e in core.index()[record.id].examples
           if e.id == said["example"] for k in PARTS):
        return (f"{at}. iaso could not put its right wording in the record: {_now(said)}. Report "
                "that as a fault of iaso's; the same check would only say it again")
    return (f"{at}. iaso corrected that example, leave its wording: {_now(said)}. Run the check "
            "again; the owner is not asked")
