"""The owner's text beside the entries that were split from it (DEC-116, DEC-232).

A shared entry (approval, revocation, conflict-resolution, waiver) is committed with the
outcome and ``<field>_digest`` in place of the text the owner typed; the text is a local
``owner-words`` entry. ``joined`` gives an entry's payload with the text put back where this
machine has it, and without it where it does not: a reader never fails for want of words.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Any

from iaso.log import OWNER_TEXT_FIELDS, OWNER_TEXT_RECORD_FIELDS


def events_of(core: Any, kinds: Collection[str]) -> Sequence[Any]:
    """The events of ``kinds`` only, without loading the other kinds where the core can read
    that way (a long-lived reader stays small as the log grows, report-30e224a3)."""
    reader = getattr(core, "events_of", None)
    if reader is not None:
        return reader(kinds)
    return [e for e in core.events() if e.kind in kinds]


def held(core: Any) -> dict[str, Any]:
    """Digest -> the text of every ``owner-words`` entry this machine can read, but none filed
    under another text's digest (SR-537): it would stand in for the owner's words."""
    from iaso.approvals import prompt_digest
    from iaso.log import words_digest

    said = ((str(e.payload.get("digest")), e.payload.get("text"))
            for e in events_of(core, ("owner-words",)) if e.kind == "owner-words")
    return {digest: text for digest, text in said
            if digest == words_digest(text) or (isinstance(text, str)
                                                and digest == prompt_digest(text))}


def joined(core: Any, entry: Any, said: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """``entry``'s payload with its split fields put back from ``said`` (``held(core)``)."""
    payload = dict(entry.payload)
    fields = OWNER_TEXT_FIELDS.get(entry.kind, ())
    if not any(f"{f}_digest" in payload and f not in payload for f in fields):
        return payload
    said = held(core) if said is None else said
    for field in fields:
        digest = payload.get(f"{field}_digest")
        if field not in payload and digest in said:
            payload[field] = said[str(digest)]
    return payload


def joined_records(core: Any, entry: Any, said: Mapping[str, Any] | None = None
                   ) -> list[Any]:
    """``entry``'s ``records`` items with the text split out of them (a rejection's premise)
    put back from ``said`` where this machine holds it; an item whose words are elsewhere
    keeps its digest only (report-0078885f)."""
    items = list(entry.payload.get("records") or ())
    fields = OWNER_TEXT_RECORD_FIELDS.get(entry.kind, ())
    if not any(isinstance(i, Mapping) and f"{f}_digest" in i and f not in i
               for i in items for f in fields):
        return items
    said = held(core) if said is None else said
    out: list[Any] = []
    for item in items:
        if isinstance(item, Mapping):
            item = dict(item)
            for field in fields:
                digest = item.get(f"{field}_digest")
                if field not in item and digest in said:
                    item[field] = said[str(digest)]
        out.append(item)
    return out


def unavailable(core: Any, entry: Any) -> bool:
    """Whether ``entry`` was split from text this machine does not hold: its outcome stands and
    nothing is re-checked against words that are not here (DEC-116)."""
    joined_ = joined(core, entry) if core is not None else dict(entry.payload)
    return any(f"{f}_digest" in joined_ and f not in joined_
               for f in OWNER_TEXT_FIELDS.get(entry.kind, ()))
