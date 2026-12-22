"""SR-540, SR-542, SR-609: the judge's questions, one JSON file each in
``<git common dir>/iaso-questions``.

SR-609: each question is kept once, whole, under one identity (``id``): its wording and
options, the records at the versions asked, and the earlier wordings of the same point
(``earlier``); a session's file only points to it (``judge.questions_path``). An answer moves
it to the ``answered`` subfolder. A question unanswered for 14 days, or all of whose records are
superseded, moves to the ``archive`` subfolder and is never asked again; its records stay
unconfirmed."""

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
    """A question's identity is the hash of the first wording it was raised in."""
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16] + ".json"


def ident(q: dict[str, Any]) -> str:
    """The identity a stored question is kept under."""
    return str(q.get("id") or _name(q["key"])[:-5])


def _path(store: Path, q: dict[str, Any]) -> Path:
    return store / f"{ident(q)}.json"


def _read(folder: Path) -> list[dict[str, Any]]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))]


def ids(q: dict[str, Any]) -> set[str]:
    """The record ids a stored question asks about (an id, or ``{id, hash}``)."""
    return {str(r.get("id") if isinstance(r, dict) else r) for r in q.get("records") or ()}


# SR-609: built-in principles that name no point of their own: their questions are one only
# at the same wording (the same key), never by principle
GENERIC = {"narrowing assumption", "unsure reading of a large request"}


def _topic(q: dict[str, Any]) -> str:
    topic = " ".join(str(q.get("principle") or "").lower().split())
    return "" if topic in GENERIC else topic


def _same_point(q: dict[str, Any], whole: dict[str, Any]) -> bool:
    """SR-609 EX-1: the same principle about one of the same records is the same question,
    whatever its words (a changed record's question is replaced by the new one, which names
    the old wording in ``earlier``)."""
    return bool(_topic(whole)) and _topic(q) == _topic(whole) and bool(ids(q) & ids(whole))


def raise_(root: Path | str, session: str, key: str, records: list[Any],
           at: str | None = None, whole: dict[str, Any] | None = None) -> str:
    """Keep a question (``whole``: the judge's question, wording, options and records at their
    version) once; the identity it is kept under. Raised again, in any words, it stays the one
    question: the first session to raise it keeps it, the latest wording is shown."""
    store = _store(root)
    store.mkdir(parents=True, exist_ok=True)
    when = at or datetime.now(UTC).strftime(_TIME)
    path = store / _name(key)
    by_point = False
    if not path.exists() and whole is not None:
        found = next((_path(store, q) for q in open_(root) if _same_point(q, whole)), None)
        path, by_point = (found, True) if found is not None else (path, False)
    if path.exists():
        if whole is None:
            return path.stem   # asked already: no double asking
        kept = json.loads(path.read_text(encoding="utf-8"))
        # re-raised on the same point in new words: the new wording replaces the old, and an
        # answer to the old wording, which nobody checked asks the same thing, closes nothing
        # (only a meaning-checked rewording keeps its earlier keys, SR-609)
        earlier = [] if by_point else [
            k for k in [*(kept.get("earlier") or ()), kept.get("key")] if k and k != key]
        # the replaced wordings stay named, closing nothing: an answer to one is said uncounted
        replaced = [k for k in [*(kept.get("replaced") or ()),
                                *((kept.get("earlier") or []) + [kept.get("key")]
                                  if by_point else ())] if k and k != key]
        kept.update({k: v for k, v in whole.items() if k not in ("at", "session")},
                    id=path.stem, key=key, earlier=list(dict.fromkeys(earlier)),
                    replaced=list(dict.fromkeys(replaced)))
        path.write_text(json.dumps(kept), encoding="utf-8")
        return path.stem
    entry = {**(whole or {}), "id": path.stem, "key": key, "session": session,
             "records": list(records if whole is None else whole.get("records") or records),
             "at": when}
    path.write_text(json.dumps(entry), encoding="utf-8")
    return path.stem


def replacing(root: Path | str, key: str) -> dict[str, Any] | None:
    """The open question that replaced the wording ``key`` (a re-raise on the same point), or
    None."""
    return next((q for q in open_(root) if key in (q.get("replaced") or ())), None)


def get(root: Path | str, ident: str) -> dict[str, Any] | None:
    """The question kept under ``ident``, open, answered or archived."""
    store = _store(root)
    for folder in (store, store / "answered", store / "archive"):
        path = folder / f"{ident}.json"
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    return None


def answer(root: Path | str, key: str) -> None:
    """An answer given in any session closes the question, by any of its wordings."""
    store = _store(root)
    for q in open_(root):
        if key in (q.get("key"), *(q.get("earlier") or ())):
            (store / "answered").mkdir(exist_ok=True)
            shutil.move(_path(store, q), store / "answered" / _path(store, q).name)


def close(root: Path | str, ident_: str, reason: str) -> None:
    """SR-609: an open question the judge no longer asks (its record changed) is closed into
    the archive, noting ``reason``."""
    store = _store(root)
    path = store / f"{ident_}.json"
    if path.is_file():
        (store / "archive").mkdir(exist_ok=True)
        q = json.loads(path.read_text(encoding="utf-8"))
        (store / "archive" / path.name).write_text(json.dumps({**q, "archived": reason}),
                                                   encoding="utf-8")
        path.unlink()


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
                not (store / "ended" / q["session"]).exists() or not ids(q) & touched):
            continue
        if q["session"] != session:
            q["session"] = session
            _path(store, q).write_text(json.dumps(q), encoding="utf-8")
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
        if judge_pending(root, sorted(ids(q))):
            continue     # an answer is being closed: the judge still reads these records
        if _age(q, now) > MAX_WAIT or (q["records"] and ids(q) <= closed):
            (store / "archive").mkdir(exist_ok=True)
            shutil.move(_path(store, q), store / "archive" / _path(store, q).name)


def archive_keys(root: Path | str, keys: list[str], reason: str) -> list[str]:
    """Move the store's entries named by ``keys`` into the archive, noting ``reason`` in each.
    Refuses (ValueError, nothing moved) while the judge still reads the records of any of them."""
    store, found = _store(root), {q["key"]: q for q in open_(root)}
    todo = [found[k] for k in keys if k in found]
    for q in todo:
        if judge_pending(root, sorted(ids(q))):
            raise ValueError(f"the judge is still reading {sorted(ids(q))}: {q['key'][:60]}")
    (store / "archive").mkdir(exist_ok=True)
    for q in todo:
        target = store / "archive" / _path(store, q).name   # kept under its identity
        shutil.move(_path(store, q), target)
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
