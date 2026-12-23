"""SR-658: the one session the owner named as coordinator, by typing ``/iaso coordinator`` there.

Only it is sent the list of unfinished cases. The name is one small file in the owner store: the
prompt hook writes it, the guard refuses an agent's edit of that store, and every work copy of
the repository reads the same one."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from iaso.paths import IasoPaths, state_dir

SHOWN = 20      # the first cases of the list a turn carries; the command prints them all


def _file(root: Path | str) -> Path | None:
    store = IasoPaths(Path(root)).owner_store()
    return None if store is None else store / "coordinator.json"


def set_typed(core: Any, digest: str, session: str) -> bool:
    """Name ``session``, when the message is the owner's own typed command, seen by the hook."""
    from iaso.understand import typed
    from iaso.understand.files import write_json_atomic
    from iaso.understand.read import logged_prompt

    logged, path = logged_prompt(core, digest), _file(core.root)
    said = typed.parse(logged["text"]) if logged else None
    if path is None or not session or said is None or said.command != "coordinator" \
            or logged.get("via") != "hook":
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(path, {"session": session, "prompt": digest})
    return True


def named(root: Path | str) -> str:
    """The coordinator's session, or ``""``."""
    path = _file(root)
    try:
        return str(json.loads(path.read_text("utf-8"))["session"]) if path else ""
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def ended(root: Path | str, session: str) -> bool:
    """Whether a session is over, whichever work copy it ran in: it left its mark there, or no
    copy knows it any more."""
    from iaso.debug import _homes

    folders = [f for home in _homes(root)
               if (f := state_dir(home) / "session" / session).is_dir()]
    return not folders or any((f / "ended.json").exists() for f in folders)


def open_now(root: Path | str) -> str:
    """The coordinator's session while it is open, or ``""``."""
    session = named(root)
    return "" if not session or ended(root, session) else session
