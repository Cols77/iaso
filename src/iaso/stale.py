"""Drift caught at the edit that causes it (SR-111).

``.iaso/cache/linkmap.json`` maps every pinned link end to the link, so the edit hook can
name the links an edit made stale from the hash cache alone: no YAML and no record index
(standard library plus ``iaso.hashing``). ``ensure_linkmap`` rewrites it only when the
record index digest changed. A missing or unreadable map says nothing; the stop hook is the
backstop.

The turn baseline, the hold-open and the stale questions (HA4, HA5) live below the link map.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from iaso.paths import state_dir

if TYPE_CHECKING:
    from iaso.api import Core
    from iaso.contracts import LinkState

CACHE_REL = "cache/linkmap.json"  # under the records folder
VERSION = 2
DERIVING = frozenset({"derives_from", "decides", "upstream"})
MAX_NOTICES = 5

NOTICE = ("iaso: {record}'s link to {path} is stale: the file changed; rerun its tests and "
          "repin, reword {record}, or ask the owner with the question tool")
DERIVED = "{source} {verb} {target}, which was reworded: check that it still agrees"
_VERBS = {"derives_from": "derives from", "decides": "decides", "upstream": "rests on"}


class End(NamedTuple):
    """One pinned link end in a file: the record, the link id and the pinned target hash."""

    record: str
    link: str
    pin: str
    symbol: str | None = None
    test: str | None = None


class StaleLink(NamedTuple):
    record: str
    link: str
    path: str
    now: str | None   # the end's current hash; None when it no longer exists
    pin: str


def cache_path(root: Path | str) -> Path:
    return state_dir(Path(root)) / CACHE_REL


def _link_key(link: Any) -> list[Any]:
    target = link.target
    pin = link.pin
    return [link.kind, target.record, target.path, target.symbol, target.test, link.example,
            None if pin is None else [pin.source, pin.target]]


def index_digest(index: Mapping[str, Any]) -> str:
    """What the link map rests on: every record's hash, file and links with their pins."""
    items = [[r.id, r.hash, r.path, [_link_key(link) for link in r.links]]
             for r in (index[i] for i in sorted(index))]
    return hashlib.sha256(json.dumps(items, separators=(",", ":")).encode("utf-8")).hexdigest()


def _clean(raw: str) -> str | None:
    from iaso.hashing import clean_rel_path

    return clean_rel_path(raw)


def build_linkmap(index: Mapping[str, Any]) -> dict[str, Any]:
    from iaso.hashing import target_path
    from iaso.query import retired_ids

    ends: dict[str, list[list[Any]]] = {}
    derived: dict[str, list[list[Any]]] = {}
    records: dict[str, str] = {}
    retired = retired_ids(index)
    for record_id in sorted(index):
        record = index[record_id]
        records[record.path] = record.id
        if record_id in retired:  # SR-164: a superseded record's links are not tracked
            continue
        for link in record.links:
            if link.pin is None:
                continue
            target = link.target
            if target.record is not None:
                if link.kind in DERIVING:
                    derived.setdefault(target.record, []).append(
                        [record.id, link.id, link.pin.target, link.kind])
                continue
            raw = target_path(target)
            rel = _clean(raw) if raw else None
            if rel is None:
                continue
            ends.setdefault(rel, []).append(
                [record.id, link.id, link.pin.target, target.symbol, target.test])
    return {"v": VERSION, "digest": index_digest(index), "ends": ends, "derived": derived,
            "records": records}


