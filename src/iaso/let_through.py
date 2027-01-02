"""What the checks that only warn here (``levels``) let through, listed at the landing: ``soften``
takes what would hold out of a merge's report; the rest lists what work already did."""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import date, timedelta
from typing import Any

from iaso import levels
from iaso.present import owner_text

KIND = "link-refresh"   # local (DEC-1214): it stays on the machine where the refresh ran
BY = "iaso-trial"        # as logged since SR-703
HEADER = "listed only, none of this holds the merge:"
# a report's section -> the check that lets it hold; what is in no row always holds
HOLDS = {"owner_holds": "merge.owner-words", "intent_conflicts": "merge.conflict",
         "stale_links": "merge.links", "untested_links": "merge.links", "links": "merge.links",
         "validate_errors": "merge.records", "outside": "merge.uncommitted",
         "untraced": "merge.untraced", "failing_tests": "merge.tests",
         "verify_lines": "merge.tests", "regressions": "merge.tests", "failing": "merge.tests",
         "unverified": "merge.tests", "proofs": "merge.proof", "questions": "merge.questions",
         "unapproved_sets": "merge.approval", "contradictions": "merge.contradiction"}


def _said(row: Any) -> str:
    """One row of a report's section, in a few words."""
    if isinstance(row, Mapping):
        keys = ("title", "titles", "question", "link", "line", "id", "record")
        row = next((row[k] for k in keys if row.get(k)), "")
        row = row if isinstance(row, str) else ", ".join(map(str, row))
    return " ".join(str(row).split())


def proof_lists(rows: Sequence[Mapping[str, Any]],
                unchecked_line: Callable[[Mapping[str, Any]], str]) -> list[str]:
    """The unproven deliveries as two counted lists, never cut short: those the evaluator
    checked and did not pass, each with its reason, and those not checked yet (one
    ``unchecked_line(row)`` each)."""
    failed = [r for r in rows if r.get("reason")]
    unchecked = [r for r in rows if not r.get("reason")]
    return [*([owner_text.PREMERGE_PROOFS_FAILED.format(n=len(failed))] if failed else []),
            *(owner_text.PREMERGE_PROOF_FAILED.format(**r) for r in failed),
            *([owner_text.PREMERGE_PROOFS_UNCHECKED.format(n=len(unchecked))]
              if unchecked else []),
            *("  " + unchecked_line(r) for r in unchecked),
            owner_text.PREMERGE_PROOFS_ASK.format(failed=len(failed), unchecked=len(unchecked))]


def soften(report: Any, root: Any, holding: Mapping[str, Sequence[Any]],
           merge: str = "") -> Any:
    """``report`` without what holds nothing here: each section of ``holding`` (what would hold,
    by the report's field) whose check does not block is emptied, noted, and listed in one line.
    ``soft`` names those checks: such a report passes, but it is never a green one. ``merge``:
    the commits git is merging or pushing now, for which each check that holds or would is
    counted; "" for a report that only looks."""
    by: dict[str, list[str]] = {}
    gone: dict[str, list[str]] = {}
    for field, rows in holding.items():
        if rows:
            by.setdefault(HOLDS[field], []).extend(filter(None, map(_said, rows)))
            if levels.level(HOLDS[field], root) != levels.BLOCK:
                gone.setdefault(HOLDS[field], []).append(field)
    lines = []
    for check, rows in by.items():
        if merge:
            levels.count_once(check, "\n".join(rows), root, merge)
        if check not in gone or levels.level(check, root) != levels.WARN:   # silent: only counted
            continue
        if check == "merge.proof":  # one entry, and first: a long list of entries is cut
            listed = proof_lists(holding["proofs"], lambda r: f'  "{r["title"]}"')
            lines.insert(0, "\n".join([f"  {check} ({levels.CHECKS[check]}):",
                                       *("  " + line for line in listed)]))
            continue
        more = f" and {len(rows) - 3} more" if len(rows) > 3 else ""
        line = f"{'; '.join(rows[:3])}{more}"
        lines.append(f"  {check} ({levels.CHECKS[check]}): {line}")
    if not gone:
        return report
    empty = {f: type(getattr(report, f))() for fields in gone.values() for f in fields
             if hasattr(report, f)}
    return replace(report, **empty, soft=tuple(gone), let_through=(*lines, *report.let_through))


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
    if levels.level("merge.links", core.root) == levels.BLOCK:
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


def other_lines(core: Any, paths: Sequence[str]) -> list[str]:
    """The combined wordings and dropped limits of the work in ``paths`` (changed files)."""
    if levels.BLOCK == levels.level("ask.version", core.root) == levels.level(
            "ask.judge", core.root):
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
