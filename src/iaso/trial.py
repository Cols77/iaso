"""INT-189, SR-703: the two-week trial that relaxes four checks. This file is the whole switch:
a merge that changes it is held for the owner (``holds``), but for ending the trial early."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

UNTIL = "2027-01-12"   # the last day, YYYY-MM-DD; a later one is held for the owner
RULES = ("links", "stages", "wording", "readings")
FILE = "src/iaso/trial.py"
_UNTIL = re.compile(r'^UNTIL = "(\d{4}-\d{2}-\d{2}|)"(?: +#[^\n]*)?$', re.M)


def _relaxed() -> set[str]:
    """The rules this machine's file (``~/.config/iaso/trial``) relaxes: all four, but for each
    ``<rule>: off`` line. No file, or a line that says something else, relaxes none."""
    try:
        text = (Path.home() / ".config" / "iaso" / "trial").read_text(encoding="utf-8")
    except (OSError, RuntimeError, UnicodeError):
        return set()
    lines = {" ".join(line.split()) for line in text.splitlines()} - {"", "on"}
    off = {rule for rule in RULES if f"{rule}: off" in lines}
    return set(RULES) - off if len(off) == len(lines) else set()


def started() -> bool:
    """This machine opted in to a trial that has a date, past or not."""
    try:
        date.fromisoformat(UNTIL)
    except ValueError:
        return False
    return bool(_relaxed())


def on(rule: str, today: date | None = None) -> bool:
    """``rule`` is relaxed on this machine now, in every project. Anything unreadable means the
    check works as before."""
    return (started() and rule in _relaxed()
            and (today or date.today()) <= date.fromisoformat(UNTIL))


def holds(root: Path, base: str, tip: str) -> list[str]:
    """SR-703 EX-11: what ``base..tip`` does to start, stretch or widen the trial, one line each.
    Of a change to this file only two are free: an earlier or empty end date, and its removal."""
    from iaso.boundary.premerge import _git

    def text(rev: str, path: str) -> str:
        return _git(root, "show", f"{rev}:{path}") or ""

    out = []
    before, after = text(base, FILE), text(tip, FILE)
    was, now = _UNTIL.search(before), _UNTIL.search(after)
    if after and now and now[1] > (was[1] if was else ""):
        out.append(f"  the trial that relaxes four checks would run until {now[1]}"
                   + (f", not {was[1]}" if was and was[1] else ""))
    elif after and (not now or _UNTIL.sub("", before, count=1) != _UNTIL.sub("", after, count=1)):
        out.append(f"  {FILE}: what decides that a check is relaxed changes")
    if _git(root, "ls-tree", "--name-only", tip, f"{FILE.removesuffix('.py')}/"):
        out.append(f"  {FILE.removesuffix('.py')}/ would take the place of {FILE}")
    return out