def load_linkmap(root: Path | str) -> dict[str, Any] | None:
    try:
        data = json.loads(cache_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("v") != VERSION:
        return None
    if not all(isinstance(data.get(k), dict) for k in ("ends", "derived", "records")):
        return None
    return data


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def ensure_linkmap(core: Core, *, force: bool = False) -> bool:
    """Rewrite the link map when the record index digest changed; True when it was written."""
    index = core.index()
    digest = index_digest(index)
    current = load_linkmap(core.root)
    if not force and current is not None and current.get("digest") == digest:
        try:  # the records were rewritten without a change the map rests on: it is current
            os.utime(cache_path(core.root))
        except OSError:
            pass
        return False
    data = build_linkmap(index)
    try:
        _write_atomic(cache_path(core.root), json.dumps(data, separators=(",", ":")))
    except OSError:
        return False
    return True


RECORD_DIRS = ("intents", "requirements", "decisions", "features", "ncs")


def linkmap_outdated(root: Path | str) -> bool:
    """True when a record file is newer than the link map (a record or link was written
    since): a stat of the record files, no parsing. False without a map."""
    try:
        stamp = cache_path(root).stat().st_mtime_ns
    except OSError:
        return False
    for name in RECORD_DIRS:
        try:
            scan = os.scandir(state_dir(Path(root)) / name)
        except OSError:
            continue
        with scan:
            for entry in scan:
                try:
                    if entry.name.endswith(".md") and entry.stat().st_mtime_ns > stamp:
                        return True
                except OSError:
                    continue
    return False


def links_touching(root: Path | str, rel: str) -> list[End]:
    """The pinned link ends inside the repository file ``rel`` (empty without a map)."""
    data = load_linkmap(root)
    key = _clean(rel)
    if data is None or key is None:
        return []
    out = []
    for item in data["ends"].get(key, ()):
        if isinstance(item, list) and len(item) == 5:
            out.append(End(*item))
    return out


def record_for_path(root: Path | str, rel: str) -> str | None:
    """The record whose file is ``rel`` (a direct edit of a record), or None."""
    data = load_linkmap(root)
    key = _clean(rel)
    if data is None or key is None:
        return None
    found = data["records"].get(key)
    return found if isinstance(found, str) else None


def current_hash(root: Path | str, rel: str, end: End) -> str | None:
    from iaso.contracts import Target
    from iaso.hashing import hash_target

    if end.test:
        target = Target(test=end.test)
    elif end.symbol:
        target = Target(path=rel, symbol=end.symbol)
    else:
        target = Target(path=rel)
    return hash_target(Path(root), {}, target)


def stale_after_edit(root: Path | str, rel: str) -> list[StaleLink]:
    """The links whose end inside ``rel`` no longer matches its pin."""
    from iaso.config import load_config
    from iaso.frozen import is_frozen

    if is_frozen(load_config(Path(root)), rel):      # SR-380: a frozen part says nothing
        return []
    out = []
    for end in links_touching(root, rel):
        now = current_hash(root, rel, end)
        if now != end.pin:
            out.append(StaleLink(end.record, end.link, rel, now, end.pin))
    return out


def notice(item: StaleLink) -> str:
    return NOTICE.format(record=item.record, path=item.path)


def notices(items: Sequence[StaleLink], limit: int = MAX_NOTICES) -> list[str]:
    """One line per stale link, at most ``limit``, then ``+N more``."""
    lines = [notice(item) for item in items[:limit]]
    if len(items) > limit:
        lines.append(f"iaso: +{len(items) - limit} more")
    return lines


def derived_stale(core: Core, ids: Iterable[str]) -> list[tuple[str, str, str, str]]:
    """``(source, target, link id, kind)`` of every link from a record to one of ``ids``
    whose pin no longer matches that record (it was reworded since the pin)."""
    from iaso.query import retired_ids

    wanted = set(ids)
    index = core.index()
    retired = retired_ids(index)
    out = []
    for record in index.values():
        if record.id in retired:
            continue
        for link in record.links:
            target = link.target.record
            if (target in wanted and target in index and link.kind in DERIVING
                    and link.pin is not None and link.pin.target != index[target].hash):
                out.append((record.id, target, link.id, link.kind))
    return sorted(out)


def derived_line(source: str, target: str, kind: str) -> str:
    return DERIVED.format(source=source, verb=_VERBS.get(kind, "relies on"), target=target)


def derived_lines(core: Core, ids: Iterable[str]) -> list[str]:
    """``SR-032 derives from INT-016, which was reworded: check that it still agrees``."""
    return [derived_line(source, target, kind)
            for source, target, _link, kind in derived_stale(core, ids)]


# --------------------------------------------------------------------------- the turn baseline


def session_path(root: Path | str, session: str) -> Path:
    return state_dir(Path(root)) / "session" / session


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_baseline(root: Path | str, session: str) -> dict[str, dict[str, list[str]]]:
    """The links stale at the turn start: ``{link id: {"pin": [source, target], "now":
    [source, target]}}`` (empty without a baseline)."""
    data = _read_json(session_path(root, session) / "stale_baseline.json")
    links = data.get("links") if isinstance(data, dict) else None
    return links if isinstance(links, dict) else {}


def was_told(root: Path | str, session: str, key: str, state: str) -> bool:
    data = _read_json(session_path(root, session) / "stale_told.json")
    return isinstance(data, dict) and data.get(key) == state


def mark_told(root: Path | str, session: str, items: Mapping[str, str]) -> None:
    """Remember what the edit check said (one line per link state, said once)."""
    path = session_path(root, session) / "stale_told.json"
    data = _read_json(path)
    data = dict(data) if isinstance(data, dict) else {}
    data.update(items)
    try:
        _write_atomic(path, json.dumps(data))
    except OSError:
        pass


class Row(NamedTuple):
    """One stale link as the hooks see it."""

    link: str
    record: str
    what: str            # the file, test or record the link points to
    kind: str
    pin: tuple[str, str]
    now: tuple[str, str]


def stale_rows(core: Core, records: Iterable[str] | None = None,
               only: Collection[str] | None = None, *,
               check: Callable[[], None] | None = None) -> list[Row]:
    """Every link (of ``records``, else of all; ``only``: of these link ids) that is stale
    now (an end moved), with its pinned and current hashes."""
    from iaso import links

    out = []
    chosen = None if records is None else list(records)
    states = (core.link_states(chosen) if only is None and check is None
              else links.link_states(core, chosen, only, check=check))
    for state in states:
        if state.state != "stale" or state.current is None or state.link.pin is None:
            continue
        link = state.link
        target = link.target
        what = target.record or target.path or (target.test or "").split("::", 1)[0] or "?"
        out.append(Row(link.id, link.source, what, link.kind,
                       (link.pin.source, link.pin.target),
                       (state.current.source, state.current.target)))
    return out


BASE_RECORD_DIRS = ("decisions", "features", "intents", "ncs", "requirements")


@contextmanager
def base_core(root: Path, base: str, wanted: Sequence[str] = ()) -> Iterator[Core]:
    """A core over the records of ``base`` (a git ref) and the ``wanted`` files, read into a
    temporary folder. Raises when ``base`` cannot be read."""
    import io
    import subprocess
    import tarfile
    import tempfile

    from iaso.api import open_core

    listed = subprocess.run(["git", "ls-tree", "-r", "--name-only", base, "--",
                             *(f"{state_dir(Path(root)).name}/{d}" for d in BASE_RECORD_DIRS),
                             *wanted], cwd=root, capture_output=True,
                            text=True, encoding="utf-8", timeout=30,
                            check=True).stdout.splitlines()
    tar = subprocess.run(["git", "archive", "--format=tar", base, "--",
                          *[p for p in listed if p]], cwd=root, capture_output=True,
                         timeout=60, check=True).stdout
    with tempfile.TemporaryDirectory(prefix="iaso-base-") as tmp:
        tarfile.open(fileobj=io.BytesIO(tar)).extractall(tmp, filter="data")
        yield open_core(Path(tmp))


def stale_at(root: Path, base: str, rows: Sequence[Row]) -> set[str] | None:
    """Of ``rows``, the link ids that were already stale at ``base`` (a git ref): the records
    and the linked files are read from ``base`` into a temporary folder and judged there in
    one pass (SR-166: only new problems hold). None when ``base`` cannot be read."""
    from iaso import links

    if not rows:
        return set()
    wanted = sorted({r.what for r in rows if "/" in r.what or "." in r.what})
    try:
        with base_core(root, base, wanted) as core:
            wanted_links = {r.link for r in rows}
            return {st.link.id for st in links.link_states(core, {r.record for r in rows})
                    if st.state == "stale" and st.link.id in wanted_links}
    except Exception:  # noqa: BLE001 - an unreadable base means "cannot tell"
        return None


def new_rows(root: Path, base: str, rows: Sequence[Row]) -> list[Row]:
    """``rows`` minus the ones already stale at ``base``; all of them when base cannot be read."""
    old = stale_at(root, base, rows)
    return list(rows) if old is None else [r for r in rows if r.link not in old]


def write_baseline(core: Core, session: str, turn_id: str, *,
                   check: Callable[[], None] | None = None) -> None:
    """The links stale at the turn start (``stale_baseline.json``): their ids and pins, and
    the hashes they had then. Written by the prompt hook; the stop hook compares against it."""
    links = {r.link: {"pin": list(r.pin), "now": list(r.now)}
             for r in stale_rows(core, check=check)}
    from iaso.links import _git_text

    head = (_git_text(core.root, ["rev-parse", "--verify", "-q", "HEAD"]) or "").strip()
    _write_atomic(session_path(core.root, session) / "stale_baseline.json",
                  json.dumps({"turn": turn_id, "links": links, "head": head}))


class TurnState(NamedTuple):
    valid: bool          # a baseline of this very turn exists; without one nothing is held
    new: list[Row]       # stale now, not stale (in the same way) at the turn start
    before: list[Row]    # stale before the turn and not moved by it


def turn_state(core: Core, session: str, turn_id: str | None, *,
               check: Callable[[], None] | None = None) -> TurnState:
    data = _read_json(session_path(core.root, session) / "stale_baseline.json")
    if not isinstance(data, dict) or not turn_id or data.get("turn") != turn_id:
        return TurnState(False, [], [])
    links = data.get("links") if isinstance(data.get("links"), dict) else {}
    new, before = [], []
    for row in stale_rows(core, check=check):
        if row.now[1] == row.pin[1]:
            continue  # only the requirement moved: the agent rewording it is its resolution
        old = links.get(row.link)
        if isinstance(old, dict) and old.get("now") == list(row.now):
            before.append(row)
        else:
            new.append(row)
    return TurnState(True, new, before)


def unresolved(core: Core, session: str, state: TurnState) -> list[Row]:
    """This turn's stale links no open owner question holds: a link brought to the owner
    counts as resolved for the hold."""
    asked = asked_links(core, session)
    return [r for r in state.new if r.link not in asked]


HOLD_LINE = "iaso: {record}'s link to {what} is stale and unresolved ({link})"
HOLD_HOW = ("iaso: your change made each stale, so settle it before ending the turn: rerun "
            "its tests and repin it (iaso repin --after-tests <link>), or update the code or "
            "the record from your work's context so they agree and repin it; ask the owner "
            "with the question tool only when you cannot tell which is off. Held {n} of "
            "{max}.")
BEFORE_LINE = ("iaso: {n} links were already stale before this turn and are not held: "
               "{links}")


def hold_lines(rows: Sequence[Row], held: int, limit: int) -> list[str]:
    """The hold's reasons."""
    lines = [HOLD_LINE.format(record=r.record, what=r.what, link=r.link)
             for r in rows[:MAX_NOTICES]]
    if len(rows) > MAX_NOTICES:
        lines.append(f"iaso: +{len(rows) - MAX_NOTICES} more")
    lines.append(HOLD_HOW.format(n=held, max=limit))
    return lines


def before_line(rows: Sequence[Row]) -> str:
    names = [f"{r.record} ({r.what})" for r in rows[:MAX_NOTICES]]
    more = f", +{len(rows) - MAX_NOTICES} more" if len(rows) > MAX_NOTICES else ""
    return BEFORE_LINE.format(n=len(rows), links=", ".join(names) + more)


def once_per_session(root: Path | str, session: str, key: str) -> bool:
    """True the first time ``key`` is asked in this session (and remembers it)."""
    path = session_path(root, session) / "stale_listed.json"
    data = _read_json(path)
    data = dict(data) if isinstance(data, dict) else {}
    if key in data:
        return False
    data[key] = True
    try:
        _write_atomic(path, json.dumps(data))
    except OSError:
        pass
    return True


def listed(root: Path | str, session: str, key: str) -> bool:
    """Whether ``key`` was already listed in this session (``once_per_session``), unmarked."""
    data = _read_json(session_path(root, session) / "stale_listed.json")
    return isinstance(data, dict) and key in data


def queue_before(root: Path | str, session: str, key: str, line: str) -> None:
    """SR-111: a stop that holds nothing cannot reach the agent, so the before-the-turn line
    waits for the next prompt hook (``take_before``), which lists it."""
    try:
        _write_atomic(session_path(root, session) / "stale_before.json",
                      json.dumps({"key": key, "line": line}))
    except OSError:
        pass


def take_before(root: Path | str, session: str) -> str | None:
    """The queued before-the-turn line, read once and marked listed as it is handed over;
    None when none waits or it was listed already."""
    path = session_path(root, session) / "stale_before.json"
    data = _read_json(path)
    try:
        path.unlink()
    except OSError:
        pass
    if not isinstance(data, dict) or not data.get("line"):
        return None
    return str(data["line"]) if once_per_session(root, session, str(data.get("key"))) else None


def hold_count(root: Path | str, session: str, turn_id: str | None) -> int:
    data = _read_json(session_path(root, session) / "stale_holds.json")
    if isinstance(data, dict) and data.get("turn") == turn_id:
        try:
            return int(data.get("holds") or 0)
        except (TypeError, ValueError):
            return 0
    return 0


def set_hold_count(root: Path | str, session: str, turn_id: str | None, holds: int) -> None:
    try:
        _write_atomic(session_path(root, session) / "stale_holds.json",
                      json.dumps({"turn": turn_id, "holds": holds}))
    except OSError:
        pass


# --------------------------------------------------------------------------- owner questions
# An owner question about a stale link is a judge question (``judge.add_question``) whose job
# is ``stale:<link id>``; ``links._withdraw_settled_cards`` drops it once the link is current.


def _job(link: str) -> str:
    return f"stale:{link}"


def asked_links(core: Core, session: str) -> set[str]:
    """The links an open owner question of ``session`` holds."""
    from iaso.understand import judge

    return {str(q["job"])[6:] for q in judge.open_questions(core, session)
            if str(q.get("job") or "").startswith("stale:")}


def ask_owner(core: Core, session: str, *, link: str, record: str, topic: str, issue: str,
              options: Sequence[str], consequences: Sequence[str] = (), why: str = "",
              by: str = "", **_: Any) -> bool:
    """File the question about a stale link for the owner, to be asked with the question tool:
    the options in order, the first recommended with its reason. A question lacking its topic,
    its issue or two options is not filed (False): the link stays unresolved for the hold."""
    from iaso.understand import judge

    if not (topic.strip() and issue.strip()) or len(options) < 2:
        return False
    found = core.index().get(record)
    text = f"{topic}: {issue}"
    # issue #5: a question without each option's consequence and the recommendation's reason is
    # refused by the question tool's check (SR-267 EX-5), so the owner would never see it
    described = [str(c).strip() or f"Goes this way: {o}; the other options are left undone."
                 for c, o in zip([*consequences, *[""] * len(options)], options, strict=False)]
    why = why.strip() or "the model that read the change put it first"
    judge.add_question(core, session, {
        "key": judge.question_key(text), "job": _job(link),
        "records": [{"id": found.id, "hash": found.hash}] if found is not None else [],
        "principle": "", "blocking": False, "diagram": False, "reword": False,
        "question": text, "header": "Decision",
        "stale": {"link": link, "record": record, "topic": topic, "issue": issue,
                  "options": [str(o) for o in options], "by": by},
        "options": [{"label": f"{o} (Recommended)" if n == 0 else str(o),
                     "description": (f"{described[n]} Recommended: {why}" if why else described[n])
                     if n == 0 else described[n]} for n, o in enumerate(options)]})
    return True


def default_question(row: Row, record_title: str, other_title: str = "") -> dict[str, Any]:
    """The question the hold-open files when it lets a turn go with ``row`` unresolved."""
    from iaso.present import owner_text as words

    if row.what.startswith(("INT-", "SR-", "DEC-", "FEAT-", "NC-")):
        issue = words.STALE_ISSUE_RECORD.format(title=record_title, other=other_title or "it")
    else:
        issue = words.STALE_ISSUE_CODE.format(path=row.what, title=record_title)
    return {"link": row.link, "record": row.record, "topic": record_title, "issue": issue,
            "options": [words.STALE_OPTION_KEEP, words.STALE_OPTION_REWORD,
                        words.STALE_OPTION_UNDO],
            "consequences": [words.STALE_CONSEQUENCE_KEEP, words.STALE_CONSEQUENCE_REWORD,
                             words.STALE_CONSEQUENCE_UNDO], "why": words.STALE_WHY_KEEP}


def sessions(root: Path | str) -> list[str]:
    """Every session directory under ``.iaso/session`` (sorted)."""
    try:
        return sorted(e.name for e in os.scandir(state_dir(Path(root)) / "session")
                      if e.is_dir())
    except OSError:
        return []


# Where a shell command learns its session: iaso's own variable, then the id Claude Code
# gives every command it runs (the same id its hooks receive as ``session_id``), then
# Codex's thread id (its hooks receive it as ``session_id`` too).
SESSION_ENV = ("IASO_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID",
               "CODEX_THREAD_ID")
_NOT_A_TURN = frozenset({"default", "cli"})
_SESSION_CHARS = re.compile(r"[^A-Za-z0-9_-]+")


def _safe_session(value: str) -> str:
    """As ``hookio.safe_session_id``: the directory name the hooks use for this id."""
    cleaned = _SESSION_CHARS.sub("-", value).strip("-")
    return cleaned[:80] or "default"


def current_session(root: Path | str) -> str:
    """The session whose turn is in progress for this agent: ``IASO_SESSION_ID``, else the
    session id the host exposes to commands (``CLAUDE_CODE_SESSION_ID``), else the session
    with the newest turn file that holds a live ``turn_id`` and is not ``default``, ``cli``
    or a ``perf-*`` probe, else ``cli``. A card filed here is the one the stop hook of that
    session sees."""
    for name in SESSION_ENV:
        named = (os.environ.get(name) or "").strip()
        if named:
            return _safe_session(named)
    best, newest = "cli", -1
    try:
        entries = list(os.scandir(state_dir(Path(root)) / "session"))
    except OSError:
        return best
    for entry in entries:
        if entry.name in _NOT_A_TURN or entry.name.startswith("perf-"):
            continue
        turn_file = Path(entry.path) / "turn.json"
        try:
            stamp = turn_file.stat().st_mtime_ns
        except OSError:
            continue
        data = _read_json(turn_file)
        if not isinstance(data, dict) or not data.get("turn_id"):
            continue
        if stamp > newest:
            best, newest = entry.name, stamp
    return best


def turn_number(root: Path | str, session: str) -> int:
    """The turn's start time in seconds: the number a card is ordered by."""
    data = _read_json(session_path(root, session) / "turn.json")
    try:
        return int(float(data.get("turn_start") or 0)) if isinstance(data, dict) else 0
    except (TypeError, ValueError):
        return 0


def own_links(core: Core, session: str) -> set[str]:
    """DEC-668: the links this session's own change made stale: new in its current turn, to a
    file the turn changed itself. None without the turn's baseline (a pre-turn stale link, or
    a session the hooks do not follow); a link only a merge moved is not the session's."""
    turn = _read_json(session_path(core.root, session) / "turn.json")
    turn_id = str(turn.get("turn_id") or "") if isinstance(turn, dict) else ""
    new = turn_state(core, session, turn_id or None).new
    if not new:
        return set()
    data = _read_json(session_path(core.root, session) / "stale_baseline.json")
    changed = _own_paths(Path(core.root), str(data.get("head") or ""))
    return {r.link for r in new if r.what in changed}


def _own_paths(root: Path, head: str) -> set[str]:
    """The files changed here since ``head``: by commits that are no merge and, on a work
    branch, not in the default branch; and uncommitted ones, unless a merge or the like is in
    progress (its files are the other line's)."""
    from iaso.boundary.premerge import default_branch_of
    from iaso.links import _git_text
    from iaso.mergedriver.driver import git_operation

    def names(*args: str) -> set[str]:
        return {n for n in (_git_text(root, list(args)) or "").split("\0") if n.strip("\n")}

    found: set[str] = set()
    if git_operation(root) is None:
        found |= names("diff", "--name-only", "-z", "HEAD")
        found |= names("ls-files", "--others", "--exclude-standard", "-z")
    if head:
        default = default_branch_of(root)
        branch = (_git_text(root, ["rev-parse", "--abbrev-ref", "HEAD"]) or "").strip()
        known = _git_text(root, ["rev-parse", "--verify", "-q", default])
        outside = ["--not", default] if known and branch != default else []
        found |= {n.strip("\n") for n in names(
            "log", "--no-merges", "--name-only", "-z", "--format=", f"{head}..HEAD", *outside)}
    return found


def settle_drift(core: Core, session: str, rows: Sequence[Row],
                 waiting: set[str] | None = None, *,
                 budget_s: float | None = None) -> list[str]:
    """SR-175, DEC-061: check the requirement of each stale link is still covered before any
    card: its tests run, a model judges the meaning kept, and the link is repinned with a
    logged note (a wording-only change is recorded as an unconfirmed edit). A card is filed
    only when the model says the requirement should change fundamentally; a failure, an
    unreachable model or a change to send back stays unresolved (SR-174: with one line saying
    the check waits, returned; ``waiting`` collects the records it waits on). ``budget_s``
    (SR-310): the time the caller has left; the test runs and judge calls stay within it and a
    record not reached in time waits the same way, so the check never runs the hook into the
    watchdog. Never fails the stop."""
    import time

    from iaso import debug
    from iaso.judgment import waiting_line
    from iaso.links import CHANGED, NO_MODEL, OUT_OF_TIME, repin_after_tests

    said: list[str] = []
    end = None if budget_s is None else time.monotonic() + max(float(budget_s), 0.0)
    for record in sorted({r.record for r in rows}):
        left = None if end is None else end - time.monotonic()
        if left is not None and left <= 0:   # no repin starts once the time is gone
            if waiting is not None:
                waiting.add(record)
            line = waiting_line(core.root, "the stale check", OUT_OF_TIME)
            if line and line not in said:
                said.append(line)
            continue
        try:
            step = repin_after_tests(core, record, session=session, auto=True, budget_s=left,
                                     own=own_links(core, session))
        except Exception:  # noqa: BLE001 - an advisory lane never fails the stop
            continue
        cause = step.unreachable
        for link, why in step.refused:  # SR-325 EX-2; no model holds instead (SR-220 EX-5)
            # a change put to the owner (SR-300 EX-3) is handled, not a iaso failure; a
            # changed meaning is this session's to settle, no debug case (DEC-668), unless
            # its record waits for the judge and so the turn is not held for it
            theirs = not cause and why.startswith(CHANGED.split("{")[0])
            if (not theirs and not why.startswith(NO_MODEL) and why != OUT_OF_TIME
                    and link not in getattr(step, "asked", ())):
                debug.open_case(core.root, id=link, kind="stale-refused", target=link,
                                detail=why)
        handed = {d["link"] for d in getattr(step, "diagnoses", ()) if d.get("handed")}
        said += [f"iaso: {link}: {why}" for link, why in step.refused if link in handed]
        if cause and waiting is not None:
            waiting.add(record)
        line = waiting_line(core.root, "the stale check", cause) if cause else None
        if line:
            said.append(line)
    return said


def ask_lost_tests(core: Core, session: str) -> None:
    """SR-175 EX-2: a confirmed example whose every verified_by test is gone has lost its
    proof, so the owner is asked once whether the requirement should change."""
    from iaso.present import owner_text as words
    from iaso.understand import judge

    states = core.link_states()
    status = core.status(sorted({s.link.source for s in states}))
    proof: dict[tuple[str, str], list[LinkState]] = {}
    for s in states:
        if s.link.kind == "verified_by" and s.link.example:
            proof.setdefault((s.link.source, s.link.example), []).append(s)
    index = core.index()
    asked = {str(q.get("job")) for q in judge._logged_questions(core.root, session)} | {
        str(e.payload["asked"].get("job")) for e in core.events()
        if e.kind == "question-answer" and isinstance(e.payload.get("asked"), Mapping)}
    for (source, example), found in sorted(proof.items()):
        link = found[0].link.id
        if (any(s.state != "dangling" for s in found) or _job(link) in asked
                or status[source].confirmation != "confirmed"):
            continue
        title = index[source].title
        ask_owner(core, session, link=link, record=source, topic=title,
                  issue=words.STALE_ISSUE_LOST_TEST.format(title=title, example=example),
                  options=[words.STALE_OPTION_KEEP, words.STALE_OPTION_REWORD,
                           words.STALE_OPTION_UNDO],
                  consequences=[words.STALE_CONSEQUENCE_KEEP, words.STALE_CONSEQUENCE_REWORD,
                                words.STALE_CONSEQUENCE_UNDO], why=words.STALE_WHY_KEEP)
