"""SR-589: the stage of an intent loop (clarify, plan, build, done), one file per intent in
git's shared folder (so every checkout and session reads the same one). Only the gates move it
forward, one step at a time (``advance``); the edit hook reads it and decides by stage and path
alone (``frozen``), never by a judge's reading."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import subprocess
from collections.abc import Iterable
from pathlib import Path

from iaso import access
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
    _chmod(root, _state(root, intent).get("fingerprint") or {}, True)   # SR-591: unfreeze, then
    fingerprint = _frozen_files(root, stage)                            # freeze this stage's
    _chmod(root, fingerprint, False)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"stage": stage, "fingerprint": fingerprint}), encoding="utf-8")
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
    changed = check_fingerprint(root, intent)
    if changed:
        raise FrozenChanged(f"iaso: frozen files changed by other means at {now}: "
                            + ", ".join(changed[:8]))
    nxt = STAGES[STAGES.index(now) + 1]
    _write(root, intent, nxt)
    return nxt


@dataclasses.dataclass
class Reopened:
    intent: str
    to: str
    reason: str
    questions: list[str]
    changed: list[str] = dataclasses.field(default_factory=list)


def reopen(root: Path | str, intent: str, to: str, reason: str,
           session: str | None = None) -> Reopened:
    """SR-590: the one way back. Reports the frozen files changed by other means (never
    refuses: the way back does not stall), moves the stage back through ``_write`` (unfreezing
    the old stage's files, fingerprinting the new), records the reason, undoes nothing built,
    and raises the one owner question in the question store."""
    now = current(root, intent)
    if to not in STAGES or now is None or STAGES.index(to) >= STAGES.index(now):
        raise ValueError(f"{intent} is at {now}: a reopen goes back to an earlier stage, not {to}")
    if not reason.strip():
        raise ValueError("a reopen needs a reason: --reason <why>")
    changed = check_fingerprint(root, intent)
    _write(root, intent, to)
    path = _file(root, intent)
    state = _state(root, intent)
    state["reopened"] = {"from": now, "reason": reason}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    tmp.replace(path)
    ask = (f"{intent} went back from {now} to {to} because: {reason}. Built work is kept. "
           f"Is that the change you want?")
    if session:
        from iaso import questions

        questions.raise_(root, session, ask, [intent])
    return Reopened(intent, to, reason, [ask], changed)


def active(root: Path | str) -> tuple[str, str] | None:
    """(intent, stage) of the loop moved last, or None when no loop has a stage."""
    try:
        files = sorted(_file(root, "x").parent.glob("*.json"), key=lambda f: f.stat().st_mtime)
    except (OSError, RuntimeError):
        return None
    return (files[-1].stem, current(root, files[-1].stem) or "") if files else None


def _kind(rel: str) -> str:
    row = access.row_for(rel)
    if row is not None and row.owner == "loop":
        return ""   # the loop's own working files: never frozen (SR-592)
    if rel.startswith(".iaso/"):
        return "" if rel.startswith(_NOT_RECORDS) else "records"
    return "code"


class FrozenChanged(RuntimeError):
    """A frozen file differs from its fingerprint: it changed by some other means."""


def _frozen_files(root: Path | str, stage: str) -> dict[str, str]:
    """{path: sha1} of the tracked and untracked (not ignored) files ``stage`` freezes."""
    out = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--cached", "--others",
                          "--exclude-standard"], capture_output=True,
                         check=True).stdout.decode("utf-8", "replace")
    found: dict[str, str] = {}
    for rel in filter(None, out.split("\0")):
        if _kind(rel) in FROZEN.get(stage, ()):
            try:
                found[rel] = hashlib.sha1((Path(root) / rel).read_bytes()).hexdigest()
            except OSError:
                pass   # a tracked file deleted in the work tree: the fingerprint names it later
    return found


def _state(root: Path | str, intent: str) -> dict:
    try:
        return json.loads(_file(root, intent).read_text(encoding="utf-8"))
    except (OSError, ValueError, RuntimeError):
        return {}


def check_fingerprint(root: Path | str, intent: str) -> list[str]:
    """SR-591: the frozen files that differ from the fingerprint taken at the last stage change."""
    want = _state(root, intent).get("fingerprint") or {}
    have = _frozen_files(root, _state(root, intent).get("stage", "")) if want else {}
    return sorted(p for p in want.keys() | have.keys() if want.get(p) != have.get(p))


def _chmod(root: Path | str, rels: Iterable[str], writable: bool) -> None:
    for rel in rels:
        path = Path(root) / rel
        try:
            mode = path.stat().st_mode
            path.chmod(mode | 0o200 if writable else mode & ~0o222)
        except OSError:
            pass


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
    kind = _kind(rel)
    if kind not in FROZEN[stage]:
        return ""
    back = {"clarify": "clarify", "plan": "clarify", "build": "plan", "done": "build"}[stage]
    what = "code and tests" if kind == "code" else "intent records"
    return (f"iaso: {rel} is frozen: {intent} is at {stage}, which freezes the {what}. Pass the "
            f"gate to move on, or run iaso intent reopen --intent {intent} --to {back} "
            f"--reason <why> to change it.")
