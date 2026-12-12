"""SR-537: the owner's word is the entries the prompt and question-answer hooks wrote.

Their digests are kept one file each in ``<git common dir>/iaso-owner``, outside every work
copy and untracked. A reader that decides an entry is the owner's asks ``holds``; the entry's
own ``by`` and ``marker`` prove nothing, since a shell command can write both."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from iaso.log import entry_digest
from iaso.paths import IasoPaths


def _file(root: Path | str, entry: Any) -> Path | None:
    store = IasoPaths(Path(root)).owner_store()
    if store is None:
        return None
    digest = entry.digest if hasattr(entry, "digest") else (
        entry.get("digest") if isinstance(entry, Mapping) and entry.get("digest")
        else entry_digest(entry))
    return store / str(digest).replace(":", "-")


def record(root: Path | str, entry: Any) -> None:
    """The hooks' write: a LogEntry, a log entry's dict, or any dict (keyed by its digest)."""
    target = _file(root, entry)
    if target is not None:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch()


def holds(root: Path | str, entry: Any) -> bool:
    target = _file(root, entry)
    return target is not None and target.is_file()
