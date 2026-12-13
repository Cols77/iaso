"""SR-589: the stage of an intent loop (clarify, plan, build, done), one file per intent in
git's shared folder (so every checkout and session reads the same one). Only the gates move it
forward, one step at a time (``advance``); the edit hook reads it and decides by stage and path
alone (``frozen``), never by a judge's reading."""

from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path

from iaso.paths import IasoPaths

STAGES = ("clarify", "plan", "build", "done")
# what each stage freezes: "code" is every path outside .iaso/, "records" the intent's records
FROZEN = {"clarify": ("code",), "plan": ("code",), "build": ("records",),
          "done": ("code", "records")}
_NOT_RECORDS = (".iaso/log/", ".iaso/session/", ".iaso/wt/")   # iaso's own writes, never frozen


def _file(root: Path | str, intent: str) -> Path:
    store = IasoPaths(Path(root)).question_store()
    if store is None:
        raise RuntimeError("no git checkout: no stage")
    return store.parent / "iaso-stages" / f"{intent}.json"


def current(root: Path | str, intent: str) -> str | None:
    try:
        return json.loads(_file(root, intent).read_text(encoding="utf-8"))["stage"]
    except (OSError, ValueError, KeyError, RuntimeError):
        return None


def _write(root: Path | str, intent: str, stage: str) -> None:
    path = _file(root, intent)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"stage": stage}), encoding="utf-8")
    tmp.replace(path)


def set_stage(root: Path | str, intent: str, stage: str) -> None:
    """Put the loop at ``stage``: where it begins, or the step the gates would take; never a
    skip ahead (a loop that has a stage moves forward by ``advance`` only)."""
    if stage not in STAGES:
        raise ValueError(f"unknown stage {stage!r}")
    now = current(root, intent)
    if now is not None and STAGES.index(stage) > STAGES.index(now) + 1:
        raise ValueError(f"{intent} is at {now}: a gate moves it to the next stage, not {stage}")
    _write(root, intent, stage)


def advance(root: Path | str, intent: str) -> str:
    """The gate passed: the next stage."""
    now = current(root, intent)
    if now is None or now == "done":
        raise ValueError(f"{intent} has no stage after {now}")
    nxt = STAGES[STAGES.index(now) + 1]
    _write(root, intent, nxt)
    return nxt


@dataclasses.dataclass
class Reopened:
    intent: str
    to: str
    reason: str
    questions: list[str]


def reopen(root: Path | str, intent: str, to: str, reason: str) -> Reopened:
    """SR-590: the one way back. Records the reason beside the stage, moves the stage back,
    undoes nothing built, and returns the one question the owner is asked."""
    now = current(root, intent)
    if to not in STAGES or now is None or STAGES.index(to) >= STAGES.index(now):
        raise ValueError(f"{intent} is at {now}: a reopen goes back to an earlier stage, not {to}")
    if not reason.strip():
        raise ValueError("a reopen needs a reason: --reason <why>")
    path = _file(root, intent)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"stage": to, "reopened": {"from": now, "reason": reason}}),
                   encoding="utf-8")
    tmp.replace(path)
    ask = (f"{intent} went back from {now} to {to} because: {reason}. Built work is kept. "
           f"Is that the change you want?")
    return Reopened(intent, to, reason, [ask])


def active(root: Path | str) -> tuple[str, str] | None:
    """(intent, stage) of the loop moved last, or None when no loop has a stage."""
    try:
        files = sorted(_file(root, "x").parent.glob("*.json"), key=lambda f: f.stat().st_mtime)
    except (OSError, RuntimeError):
        return None
    return (files[-1].stem, current(root, files[-1].stem) or "") if files else None


def frozen(root: Path | str, rel: str) -> str:
    """The refusal text for a write of ``rel`` (a path in the checkout) at the active stage,
    or "". Depends on the stage and the path only."""
    got = active(root)
    if not got or got[1] not in FROZEN:
        return ""
    intent, stage = got
    if not rel:
        return ""   # outside this checkout
    rel = re.sub(r"^\.iaso/wt/[^/]+/", "", rel.replace("\\", "/").lstrip("/"))
    if rel.startswith(".iaso/"):
        kind = "" if rel.startswith(_NOT_RECORDS) else "records"
    else:
        kind = "code"
    if kind not in FROZEN[stage]:
        return ""
    back = {"clarify": "clarify", "plan": "clarify", "build": "plan", "done": "build"}[stage]
    what = "code and tests" if kind == "code" else "intent records"
    return (f"iaso: {rel} is frozen: {intent} is at {stage}, which freezes the {what}. Pass the "
            f"gate to move on, or run iaso intent reopen --intent {intent} --to {back} "
            f"--reason <why> to change it.")
