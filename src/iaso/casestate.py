"""SR-657: the one reader of a debug case's state. Every place that shows a case (the list, the
loops, the sweep, the counts) reads its state, next step and order here, so no two disagree. Pure
functions over the case's own fields: no git, no test, no model."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any

FOUND, FIXING, WAITING, OWNER = "found", "being fixed", "waiting", "needs the owner"
READY, CONFIRMED, CLOSED = "fix ready", "confirmed", "closed"
LANDED = "landed, not proven"      # SR-356's words: in main, not yet tried again there
DONE = frozenset({CONFIRMED, CLOSED})
HOLDS_UP = frozenset({"landing-step", "validate"})     # iaso's own landing steps hold every branch


def _alive(pid: Any) -> bool:
    from iaso.progress import _alive as alive

    return alive(pid)


def state(row: Mapping[str, Any], alive: Callable[[Any], bool] = _alive) -> str:
    """The case's one state. Only a question the owner can answer reads ``needs the owner``."""
    if row.get("state") != "open":
        if row.get("closed"):
            return CLOSED
        if row.get("proven"):
            return CONFIRMED
        if row.get("landed"):
            return LANDED
        if row.get("branch"):
            return READY
        # a refused link whose rerun passed was tried again; anything else kept no reason
        return CONFIRMED if row.get("kind") == "stale-refused" else CLOSED
    stage = str(row.get("stage") or "")
    if row.get("question") or (stage == "owner" and not (row.get("waiting") or row.get("report"))):
        return OWNER
    if stage in ("fix", "tests") and alive(row.get("pid")):
        return FIXING
    return WAITING if waits_on(row) else FOUND


def unfinished(row: Mapping[str, Any]) -> bool:
    """Not at its end yet: a fix that is only ready, or landed and not tried again, is not."""
    return state(row) not in DONE


def waits_on(row: Mapping[str, Any]) -> str:
    """What an open case waits on, in words; empty when nothing holds it."""
    if row.get("duplicate_of"):
        return f"{row['duplicate_of']}, the same defect"
    if row.get("parked"):
        return "the same failure happening again: the owner left it parked"
    if row.get("waiting"):
        return str(row["waiting"])
    if row.get("stopped"):
        return "the owner's next turn, to be asked about with the others that stopped"
    if row.get("stage") == "held":
        return "a judge model"
    if row.get("stage") == "turn":
        return "the fix that is running"
    missing = str(row.get("report") or "").strip().rpartition("Missing: ")[2]
    return missing.partition(". The attempts are commits on")[0]


def next_step(row: Mapping[str, Any], alive: Callable[[Any], bool] = _alive) -> tuple[str, str]:
    """``(the next step, who acts)`` for an unfinished case; two empty words for a done one."""
    now = state(row, alive)
    if now == FIXING:
        tests = row.get("stage") == "tests"
        return ("the tests of its fix end" if tests else f"round {row.get('round')} ends"), "IASO"
    return {FOUND: ("check it and find its cause", "IASO"),
            WAITING: (f"waits on {waits_on(row)}", "IASO"),
            OWNER: ("answer its question", "the owner"),
            READY: (f"clear what holds {row.get('branch')}: {row['held']}" if row.get("held")
                    else f"land {row.get('branch')}", "the coordinator"),
            LANDED: ("try again what first failed, on the landed build", "an agent"),
            }.get(now, ("", ""))


def since(row: Mapping[str, Any]) -> float:
    """When the case took its state; an older case knows only when it was opened."""
    return float(row.get("since") or row.get("opened") or 0)


def order(rows: Iterable[Mapping[str, Any]],
          alive: Callable[[Any], bool] = _alive) -> list[Mapping[str, Any]]:
    """SR-658: the unfinished cases: those holding up other work, then fixes ready to land,
    then the rest, oldest first."""
    rows = list(rows)
    needed = {str(r.get("duplicate_of")) for r in rows if r.get("duplicate_of")}
    todo = [(r, state(r, alive)) for r in rows]

    def rank(item: tuple[Mapping[str, Any], str]) -> tuple[int, float, str]:
        row, now = item
        first = row.get("kind") in HOLDS_UP or str(row.get("id")) in needed
        return (0 if first else 1 if now == READY else 2,
                float(row.get("opened") or 0), str(row.get("id")))

    return [r for r, _ in sorted(((r, s) for r, s in todo if s not in DONE), key=rank)]
