"""``open_core``: the CoreAPI every other lane builds on (spec 12.1, 12.2)."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from iaso import hashing as _hashing
from iaso import log as _log
from iaso.config import Config, load_config
from iaso.contracts import (
    Link,
    LinkKind,
    LinkState,
    LogEntry,
    LogStream,
    Record,
    RecordKind,
    RecordStatus,
    Target,
)
from iaso.hashing import hash_target as _hash_target
from iaso.paths import IasoPaths
from iaso.store import Store


class Core:
    """CoreAPI over one repository. Reads are cached per instance; writes invalidate."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.paths = IasoPaths(self.root)
        self.store = Store(self.paths)
        self._config: Config | None = None
        self._events: list[LogEntry] | None = None
        self._order: list[tuple[str, str, int]] | None = None   # log.chain_order, no bulk
        self._words: list[LogEntry] | None = None
        self._checked: Any = None       # what confirm.checked found of these events
        self._watched: list[str] = []       # log.watched and log.signs, as of what is held
        self._signs: list[int] = []
        self._log_generation = 0   # moves on each append through this core (the status memo)
        # inside one hook process (hashing.stat_cached) statuses and link states are computed
        # once: kept while the record index, the events and the link-end hashes are the same
        self._ends_memo: tuple[Any, dict[str, set[str]]] | None = None
        self._link_basis: tuple[Any, int] | None = None
        self._link_memo: dict[str, list[LinkState]] = {}
        self._status_basis: tuple[Any, Any, int] | None = None
        self._status_memo: dict[str, RecordStatus] | None = None

    def _links_memo_valid(self) -> bool:
        """True when link states may be kept (a hook process); drops them once the record
        index or the link-end hashes moved."""
        if not _hashing.ends_memo_active():
            self._link_basis = None
            self._link_memo = {}
            return False
        basis = (self.store.index(), _hashing.ends_generation())
        old = self._link_basis
        if old is None or old[0] is not basis[0] or old[1] != basis[1]:
            self._link_basis = basis
            self._link_memo = {}
        return True

    def _status_memo_valid(self) -> bool:
        """The same for statuses, which also rest on the events."""
        if not self._links_memo_valid():
            self._status_basis = None
            self._status_memo = None
            return False
        self._look()
        basis = (self.store.index(), self._log_generation, _hashing.ends_generation())
        old = self._status_basis
        if (old is None or old[0] is not basis[0] or old[1] != basis[1]
                or old[2] != basis[2]):
            self._status_basis = basis
            self._status_memo = None
        return True

    # -- configuration and caches
    @property
    def config(self) -> Config:
        if self._config is None:
            self._config = load_config(self.root)
        return self._config

    def events(self) -> list[LogEntry]:
        """Every entry of the events stream (both formats) but ``log.BULK_KINDS``, cached for
        this instance until any checkout logs something: those two are nearly the whole log,
        and ``events_of`` reads them."""
        self._look()
        if self._events is None:
            self._order = self._order or _log.chain_order(self.paths, "events", bulk=False)
            wanted = {kind for _, kind, _ in self._order} - _log.BULK_KINDS
            own = _log.read_kinds(self.paths, "events", wanted, order=self._order)
            held = {e.digest for e in own}      # DEC-116: the owner's words other checkouts hold
            more = [e for e in self._other_words() if e.digest not in held]
            self._events = sorted(more + own, key=lambda e: e.at) if more else own
        return self._events

    def _other_words(self) -> list[LogEntry]:
        """What the owner said in the other checkouts, read once: thousands of files."""
        if self._words is None:
            self._words = _log.other_checkouts(self.paths)
        return self._words

    def _look(self) -> None:
        """Drop what is held once another process logged something: a program that runs on (a
        worker between two jobs) sees the answer the owner gives meanwhile."""
        if self._watched and _log.signs(self._watched) == self._signs:
            return
        if self._watched:
            self.forget_log()
        self._watched = _log.watched(self.paths)
        self._signs = _log.signs(self._watched)     # before the read: what comes during it shows

    def forget_log(self) -> None:
        """Drop what this core holds of the log (a long-lived reader, between passes)."""
        self._events = None
        self._words = None
        self._checked = None
        self._order = None
        self._log_generation += 1

    def events_of(self, kinds: Iterable[str]) -> list[LogEntry]:
        """The entries of ``kinds`` only, in order, with the owner's words other checkouts
        hold (DEC-116). Only those kinds' payloads are loaded; the instance keeps the log's
        order alone (names and kinds) until ``forget_log``, so a long-lived reader (the
        worker's upkeep) stays small as the log grows."""
        wanted = set(kinds)
        self._look()
        if self._events is not None and wanted.isdisjoint(_log.BULK_KINDS):   # already paid for
            return [e for e in self._events if e.kind in wanted]
        bulk = wanted & _log.BULK_KINDS     # their order is read for the one who names them only
        if self._order is None and not bulk:   # the log's order, no payloads, until forget_log
            self._order = _log.chain_order(self.paths, "events", bulk=False)
        own = _log.read_kinds(self.paths, "events", wanted,
                              order=None if bulk else self._order)
        if not wanted & _log.OWNER_WORDS_KINDS:
            return own
        held = {e.digest for e in own}
        more = [e for e in self._other_words() if e.kind in wanted and e.digest not in held]
        return sorted(more + own, key=lambda e: e.at) if more else own

    # -- CoreAPI
    def index(self) -> Mapping[str, Record]:
        return self.store.index()

    def status(self, ids: Iterable[str] | None = None) -> Mapping[str, RecordStatus]:
        from iaso.confirm import statuses

        if not self._status_memo_valid():
            return statuses(self, ids)
        if self._status_memo is None:
            if ids is not None:
                return statuses(self, ids)
            self._status_memo = statuses(self, None)
        if ids is None:
            return dict(self._status_memo)
        return {i: self._status_memo[i] for i in ids if i in self._status_memo}

    def link_states(self, ids: Iterable[str] | None = None) -> Sequence[LinkState]:
        from iaso.links import link_states

        if not self._links_memo_valid():
            return link_states(self, ids)
        index = self.index()
        selected = list(index) if ids is None else [i for i in ids if i in index]
        missing = [i for i in selected if i not in self._link_memo]
        if missing:
            computed = link_states(self, missing)
            for record_id in missing:
                self._link_memo[record_id] = []
            for state in computed:
                self._link_memo[state.link.source].append(state)
        return [state for i in selected for state in self._link_memo[i]]

    def records_for_paths(self, paths: Iterable[str]) -> Mapping[str, tuple[str, ...]]:
        from iaso.links import records_for_paths

        return records_for_paths(self, paths)

    def relevant(self, text: str, limit: int = 5) -> Sequence[tuple[str, float]]:
        from iaso.query import relevant

        return relevant(self, text, limit)

    def brief_lines(self, max_lines: int = 30) -> list[str]:
        from iaso.query import brief_lines

        return brief_lines(self, max_lines)

    def hash_target(self, target: Target) -> str | None:
        return _hash_target(self.root, self.index(), target)

    def write_record(self, kind: RecordKind, fields: Mapping[str, Any], body: str = "",
                     *, record_id: str | None = None) -> Record:
        return self.store.write_record(kind, fields, body, record_id=record_id)

    def add_link(self, source: str, kind: LinkKind, target: Target,
                 example: str | None = None) -> Link:
        from iaso.links import add_link

        return add_link(self, source, kind, target, example)

    def log_append(self, stream: LogStream, kind: str,
                   payload: Mapping[str, Any]) -> LogEntry:
        try:
            return _log.append(self.paths, stream, kind, payload)
        finally:
            if stream == "events":
                self.forget_log()

    def log_append_many(self, stream: LogStream,
                        entries: Sequence[tuple[str, Mapping[str, Any]]], *,
                        at: float | None = None) -> list[LogEntry]:
        try:
            return _log.append_many(self.paths, stream, entries, at=at)
        finally:
            # A failed batch can have persisted a prefix, which subsequent jobs must see.
            if stream == "events":
                self.forget_log()

    def log_read(self, stream: LogStream, kinds: Iterable[str] | None = None,
                 since_offset: int = 0, *,
                 since: Collection[str] | None = None,
                 having: Collection[str] = ()) -> Iterator[LogEntry]:
        return _log.read(self.paths, stream, kinds, since_offset, since=since, having=having)


def open_core(root: Path) -> Core:
    return Core(Path(root))
