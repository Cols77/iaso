"""SR-633: the owner's comments on a part of the loop's design page.

A comment is logged as the owner's own words, never committed, and queued for the session that
works on the loop. One it has not read passes to the session that takes the loop over
(DEC-1018)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from iaso import study

COMMENT = "room-comment"
VIA = "design-page"


def _trees(root: Path) -> list[Path]:
    from iaso.understand import loops

    return list(dict.fromkeys([Path(root), *(w.path for w in loops.checkouts(root))]))


def _loop(roots: list[Path], page: str) -> tuple[Path, str] | None:
    """The checkout and session of the open loop the page belongs to."""
    from iaso.understand import cmd_intent

    found = [(str(d.get("opened_at")), r, p.parent.parent.name)
             for r in roots for p, d in cmd_intent.loops(r)
             if d.get("preview_loop") == page and not d.get("handed_to")
             and not cmd_intent._passed(d, "build")]
    return max(found, key=lambda f: f[0])[1:] if found else None


def add(root: Path, slug: str, part: Any, text: Any) -> None:
    from iaso.api import open_core
    from iaso.study import living
    from iaso.understand import loops

    found = study.get(root, slug)
    if not found.get("stage"):
        raise ValueError("only a loop's design page takes comments")
    if part not in living.parts(found["body"]):
        raise ValueError("this part is no longer on the page; open it again")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("there is nothing to send")
    roots = _trees(root)
    held = _loop(roots, found["loop"])
    if held is None:
        raise ValueError("this loop is closed: say it to a session, or open a new loop")
    where, session = held
    entry = {"id": uuid.uuid4().hex, "loop": found["loop"], "part": part, "text": text.strip(),
             "stage": found["stage"], "version": found["version"],
             "sent_at": datetime.now(UTC).isoformat(timespec="microseconds"), "via": VIA}
    open_core(where).log_append("events", COMMENT, entry)
    target = loops.session_root(roots, session, loops.claude_sessions(), where) or where
    loops.append_inbox(target, session, entry)


def of(root: Path, page: str) -> list[dict[str, Any]]:
    """The owner's comments on the page, oldest first, each with whether the agent read it. An
    entry logged from an agent's shell is not the owner's and is left out."""
    from iaso import log
    from iaso.paths import IasoPaths, state_dir
    from iaso.understand import loops

    roots = _trees(root)
    found = {e.payload["id"]: e.payload for r in roots
             if IasoPaths(r).log_kind_dir(COMMENT).is_dir()
             for e in log.read(IasoPaths(r), "events", kinds=[COMMENT])
             if e.marker == "none" and e.payload.get("loop") == page}
    if not found:
        return []
    read = {str(m.get("id")) for r in roots
            for path in (state_dir(r) / "session").glob(f"*/{loops.DELIVERED}")
            for m in loops._lines(path)}
    return [{"id": i, "part": c["part"], "text": c["text"], "read": i in read}
            for i, c in sorted(found.items(), key=lambda kv: str(kv[1]["sent_at"]))]


def hand_over(root: Path, page: str, old: str, new: str) -> None:
    """The comments the session a loop is taken from never read go to the one taking it."""
    from iaso.paths import state_dir
    from iaso.understand import loops

    if old == new:
        return
    unread = {c["id"] for c in of(root, page) if not c["read"]}
    roots = _trees(root)
    waiting = {m["id"]: m for r in roots
               for m in loops._lines(state_dir(r) / "session" / old / loops.INBOX)
               if m.get("id") in unread}
    target = loops.session_root(roots, new, loops.claude_sessions(), root) or root
    for m in sorted(waiting.values(), key=lambda m: str(m["sent_at"])):
        loops.append_inbox(target, new, m)


def label(got: list[Mapping[str, Any]]) -> list[str]:
    """What the agent reads: the owner's words unchanged, with the part each is about."""
    if not got:
        return []
    said = " ".join(f"on \u201c{m['part']}\u201d: \u00ab{m['text']}\u00bb" for m in got)
    return [f"iaso: the owner commented on the loop's design page, {said}. Revise the design on "
            "it; a choice it raises is asked through the question tool, never on the page."]
