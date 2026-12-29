"""The gate that holds a build until the owner answers (SHOW, spec 4.3).

``.iaso/session/<id>/gate`` says ``closed`` or ``open`` and names the owner message it is
about. The prompt hook closes it (``close``); only iaso opens it (``open``), each time with a
``gate`` entry in the log, so a file that reads open with no matching entry is reported
(``problems``): tamper-evident, not tamper-proof (SP7 5.7). Nothing here waits."""

from __future__ import annotations

import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from iaso.contracts import GateState
from iaso.paths import state_dir
from iaso.understand import files


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def state(root: Path, session: str) -> GateState:
    """The gate of the session; a session with no gate file is open."""
    return files.gate_from_json(files.read_json(files.gate_path(Path(root), session)))


def is_closed(root: Path, session: str) -> bool:
    return state(root, session).state == "closed"


def close(root: Path, session: str, digest: str, reason: str = "") -> GateState:
    """Close the gate for the owner message ``digest`` (the prompt hook's act)."""
    from iaso import levels

    closed = GateState(state="closed", message_digest=digest, reason=reason, since=_now())
    # gate.sh, the shell half of the check, reads no levels: this file tells it to let edits go on
    goes_on = levels.level("guard.request-check", root) != levels.BLOCK
    files.write_json_atomic(files.gate_path(Path(root), session), {
        **files.gate_to_json(closed), **({"holds": "no"} if goes_on else {})})
    return closed


def open(core: Any, session: str, digest: str, by: str, reason: str = "",  # noqa: A001
         proof: Mapping[str, Any] | None = None) -> bool:
    """Open the gate that is closed for the message ``digest``, with a ``gate`` log entry.

    Returns True when the gate is open for that message afterwards. A gate closed for a newer
    message stays closed (a late answer never opens a later message's gate); an open gate is
    left as it is and logs nothing. ``proof``: the typed message a release rests on."""
    root = Path(core.root)
    current = state(root, session)
    if current.state == "open":
        return True
    if digest != current.message_digest:
        return False
    core.log_append("events", "gate", {"digest": digest, "state": "open", "by": by,
                                       "reason": reason, **(proof or {})})
    files.write_json_atomic(files.gate_path(root, session), files.gate_to_json(GateState(
        state="open", message_digest=digest, reason=reason, since=_now())))
    return True


open_gate = open


def pending_digest(root: Path, session: str) -> str | None:
    """The message the gate is closed for, or None when it is open."""
    current = state(root, session)
    return current.message_digest if current.state == "closed" else None


def closed_reason(root: Path, session: str) -> str:
    return state(root, session).reason


def _opened(core: Any) -> set[str]:
    return {str(e.payload.get("digest")) for e in core.events()
            if e.kind == "gate" and e.payload.get("state") == "open"}


def problems(core: Any) -> list[str]:
    """Gate files that read open for a message with no ``gate`` entry opening it."""
    if core is None:
        return []
    folder = state_dir(Path(core.root)) / "session"
    out: list[str] = []
    if not folder.is_dir():
        return out
    opened: set[str] | None = None
    for path in sorted(folder.glob("*/gate")):
        raw = files.read_json(path)
        found = files.gate_from_json(raw)
        # an older iaso's "intent change:" closure reads as open too, and nobody opened it
        if found.state != "open" or not found.message_digest or raw.get("state") == "closed":
            continue
        if opened is None:
            opened = _opened(core)
        if found.message_digest not in opened:
            out.append(f"the check before building is open in session {path.parent.name} "
                       "but the log has no record that iaso opened it")
    return out
