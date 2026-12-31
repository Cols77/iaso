"""SR-719: one line for the agent on every evaluator check that failed or was lost, at a session's
start and again only when it changes. It asks and stops nothing: calling the loop done
(``gate.proof``) and the merge into main (``merge.proof``) hold by their own levels."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

from iaso import levels

NAMED = 3


def _candidates(core: Any, ids: list[str]) -> list[Any]:
    """The requirements of ``ids`` whose own record says a check failed."""
    from iaso.capture import proof

    index = core.index()
    return [r for i in ids if (r := index.get(i)) is not None and r.kind == "requirement"
            and (proof.evidence_of(r) or {}).get("passed") is False]


def _failed(core: Any, found: list[Any]) -> list[Any]:
    """Those of ``found`` whose last evaluator verdict, on their words as they stand, is no."""
    from iaso.capture import proof
    from iaso.query import retired_ids
    from iaso.words import events_of

    if not found:
        return []
    last: dict[str, tuple[str, Any]] = {}
    for entry in events_of(core, (proof.VERIFIED, proof.NOT_VERIFIED, proof.OVERRULED)):
        last[str(entry.payload.get("record"))] = (entry.kind, entry.payload.get("hash"))
    retired = retired_ids(core.index())
    return [r for r in found
            if last.get(r.id) == (proof.NOT_VERIFIED, r.hash) and r.id not in retired]


def runs(root: Path) -> list[dict[str, Any]]:
    """The cloud runs started from this checkout whose verdict is not saved."""
    from iaso.paths import IasoPaths

    store, out = IasoPaths(root).owner_store(), []
    for path in sorted((store / "cloud").glob("*.json")) if store else ():
        try:
            job = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(job, dict) and job.get("root") == str(root.resolve()):
            out.append(job)
    return out


def _overdue(job: dict[str, Any], now: float) -> bool:
    """Past its own time limit: over, or its machine went off."""
    try:
        sent = time.mktime(time.strptime(str(job["run"])[:15], "%Y%m%dT%H%M%S"))
        return now - sent > 60 * max(float(e["minutes"]) for e in job["evaluations"])
    except (KeyError, TypeError, ValueError):
        return False


def line(core: Any, session: str, now: float | None = None) -> Any:
    """The line (``delta.Line``), or None: nothing to say, or the check is silent or off here."""
    from iaso.capture.proof import evidence_of
    from iaso.paths import state_dir
    from iaso.present.delta import Line, read_seen, seen_path
    from iaso.understand import cmd_intent

    root = Path(core.root)
    intents = [str(d["intent"]) for _, d in cmd_intent.loops(root, session)
               if d.get("intent") and not d.get("handed_to")] if session else []
    check = "gate.proof" if intents or levels._work_copy(root) else "merge.proof"
    level = levels.level(check, root)
    if level not in (levels.BLOCK, levels.WARN):
        return None
    index = core.index()
    # a work copy with no loop of this session answers for its own runs, not for main's records
    ids = [i for n in intents for i in cmd_intent.requirements_of(core, n)] if intents \
        else [] if check == "gate.proof" else sorted(index)
    found = _candidates(core, list(dict.fromkeys(ids)))
    jobs = [(", ".join(job.get("given") or ()), bool(job.get("lost")), job)
            for job in runs(root)]
    jobs = [j for j in jobs if j[1] or _overdue(j[2], time.time() if now is None else now)]
    state = hashlib.sha256(repr((level, [(r.id, r.hash, (evidence_of(r) or {}).get("at"))
                                         for r in found], [j[:2] for j in jobs])
                                ).encode()).hexdigest()[:16]
    if session and read_seen(seen_path(state_dir(root) / "session", session)
                             ).get("evaluator") == state:
        return None         # said already: the log is not read for it at every message
    failed = _failed(core, found)
    said = []
    if failed:
        more = f" and {len(failed) - NAMED} more" if len(failed) > NAMED else ""
        said.append(f"{len(failed)} requirement(s) checked by the evaluator and not passed: "
                    + "; ".join(f"{r.id} {r.title}" for r in failed[:NAMED]) + more
                    + " (iaso show ID says what was missing)")
    for asked, lost, _ in jobs:
        said.append(f"the evaluator's run for {asked} was lost, no verdict: start it again" if lost
                    else f"the evaluator's run for {asked} is past its time: iaso evaluate fetch")
    if not said:
        return None
    held = {"gate.proof": "the loop is not done until they pass",
            "merge.proof": "a merge that changes them waits until they pass"}[check]
    text = f"iaso: {'; '.join(said)}; " + (
        held if level == levels.BLOCK else "only a hint, nothing is stopped")
    return Line(text, subject="evaluator", state=state, must=True)
