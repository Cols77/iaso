"""SR-537: the owner's word is the entries the prompt and question-answer hooks wrote.

Their digests are kept one file each in ``<git common dir>/iaso-owner``, outside every work
copy and untracked. A reader that decides an entry is the owner's asks ``holds``; the entry's
own ``by`` and ``marker`` prove nothing, since a shell command can write both. An entry
already landed on the default branch counts too: the merge check (SR-539) held it there
unless a store had it, and another clone or developer has no store of this machine's."""

from __future__ import annotations

import functools
import subprocess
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


@functools.lru_cache(maxsize=8)
def _landed(root: str, tip: str) -> frozenset[str]:
    """The log entry files tracked at the default branch's tip ``tip``."""
    out = subprocess.run(["git", "-C", root, "ls-tree", "-r", "--name-only", tip, ".iaso/log/"],
                         capture_output=True, text=True, check=False)
    return frozenset(line.removeprefix(".iaso/log/") for line in out.stdout.splitlines())


def holds(root: Path | str, entry: Any) -> bool:
    target = _file(root, entry)
    if target is not None and target.is_file():
        return True
    name = getattr(entry, "name", "") or (entry.get("name", "") if isinstance(entry, Mapping)
                                           else "")
    if not name or ":" in name:
        return False
    from iaso.boundary.premerge import default_branch_of

    tip = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "-q",
                          default_branch_of(Path(root))],
                         capture_output=True, text=True, check=False).stdout.strip()
    return bool(tip) and name in _landed(str(root), tip)
