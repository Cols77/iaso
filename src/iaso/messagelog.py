"""SR-745: which lines of the message log are the owner's.

The log of typed messages lies in the project, where any program can add a line. For each line an
owner hook writes, the owner store gets a row first: a digest of the whole line, never its text.
The lines that were there when this version first ran are listed once, by digest: a date in a
line proves nothing. A line in neither way known is looked for in the host's own record of the
conversation, and gets its row when it is there; only then is it read. What is left is never the
owner's, and is said once per session.

One row a line, added and never changed: ``<line> before``, ``<line> heard <event> <message>``
(the event the hook was given, ``hostrecord``), ``<line> found`` or ``<line> missing <when>``."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import time
from collections.abc import Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from iaso.paths import IasoPaths

FILE = "messages"
SAID_S = 86400.0        # a line that is nobody's is named this long
NOT_THEIRS = ("iaso: a message of {at} in session {session} is in iaso's log, but neither iaso's "
              "hook nor the host's own record of that conversation has it: iaso does not take it "
              "as the owner's")

_ROWS: dict[str, tuple[Any, dict[str, list[str]]]] = {}     # store file -> (its state, its rows)

# store file -> the lines already seen to count, by Python's own hash: a row is never taken back,
# and a hook reads the log several times
_SURE: dict[str, set[int]] = {}


def _key(line: str) -> str:
    return hashlib.sha256(line.strip().encode("utf-8", "surrogatepass")).hexdigest()


def _file(root: Path | str) -> Path | None:
    store = IasoPaths(Path(root)).owner_store()
    return None if store is None else store / FILE


def _began(root: Path | str, path: Path) -> None:
    """The one list of the lines older than this check, in every checkout's log. Whole or not at
    all, and the first one wins: a row another process added meanwhile is never overwritten."""
    from iaso.awareness import gitfiles

    if path.exists():
        return
    logs = {p.resolve() for tree in [Path(root), *(t.path for t in gitfiles.worktrees(Path(root)))]
            for p in IasoPaths(tree).prompt_logs}
    keys: dict[str, None] = {}
    for log in sorted(logs):
        with contextlib.suppress(OSError, UnicodeDecodeError):
            keys.update((_key(line), None) for line in log.read_text("utf-8").split("\n"))
    path.parent.mkdir(parents=True, exist_ok=True)
    mine = path.with_name(f"{FILE}.{os.getpid()}.{time.time_ns()}")
    mine.write_text("".join(f"{k} before\n" for k in keys), encoding="utf-8")
    try:
        with contextlib.suppress(FileExistsError):
            os.link(mine, path)
    finally:
        mine.unlink()


def _rows(path: Path) -> dict[str, list[str]]:
    stat = path.stat()
    state = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
    kept = _ROWS.get(str(path))
    if kept is None or kept[0] != state:
        rows: dict[str, list[str]] = {}
        for row in path.read_text(encoding="utf-8").splitlines():
            key, *rest = row.split(" ")
            if rest and rows.get(key, ["missing"])[0] == "missing":     # found later after all
                rows[key] = rest
        kept = _ROWS[str(path)] = (state, rows)
    return kept[1]


def _add(path: Path, *row: str) -> None:
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(" ".join(row) + "\n")


def append(root: Path | str, log: Path, entry: Mapping[str, Any]) -> None:
    """Write one message to ``log``: its row first, so a hook cut off between the two leaves no
    line without one. A store that can't be written never costs the message itself."""
    from iaso import hostrecord

    line = json.dumps(entry, ensure_ascii=False)
    path = _file(root)
    if path is not None:
        with contextlib.suppress(OSError):
            _began(root, path)
            _add(path, _key(line), "heard", hostrecord.keep(root) or "-",
                 str(entry.get("digest") or "-"))
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(line + "\n")


def _in_host(line: str) -> bool | None:
    """The host's own record holds this message; None while it may still be writing it."""
    from iaso import hostrecord

    try:
        entry = json.loads(line)
        at = datetime.fromisoformat(str(entry["at"]).replace("Z", "+00:00")).timestamp()
        text, session = str(entry["text"]), str(entry["session"])
    except (ValueError, KeyError, TypeError):
        return False
    if Path(session).name == session and hostrecord._look(
            {"session": session, "at": at, "said": hostrecord._words(text)})[0] == hostrecord.FOUND:
        return True
    return None if 0 <= time.time() - at < hostrecord.SETTLES_S else False


def known(root: Path | str, lines: Iterable[str]) -> list[str]:
    """Those of the log's ``lines`` iaso's hook wrote, each once. Where there is no store, or none
    can be begun (outside git, a sandbox), all of them: as it was before this check."""
    lines = list(lines)
    path = _file(root)
    if path is None:
        return lines
    try:
        _began(root, path)
        rows = _rows(path)
    except OSError:
        return lines
    sure = _SURE.setdefault(str(path), set())
    out: dict[str, None] = {}
    for line in lines:
        if line in out or not line.strip():
            continue
        if hash(line) in sure:
            out[line] = None
            continue
        key = _key(line)
        row = rows.get(key)
        if row is None:
            seen = _in_host(line)
            if seen is not None:
                late = ["found"] if seen else ["missing", str(int(time.time()))]
                with contextlib.suppress(OSError):      # no row, no reading: only a row counts
                    _add(path, key, *late)
                    row = late
        if row is not None and row[0] != "missing":
            out[line] = None
            sure.add(hash(line))
    return list(out)


def not_theirs(paths: Any) -> list[str]:
    """One line for each message of the last day that is nobody's."""
    path, out = _file(paths.root), []
    with contextlib.suppress(OSError):
        rows = _rows(path) if path is not None else {}
        late = {k for k, r in rows.items()
                if r[0] == "missing" and time.time() - float(r[1]) < SAID_S}
        for line in paths.logged_lines() if late else ():
            if _key(line) in late:
                with contextlib.suppress(ValueError, AttributeError):
                    entry = json.loads(line)
                    out.append(NOT_THEIRS.format(at=str(entry.get("at"))[:20],
                                                 session=str(entry.get("session"))[:8]))
    return list(dict.fromkeys(out))


def events(root: Path | str, message: str) -> list[str]:
    """The events behind the lines of the message with this digest, "-" for one that names none."""
    path = _file(root)
    with contextlib.suppress(OSError):
        return [r[1] for r in (_rows(path) if path is not None else {}).values()
                if r[0] == "heard" and r[2:] == [message]]
    return []
