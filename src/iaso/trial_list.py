"""SR-703: what the trial let through, listed at the landing, and the one moved link that still
holds it: a link whose refresh the judge refused on its meaning."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import date, timedelta
from typing import Any

from iaso import trial

KIND = "link-refresh"   # local (DEC-1214): it stays on the machine where the refresh ran
BY = "iaso-trial"
HEADER = "listed by the trial (none of this holds the merge; a link holds the next push):"


def _end(link: Any) -> str:
    t = link.target
    return str(t.record or t.test or "::".join(filter(None, (t.path, t.symbol))))


def _key(link: Any) -> tuple[Any, ...]:
    """A link as pinned: an accepted refresh gives it a new pin, so older notes are not its own."""
    pin = link.pin
    return (link.source, link.kind, _end(link), pin and pin.source, pin and pin.target)


def note_refused(core: Any, result: Any, states: Iterable[Any]) -> None:
    """One entry per link a refresh left stale; ``meaning`` when the judge says it changed. In
    the main checkout's log: a work copy is removed, with its own log, before its branch lands."""
    if not trial.on(core.config, "links"):
        return
    from iaso.api import open_core
    from iaso.paths import holds_records
    from iaso.workcopy import _git, main_root

    try:
        folder = _git(core.root, "rev-parse", "--show-prefix").strip()   # iaso in a subfolder
        into = open_core(main_root(core.root) / folder)
        into = into if holds_records(into.root) else core
    except (OSError, RuntimeError):     # not a git checkout
        into = core
    why = dict(result.refused)
    for link in (s.link for s in states if s.link.id in why):
        into.log_append("events", "link-refresh", {
            "link": link.id, "key": list(_key(link)), "meaning": link.id in result.changed,
            "why": " ".join(why[link.id].split())[:300]})


def _logged(core: Any, kind: str, since: str = "") -> list[Any]:
    """This checkout's entries and those of the repository's other ones."""
    from iaso.log import kinds_of_other_checkouts

    return [*core.log_read("events", [kind]),
            *kinds_of_other_checkouts(core.paths, (kind,), since=since)]


def _tried(core: Any, ids: Collection[str]) -> list[tuple[Any, list[Mapping[str, Any]]]]:
    """Each link of ``ids``, with the notes of its refreshes that failed, oldest first."""
    notes: dict[tuple[Any, ...], list[Mapping[str, Any]]] = {}
    for entry in _logged(core, KIND):
        notes.setdefault(tuple(entry.payload.get("key") or ()), []).append(entry.payload)
    return [(x, notes.get(_key(x)) or [])
            for r in core.index().values() for x in r.links if x.id in ids]


def last_failures(core: Any, ids: Collection[str]) -> dict[str, str]:
    """Why the last refresh of each link of ``ids`` failed, where one was noted."""
    return {link.id: str(tried[-1].get("why")) for link, tried in _tried(core, ids) if tried}


def split_links(core: Any, ids: Collection[str], main: bool) -> tuple[set[str], list[str]]:
    """The stale links of ``ids`` that hold a landing, and a line for each other one. Into a work
    branch (not ``main``) nothing is held."""
    if not ids:
        return set(), []
    held: set[str] = set()
    lines = []
    for link, tried in _tried(core, ids):
        refused = next((n for n in tried if n.get("meaning")), None)
        if refused and main:
            held.add(link.id)
            continue
        said = "no refresh recorded here" if not tried else (
            f"refresh refused, it will hold the landing: {refused['why']}" if refused
            else f"refresh tried: {tried[-1].get('why')}")
        lines.append(f"  moved link {link.id} -> {_end(link)}: {said}")
    return held, lines


def other_lines(core: Any, paths: Sequence[str]) -> list[str]:
    """The combined wordings and dropped limits of the work in ``paths`` (changed files)."""
    if not trial.started():
        return []
    index = core.index()
    changed = set(paths)
    out = [f"  one wording for {e.payload.get('record')}, keeping what both branches ask for"
           for e in core.log_read("events", ["conflict-resolution"])
           if e.payload.get("by") == BY and any(p.endswith(f"/{e.name}") for p in changed)]
    since = (date.today() - timedelta(days=30)).strftime("%Y%m%d")   # a cap on the files read
    limits: dict[tuple[str, str], bool] = {}    # (record, limit) -> still in it as it is now
    for entry in _logged(core, "verdict", since):
        record = index.get(str(entry.payload.get("id")))
        if record is not None and record.path in changed:
            for text in entry.payload.get("limits") or ():
                limits[record.id, text] = limits.get((record.id, text), False) or (
                    record.hash == entry.payload.get("hash"))
    out += [f"  {rid}: {'still has' if still else 'dropped'} a limit your words do not have: "
            f"{text}" for (rid, text), still in limits.items()]
    return list(dict.fromkeys(out))
