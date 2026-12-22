"""SR-540, SR-542: the judge's questions, one JSON file each in ``<git common dir>/iaso-questions``.

A question unanswered for 14 days, or all of whose records are superseded, moves to the
``archive`` subfolder and is never asked again; its records stay unconfirmed."""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from iaso.paths import IasoPaths

MAX_WAIT = timedelta(days=14)
_TIME = "%Y-%m-%dT%H:%M:%SZ"


def _store(root: Path | str) -> Path:
    store = IasoPaths(Path(root)).question_store()
    if store is None:
        raise RuntimeError("no git checkout: no question store")
    return store


def _name(key: str) -> str:
    """A judge question's key is its wording: the file is named by its hash."""
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16] + ".json"


def _read(folder: Path) -> list[dict[str, Any]]:
    out = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))]
    for q in out:     # a record entry may be stored as a {"id": ...} dict: keep the id string
        q["records"] = [r["id"] if isinstance(r, dict) else r for r in q.get("records", [])
                        if not isinstance(r, dict) or "id" in r]
    return out


def raise_(root: Path | str, session: str, key: str, records: list[str],
           at: str | None = None) -> None:
    store = _store(root)
    store.mkdir(parents=True, exist_ok=True)
    when = at or datetime.now(UTC).strftime(_TIME)
    path = store / _name(key)
    if path.exists():
        return          # asked already: the first session to raise it keeps it, no double asking
    path.write_text(json.dumps(
        {"key": key, "session": session, "records": list(records), "at": when}),
        encoding="utf-8")


def answer(root: Path | str, key: str) -> None:
    """An answer given in any session closes the question."""
    (_store(root) / _name(key)).unlink(missing_ok=True)


def end_session(root: Path | str, session: str) -> None:
    ended = _store(root) / "ended"
    ended.mkdir(parents=True, exist_ok=True)
    (ended / session).touch()


def for_session(root: Path | str, session: str,
                records_touched: Any = ()) -> list[dict[str, Any]]:
    """The questions ``session`` asks: those it raised, and those an ended session left on a
    record this branch, loop or case touches; the latter pass to ``session`` for good, so no
    other session asks them."""
    store, touched, mine = _store(root), set(records_touched), []
    for q in open_(root):
        if q["session"] != session and (
                not (store / "ended" / q["session"]).exists() or not set(q["records"]) & touched):
            continue
        if q["session"] != session:
            q["session"] = session
            (store / _name(q["key"])).write_text(json.dumps(q), encoding="utf-8")
        mine.append(q)
    return mine


def open_(root: Path | str) -> list[dict[str, Any]]:
    return _read(_store(root))


def archived(root: Path | str) -> list[dict[str, Any]]:
    return _read(_store(root) / "archive")


def _age(q: dict[str, Any], now: datetime) -> timedelta:
    return now - datetime.strptime(q["at"], _TIME).replace(tzinfo=UTC)


def archive_old(root: Path | str, now: datetime) -> None:
    """Close into the archive every question waiting over 14 days and every one whose records
    are all superseded. Run at landing and at session start."""
    waiting = open_(root)
    if not waiting:
        return
    from iaso.api import open_core
    from iaso.capture.clarify import superseded_ids

    closed = superseded_ids(open_core(Path(root)).index())
    store = _store(root)
    for q in waiting:
        if judge_pending(root, q["records"]):
            continue     # an answer is being closed: the judge still reads these records
        if _age(q, now) > MAX_WAIT or (q["records"] and set(q["records"]) <= closed):
            (store / "archive").mkdir(exist_ok=True)
            shutil.move(store / _name(q["key"]), store / "archive" / _name(q["key"]))


def archive_keys(root: Path | str, keys: list[str], reason: str) -> list[str]:
    """Move the store's entries named by ``keys`` into the archive, noting ``reason`` in each.
    Refuses (ValueError, nothing moved) while the judge still reads the records of any of them."""
    store, found = _store(root), {q["key"]: q for q in open_(root)}
    todo = [found[k] for k in keys if k in found]
    for q in todo:
        if judge_pending(root, q["records"]):
            raise ValueError(f"the judge is still reading {q['records']}: {q['key'][:60]}")
    (store / "archive").mkdir(exist_ok=True)
    for q in todo:
        target = store / "archive" / _name(q["key"])
        shutil.move(store / _name(q["key"]), target)
        target.write_text(json.dumps({**q, "archived": reason}), encoding="utf-8")
    return [q["key"] for q in todo]


def oldest_wait_days(root: Path | str, now: datetime) -> int | None:
    waiting = open_(root)
    return max(_age(q, now).days for q in waiting) if waiting else None

from iaso.questionedit import (  # noqa: E402,F401  SR-541
    blocks_edit,
    done_judging,
    judge_pending,
    mark_judging,
)
