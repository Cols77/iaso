"""Ask the owner about a record another branch holds at another version before it is written."""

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
    from iaso.model import RecordError, parse_record

    current = _record_at(root, data.get("file_path"))
    if current is None:
        return ""
    try:
        original = (root / current.path).read_text(encoding="utf-8")
        proposed = parse_record(_proposed(tool, data, original), current.path)
    except (OSError, ValueError, RecordError):
        return ""
    return hold(root, session, current, proposed)


def _record_at(root: Path, name: Any) -> Any:
    """The intent or requirement record file ``name`` names, parsed, else None."""
    from iaso.model import RecordError, parse_record
    from iaso.paths import state_dir

    if not isinstance(name, str) or not name.endswith(".md"):
        return None
    path = (root / name).resolve()
    records = state_dir(root).resolve()
    if path.parent.parent != records or path.parent.name not in ("intents", "requirements"):
        return None
    try:
        return parse_record(path.read_text(encoding="utf-8"),
                            path.relative_to(root.resolve()).as_posix())
    except (OSError, ValueError, RecordError):
        return None


def bash_refusal(root: Path, command: str, cwd: Path) -> str:
    """A shell write (redirect, sed -i, tee, cp, mv...) to a record another branch holds at
    another version is refused: only the edit tools show the owner both exact versions."""
    from iaso.api import open_core
    from iaso.awareness import early
    from iaso.guard import commands
    from iaso.main_guard import written_paths

    for words in commands(command):
        for target in written_paths(words):
            current = _record_at(root, str(cwd / target))
            if current is None:
                continue
            core = open_core(root)
            others = (early.check_records(core, [current], include_known=True).conflicts
                      or _unclaimed(core, current, current))
            if others:
                return BASH.format(id=current.id, branch=others[0].branch)
    return ""


BASH = ("iaso: {id} has a different version on branch {branch}; do not write it from the shell. "
        "Change it with the Edit tool, which puts both versions to the owner first.")


def capture_hold(core: Any, updates: Any) -> str:
    """SR-259 EX-1: ``iaso capture``'s updates wait like a direct edit, before any record is
    written; the first refusal, else ""."""
    from iaso.capture.records import record_fields
    from iaso.model import parse_record
    from iaso.stale import current_session
    from iaso.store import dump_frontmatter, ordered_frontmatter

    root = Path(core.root).resolve()
    index = core.index()
    for record_id, changes in updates:
        current = index.get(record_id)
        if current is None or current.kind not in ("intent", "requirement"):
            continue
        fields = ordered_frontmatter(current.kind, current.id,
                                     {**record_fields(current), **changes})
        proposed = parse_record("---\n" + dump_frontmatter(fields) + "---\n" + current.body,
                                current.path)
        reason = hold(root, current_session(root), current, proposed)
        if reason:
            return reason
    return ""


def hold(root: Path, session: str, current: Any, proposed: Any) -> str:
    """SR-259 EX-1: the refusal for writing ``proposed`` over ``current`` while another branch
    holds a different version of it (its claim, or its worktree or branch, as the awareness
    line names it), until the owner picks in the question tool; "" lets the write go ahead."""
    from iaso.api import open_core
    from iaso.awareness import early, gitfiles

    if proposed.id != current.id or proposed.hash == current.hash:
        return ""
    core = open_core(root)
    conflicts = (early.check_records(core, [proposed], include_known=True).conflicts
                 or _unclaimed(core, current, proposed))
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
    waiting = [row for row, pick in zip(group, picks, strict=False) if not pick]
    if waiting:
        return ASK.format(id=current.id, questions="\n".join(_ask(row) for row in waiting))
    if any(pick != row["options"][0]["label"] for row, pick in zip(group, picks, strict=False)):
        return "iaso: the owner did not choose this edit. Follow the recorded choice."
    return ""


ASK = ("iaso: {id} has a different version on another branch, so it is not written yet. "
       "Ask the owner now with the question tool (AskUserQuestion), never in prose, with "
       "this question and these options word for word; it shows both versions by branch. "
       "Then retry the write: it goes ahead once the owner picks this branch's version, or "
       "with combined wording once they pick both.\n{questions}")


def _ask(row: Mapping[str, Any]) -> str:
    options = "; ".join(f'"{o["label"]}" ({o["description"]})' for o in row["options"])
    return f'question: "{row["question"]}" options: {options}'


def _unclaimed(core: Any, current: Any, proposed: Any) -> list[Any]:
    """The versions other worktrees and branches hold of ``current`` that no claim names
    (the awareness line's "also being changed on branch X"): each differing from both this
    record's version and the proposed one is a conflict, never only a warning."""
    from iaso.awareness import early, inflight
    from iaso.awareness.scan import overlaps
    from iaso.model import RecordError, parse_record

    found = []
    for item in overlaps(core, [current.id]):
        if item.how != "edited":
            continue
        try:
            text = (Path(item.worktree, current.path).read_text(encoding="utf-8")
                    if item.worktree else _show(core.root, item.branch, current.path))
            theirs = parse_record(text, current.path)
        except (OSError, ValueError, RecordError):
            continue
        entry = inflight.record_entry(theirs)
        if any(early._same_version(entry, mine, planned=False) for mine in (current, proposed)):
            continue   # not changed there, or the same version on both branches: no clash
        found.append(early.EarlyConflict(
            record=current.id, title=current.title, branch=item.branch, claim="",
            theirs=entry["text"], ours=inflight.record_entry(proposed)["text"],
            theirs_hash=theirs.hash))
    return found


def _show(root: Path, branch: str, path: str) -> str:
    import subprocess

    try:
        out = subprocess.run(["git", "-C", str(root), "show", f"{branch}:{path}"],
                             capture_output=True, text=True, timeout=5, check=True)
    except subprocess.SubprocessError as exc:
        raise OSError(str(exc)) from exc
    return out.stdout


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
