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


def open_now(root: Path | str) -> str:
    """The coordinator's session while it is open, or ``""``."""
    from iaso import workcopy

    session = named(root)
    folder = state_dir(workcopy.main_root(Path(root))) / "session" / session
    return "" if not session or (folder / "ended.json").exists() else session
