"""INT-189, SR-703: the two-week trial that relaxes four checks. This file is the whole switch:
a merge that changes it is held for the owner (``holds``), but for ending the trial early."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any

UNTIL = ""   # the last day, YYYY-MM-DD; written by the merge that lands the trial
RULES = ("links", "stages", "wording", "readings")
FILE = "src/iaso/trial.py"
_UNTIL = re.compile(r'^UNTIL = "(\d{4}-\d{2}-\d{2}|)".*$', re.M)


def started() -> bool:
    """This machine opted in (``~/.config/iaso/trial``) to a trial that has a date, past or not."""
    try:
        date.fromisoformat(UNTIL)
        return (Path.home() / ".config" / "iaso" / "trial").is_file()
    except (ValueError, OSError, RuntimeError):
        return False


def on(config: Any, rule: str, today: date | None = None) -> bool:
    """``rule`` is relaxed here and now. Anything unreadable means the check works as before."""
    return (getattr(getattr(config, "trial", None), rule, None) is True and started()
            and (today or date.today()) <= date.fromisoformat(UNTIL))


def holds(root: Path, base: str, tip: str) -> list[str]:
    """SR-703 EX-11: what ``base..tip`` does to start or stretch the trial, one line each."""
    import yaml

    from iaso.boundary.premerge import _git

    def text(rev: str, path: str) -> str:
        return _git(root, "show", f"{rev}:{path}") or ""

    def off(rev: str) -> set[str]:
        try:
            data = yaml.safe_load(text(rev, ".iaso/config.yaml")) or {}
        except yaml.YAMLError:
            return set()
        rules = data.get("trial") if isinstance(data, dict) else None
        if rules is None:
            return set()
        return {r for r in RULES if not isinstance(rules, dict) or rules.get(r, True) is not True}

    out = []
    before, after = text(base, FILE), text(tip, FILE)
    was, now = _UNTIL.search(before), _UNTIL.search(after)
    if after and now is None:
        out.append(f"  {FILE}: the trial's end date cannot be read")
    elif now and now[1] > (was[1] if was else ""):
        out.append(f"  the trial of the relaxed checks would run until {now[1]}"
                   + (f", not {was[1]}" if was and was[1] else ""))
    elif now and now[1] and _UNTIL.sub("", before) != _UNTIL.sub("", after):
        out.append(f"  {FILE}: how the trial decides what is relaxed changes")
    return out + [f"  the trial would relax the {r} check again in this project"
                  for r in sorted(off(base) - off(tip))]
