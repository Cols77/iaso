"""SR-541: the judge's questions and the edits they hold. Building waits while the judge is
still reading the records (a mark in git's shared folder, ``iaso-judging``); a judge
question never refuses an edit (SR-589; the hold of SR-378 and SR-541 is removed). Re-exported by
``iaso.questions``."""

from __future__ import annotations

import time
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
