"""SR-541: the judge's questions and the edits they hold. Building waits while the judge is
still reading the records (a mark in git's shared folder, ``iaso-judging``); an open question on
a record refuses edits of the code linked to it until the owner answers. Re-exported by
``iaso.questions``."""

from __future__ import annotations

import subprocess
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from iaso.paths import IasoPaths

STALE = 600   # seconds: a judge job that never ended must not hold the work for ever


def _dir(root: Path | str) -> Path:
    store = IasoPaths(Path(root)).question_store()
    if store is None:
        raise RuntimeError("no git checkout: no judging marks")
    return store.parent / "iaso-judging"


def mark_judging(root: Path | str, record: str) -> None:
    folder = _dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / record).touch()


def done_judging(root: Path | str, record: str) -> None:
    (_dir(root) / record).unlink(missing_ok=True)


def judge_pending(root: Path | str, records: Any) -> bool:
    """True while the judge is reading any of ``records``."""
    now = time.time()
    for record in records:
        try:
            if now - (_dir(root) / record).stat().st_mtime < STALE:
                return True
        except OSError:
            continue
    return False


def blocks_edit(root: Path | str, session: str, path: str,
                linked: Mapping[str, Any] | None = None) -> str:
    """The refusal text for an edit of ``path``, or "": the path is linked to a record the judge
    still asks the owner about (or is still reading). ``linked`` maps record id -> its paths;
    by default the records the path is linked to."""
    from iaso import questions

    rel = path.replace("\\", "/")
    if Path(path).is_absolute():     # the checkout holding the path: main or a work copy under it
        near = next(q for q in Path(path).parents if q.is_dir())
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=near, text=True,
                             capture_output=True).stdout.strip()
        if top:
            root, rel = Path(top), Path(path).resolve().relative_to(Path(top).resolve()).as_posix()
    if rel.startswith(".iaso/"):
        return ""          # the records themselves are how the owner's answer is written
    if linked is None:
        from iaso.api import open_core

        mine = set(open_core(Path(root)).records_for_paths([rel]).get(rel, ()))
    else:
        mine = {r for r, paths in linked.items() if rel in paths}
    asked = {str(r.get("id") if isinstance(r, Mapping) else r)
             for q in questions.open_(root) for r in q.get("records") or ()} & mine
    waiting = asked or {r for r in mine if judge_pending(root, [r])}
    if not waiting:
        return ""
    return (f"iaso: {path} is code of {', '.join(sorted(waiting))}, which the judge has not "
            "finished with or asks the owner about; ask the owner now and edit it once the "
            "question is answered.")
