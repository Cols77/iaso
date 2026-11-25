"""Ask about a claimed record before a host edit tool rewrites it."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from iaso.understand import files

PENDING = "early-edit-questions.json"


def _pending(root: Path, session: str) -> dict[str, Any]:
    saved = files.read_json(files.session_dir(root, session) / PENDING)
    return saved if isinstance(saved, dict) else {}


def _save(root: Path, session: str, pending: dict[str, Any]) -> None:
    files.write_json_atomic(files.session_dir(root, session) / PENDING, pending)


def _proposed(tool: str, data: Mapping[str, Any], original: str) -> str:
    if tool == "Write":
        return str(data.get("content", original))
    edits = data.get("edits") if tool == "MultiEdit" else [data]
    for edit in edits or ():
        if not isinstance(edit, Mapping):
            continue
        before, after = edit.get("old_string"), edit.get("new_string")
        if isinstance(before, str) and before and isinstance(after, str):
            original = original.replace(before, after, -1 if edit.get("replace_all") else 1)
    return original


def refusal(root: Path, session: str, tool: str, data: Mapping[str, Any]) -> str:
    """Queue the exact proposed and claimed versions. Wait for the owner's pick."""
    from iaso.api import open_core
    from iaso.awareness import early, gitfiles
    from iaso.model import RecordError, parse_record
    from iaso.paths import state_dir

    name = data.get("file_path")
    if not isinstance(name, str) or not name.endswith(".md"):
        return ""
    path = (root / name).resolve()
    records = state_dir(root).resolve()
    if path.parent.parent != records or path.parent.name not in ("intents", "requirements"):
        return ""
    try:
        original = path.read_text(encoding="utf-8")
        current = parse_record(original, path.relative_to(root).as_posix())
        proposed = parse_record(_proposed(tool, data, original), current.path)
    except (OSError, ValueError, RecordError):
        return ""
    if proposed.id != current.id or proposed.hash == current.hash:
        return ""
    core = open_core(root)
    conflicts = early.check_records(core, [proposed], include_known=True).conflicts
    if not conflicts:
        return ""
    checkout = gitfiles.current(root)
    if checkout is None or not checkout.branch:
        return ""

    pending = _pending(root, session)
    previous = pending.get(current.id) or {}
    group = previous.get("questions") or []
    sides = sorted([item.branch, item.theirs_hash] for item in conflicts)
    same_conflict = previous.get("base") == current.hash and previous.get("sides") == sides
    if same_conflict and previous.get("hash") != proposed.hash and group and all(
            _recorded_pick(core, session, row) == row["options"][2]["label"] for row in group):
        return ""  # the owner asked for a revision that combines these same versions
    if (previous.get("hash") != proposed.hash or previous.get("base") != current.hash
            or previous.get("sides") != sides):
        group = [_question(item, checkout.branch) for item in conflicts]
        pending[current.id] = {"hash": proposed.hash, "base": current.hash,
                               "sides": sides, "questions": group}
        _save(root, session, pending)
    picks = [_recorded_pick(core, session, row) for row in group]
    if not all(picks):
        return ("iaso: this record has a different version on another branch. Run "
                "iaso clarify --wait --json and put the versions to the owner before editing.")
    if any(pick != row["options"][0]["label"] for row, pick in zip(group, picks, strict=False)):
        return "iaso: the owner did not choose this edit. Follow the recorded choice."
    return ""



def _recorded_pick(core: Any, session: str, row: dict[str, Any]) -> str:
    from iaso.log import last_of

    chosen = row.get("answer")
    if not chosen:
        return ""
    match = last_of(core.paths, "events", ("question-answer",), lambda entry: (
        entry.payload.get("via") == "question-tool"
        and entry.payload.get("session") == session
        and entry.payload.get("question") == row["question"]
        and entry.payload.get("answer") == chosen
        and entry.payload.get("options") == row["options"]))
    return str(chosen) if match is not None else ""


def _question(conflict: Any, branch: str) -> dict[str, Any]:
    from iaso.awareness.answer import option
    from iaso.understand.judge import question_key

    question = (f'Which version of "{conflict.title}" should we keep? '
                f'{branch} proposes "{conflict.ours}". '
                f'{conflict.branch} proposes "{conflict.theirs}".')
    return {
        "key": question_key(question), "header": "Conflict", "question": question,
        "options": [
            {"label": option(branch), "description": f"Use the edit proposed on {branch}."},
            {"label": option(conflict.branch),
             "description": (f"Keep the version on {conflict.branch} "
                             "and leave this edit unwritten.")},
            {"label": option("both"),
             "description": ("Prepare wording that combines both versions "
                             "before retrying the edit.")},
        ],
        "other": conflict.branch, "here": branch,
        "texts": {branch: conflict.ours, conflict.branch: conflict.theirs},
    }


def questions(root: Path, session: str) -> list[dict[str, Any]]:
    return [row for edit in _pending(root, session).values()
            for row in edit.get("questions", ()) if not row.get("answer")]


def apply_answers(core: Any, session: str, entries: list[dict[str, Any]]) -> None:
    """Record only the option actually selected in the host's question-tool answer."""
    from iaso.awareness import inflight
    from iaso.capture.records import decide

    root = Path(core.root)
    pending = _pending(root, session)
    changed = False
    for record, edit in pending.items():
        for row in edit.get("questions", ()):
            if row.get("answer"):
                continue
            labels = [option["label"] for option in row["options"]]
            pick = next((entry for entry in entries
                         if entry.get("question") == row["question"]
                         and entry.get("answer") in labels
                         and [o.get("label") for o in entry.get("options", ())] == labels), None)
            if pick is None:
                continue
            chosen = pick["answer"]
            current = core.index().get(record)
            if current is None or current.hash != edit["base"]:
                continue
            hashes = dict(edit["sides"])
            hashes[row["here"]] = edit["hash"]
            decision = decide(core, row["question"], chosen,
                              [label for label in labels if label != chosen],
                              matters=True, decides=[record],
                              extra={"quote": chosen, "early": {
                                  "record": record, "raised_on": row["here"],
                                  "other": row["other"], "hashes": hashes,
                                  "texts": row["texts"]}})
            row["answer"] = chosen
            changed = True
            try:
                inflight.record_claim(core, records={}, summary=current.title, intent=None,
                                      conflicts=[{"record": record, "branch": row["other"],
                                                  "dec": decision.id, "question": row["question"],
                                                  "state": "proposed", "chosen": ""}])
            except (inflight.InflightBusy, OSError):
                pass  # the recorded answer still governs this edit
    if changed:
        _save(root, session, pending)
