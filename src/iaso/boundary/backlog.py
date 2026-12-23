"""The proofs, sets and questions the owner let through the push check, as one fixed list.

The owner takes the list in their own terminal (``iaso merge-check --take-backlog COMMIT``):
their ``config`` event names the commit and the items, and counts only while the owner store
holds it (SR-537), so nothing an agent writes lets anything through. An item holds no push
while every record it is about reads as it did at that commit; once one is changed it holds
again, a set on its changed or added records only (SR-516). The list never grows by itself.
Only the pre-push hook reads it: a landing is held by its own merge check as before.
"""

from __future__ import annotations

import hashlib
import subprocess
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

KEY = "push_backlog"
KINDS = ("proofs", "sets", "questions")
COMMAND = "merge-check --take-backlog"


def question_id(key: str) -> str:
    """A question is listed by digest: its text can hold the owner's words (DEC-116)."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _git(root: Path, *args: str) -> str | None:
    out = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                         encoding="utf-8", errors="replace")
    return out.stdout if out.returncode == 0 else None


def taken(core: Any) -> Mapping[str, Any] | None:
    """The owner's latest list ``{at, proofs, sets, questions}``, or None. Asked by digest
    alone: an entry only committed on the default branch is not enough here, since iaso
    commits every entry there itself."""
    from iaso import ownerstore

    found = None
    for entry in core.events():
        payload = entry.payload
        if entry.kind == "config" and isinstance(payload.get(KEY), Mapping) \
                and payload.get("by") == "owner" and entry.marker == "none" \
                and ownerstore.holds(core.root, {"digest": entry.digest}):
            found = payload[KEY]
    return found


def _stands(core: Any, at: str) -> Callable[[Sequence[str]], bool] | None:
    """Whether records all read as they did at ``at`` (links and pins aside); None when ``at``
    is not a commit HEAD contains."""
    from iaso.ids.collision import same_record

    root = Path(core.root)
    if not at or _git(root, "merge-base", "--is-ancestor", at, "HEAD") is None:
        return None
    moved = _git(root, "diff", "--name-only", "-z", at, "--", ".iaso")
    new = _git(root, "ls-files", "--others", "--exclude-standard", "-z", "--", ".iaso")
    if moved is None or new is None:
        return None
    paths = {*moved.split("\0"), *new.split("\0")}
    index = core.index()

    def one(record_id: str) -> bool:
        if record_id not in index:
            return False
        path = Path(index[record_id].path).as_posix()
        return path not in paths or same_record(
            _git(root, "show", f"{at}:{path}"),
            (root / path).read_text(encoding="utf-8", errors="replace"))

    return lambda ids: all(one(i) for i in ids)


def _set_records(core: Any) -> dict[str, list[str]]:
    from iaso.capture.spec import escalated_sets

    return {anchor: [anchor, *members] for anchor, members in escalated_sets(core)[0].items()}


def split(core: Any, proofs: Sequence[Mapping[str, Any]], sets: Sequence[Mapping[str, Any]],
          questions: Sequence[Mapping[str, Any]]) -> tuple[dict[str, list], dict[str, Any]]:
    """``(held, let_through)``: what still holds the push, and every listed item still open
    that does not, as ``{at, proofs, sets, questions}`` of ids."""
    from iaso.boundary.premerge import open_questions_on
    from iaso.boundary.report import _set_confirmed
    from iaso.capture.proof import unconfirmed_proofs

    held = {"proofs": list(proofs), "sets": list(sets), "questions": list(questions)}
    listed = taken(core)
    stands = _stands(core, str(listed.get("at"))) if listed else None
    if listed is None or stands is None:
        return held, {}
    records = _set_records(core)
    asked = {k: set(listed.get(k) or ()) for k in KINDS}
    let = {
        "proofs": [r["id"] for r in unconfirmed_proofs(core, sorted(asked["proofs"]))
                   if stands([r["id"]])],
        "sets": [],
        "questions": [question_id(q["key"]) for q in open_questions_on(core, list(core.index()))
                      if question_id(q["key"]) in asked["questions"] and stands(q["records"])]}
    sets = [{**r, "waiting": [m for m in r["waiting"] if not stands([m])]}
            if r["set"] in asked["sets"] else r for r in held["sets"]]
    sets = [r for r in sets if r["waiting"]]
    let["sets"] = [i for i in sorted(asked["sets"] & set(records) - {r["set"] for r in sets})
                   if not all(_set_confirmed(core, [m]) for m in records[i])]
    return {"proofs": [r for r in held["proofs"] if r["id"] not in let["proofs"]],
            "sets": sets,
            "questions": [q for q in held["questions"]
                          if question_id(q["key"]) not in let["questions"]],
            }, {"at": listed["at"], **let}


def lines(core: Any, let: Mapping[str, Any], questions: Sequence[str] = ()) -> list[str]:
    """What was let through, by title, so the owner sees it at every push; the ``questions``'
    own words only where the owner is asked (``take``)."""
    if not let or not any(let[k] for k in KINDS):
        return []
    index = core.index()
    out = [f"iaso pre-push: the backlog you let through, taken at {let['at'][:9]}; it does not "
           "hold this push, and an item holds again once its records change:"]
    out += [f"  proof to show: \"{index[i].title}\"" for i in let["proofs"]]
    out += [f"  set the judge has not approved whole: \"{index[i].title}\"" for i in let["sets"]]
    if questions:
        out += [f"  question waiting for you: \"{' '.join(q.split())}\"" for q in questions]
    elif let["questions"]:
        out.append(f"  {len(let['questions'])} question(s) waiting for you")
    return out


def _asked_by(core: Any, question: Mapping[str, Any], commit: str) -> bool:
    """Whether the question was filed no later than ``commit``; one with no readable filing
    time was not: later work can raise a question on a record that stands."""
    made = _git(Path(core.root), "show", "-s", "--format=%ct", commit)
    try:
        asked = datetime.fromisoformat(str(question.get("at")))
        return asked.tzinfo is not None and asked.timestamp() <= int(made or "")
    except ValueError:
        return False


def take(core: Any, commit: str, base: str) -> Any:
    """The owner's act: what ``base``..HEAD would hold a push on, of the records that read as
    they did at ``commit``, shown and then logged as the owner's (``require_owner``). Returns
    the log entry, or None when nothing qualifies."""
    from iaso import ownerstore
    from iaso.approvals import refuse_under_marker, require_owner
    from iaso.boundary.report import merge_report

    refuse_under_marker(COMMAND)   # before the slow report
    found = _git(Path(core.root), "rev-parse", "--verify", "-q", f"{commit}^{{commit}}")
    at = (found or "").strip()
    stands = _stands(core, at)
    if stands is None:
        raise ValueError(f"{commit} is not a commit of this branch")
    if taken(core) is not None:   # it never grows: what came later holds until it is settled
        raise ValueError("the backlog was already taken; it is taken once")
    report = merge_report(core, base, run_full=False, hook=True)
    if report.error:
        raise ValueError(report.error)
    if not report.into_default:
        raise ValueError("run it in the checkout of the default branch")
    questions = [q for q in report.questions if stands(q["records"]) and _asked_by(core, q, at)]
    listed = {"at": at,
              "proofs": [r["id"] for r in report.proofs if stands([r["id"]])],
              "sets": [r["set"] for r in report.unapproved_sets
                       if any(stands([m]) for m in r["waiting"])],
              "questions": [question_id(q["key"]) for q in questions]}
    if not any(listed[k] for k in KINDS):
        return None
    for line in lines(core, listed, [str(q["question"] or q["key"]) for q in questions]):
        print(line)
    require_owner(COMMAND, "let exactly these through the push check, as yourself (by: owner)?")
    entry = core.log_append("events", "config", {KEY: listed, "by": "owner"})
    ownerstore.record(core.root, entry)
    return entry
