"""SR-589: the stage of an intent loop (clarify, plan, build, proven), one file per work copy in
that checkout's own git folder: a loop's lock never reaches main or another copy. Only the gates
move it forward, one step at a time (``advance``); the landing of the branch closes it
(``close``). The edit hook reads it and decides by stage and path alone (``frozen``), never by a
judge's reading."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import subprocess
from collections.abc import Iterable
from pathlib import Path

from iaso import access

STAGES = ("clarify", "plan", "build", "proven")


def _file(root: Path | str, intent: str = "") -> Path:
    """The checkout's own stage file (``.git`` of main, ``.git/worktrees/<name>`` of a work
    copy): one loop per checkout, whatever ``intent`` names."""
    git = Path(root) / ".git"
    try:
        if git.is_file():
            git = Path(root) / git.read_text(encoding="utf-8").split(":", 1)[1].strip()
    except (OSError, IndexError):
        pass
    if not git.is_dir():
        raise RuntimeError("no git checkout: no stage")
    return git / "iaso-stage.json"


def current(root: Path | str, intent: str) -> str | None:
    """The stage of ``intent``'s loop in this checkout; a loop opened before its intent was
    named (``intent`` empty in the file) is the loop of any intent."""
    state = _state(root, intent)
    return state.get("stage") if state.get("intent") in (None, "", intent) else None


def _write(root: Path | str, intent: str, stage: str) -> None:
    path = _file(root, intent)
    held = _state(root, intent)
    _chmod(root, held.get("fingerprint") or {}, True)   # SR-591: unfreeze, then
    fingerprint = _frozen_files(root, stage)            # freeze this stage's
    if not (free := relaxed(root, stage)):
        _chmod(root, fingerprint, False)
    tmp = path.with_suffix(".tmp")
    # a loop (re)starting at clarify is named by its caller, "" until its intent is known: a
    # second loop in this work copy never inherits the first one's name (SR-589)
    name = intent if stage == "clarify" else intent or held.get("intent") or ""
    tmp.write_text(json.dumps({"intent": name, "stage": stage,
                               "root": str(Path(root).resolve()), "fingerprint": fingerprint,
                               **({"relaxed": True} if free else {})}),
                   encoding="utf-8")
    tmp.replace(path)


def is_work_copy(root: Path | str) -> bool:
    """A linked work copy (its ``.git`` is a file), not main's checkout."""
    return (Path(root) / ".git").is_file()


def close(root: Path | str) -> None:
    """SR-589 EX-5: the branch landed: the loop closes and every lock in its copy lifts."""
    try:
        path = _file(root)
    except RuntimeError:
        return
    _chmod(root, _state(root, "").get("fingerprint") or {}, True)
    path.unlink(missing_ok=True)


def own_write(root: Path | str, path: Path, data: bytes) -> None:
    """DEC-873: iaso's own write of a record (proof evidence, links, judge outcomes) at a stage
    that freezes it: the read-only bit is lifted around the write, then the fingerprint is
    refreshed, so the lock binds the agent's edits alone and the next gate sees no change."""
    path = Path(path)
    try:
        rel = path.resolve().relative_to(Path(root).resolve()).as_posix()
    except (OSError, ValueError):
        rel = ""
    state = _state(root, "") if rel else {}
    if not rel or not _kind(rel, state.get("stage", "")):
        path.write_bytes(data)
        return
    _chmod(root, [rel], True)
    try:
        path.write_bytes(data)
    finally:
        if not state.get("relaxed"):   # as the stage left its files, whoever writes this one
            _chmod(root, [rel], False)
    state.setdefault("fingerprint", {})[rel] = hashlib.sha1(data).hexdigest()
    stage_file = _file(root)
    tmp = stage_file.with_suffix(".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    tmp.replace(stage_file)


def set_stage(root: Path | str, intent: str, stage: str) -> None:
    """Put the loop at ``stage``: where it begins, or the step the gates would take; never a
    skip ahead (a loop that has a stage moves forward by ``advance`` only)."""
    if stage not in STAGES:
        raise ValueError(f"unknown stage {stage!r}")
    now = current(root, intent)
    if now is not None and STAGES.index(stage) > STAGES.index(now) + 1:
        raise ValueError(f"{intent} is at {now}: a gate moves it to the next stage, not {stage}")
    _write(root, intent, stage)


def advance(root: Path | str, intent: str) -> str:
    """The gate passed: the next stage."""
    now = current(root, intent)
    if now is None or now == "proven":
        raise ValueError(f"{intent} has no stage after {now}")
    changed = check_fingerprint(root, intent)
    # changes made while the trial let them through never hold the gate, even after its end date
    held = _state(root, intent)
    if changed and not (relaxed(root, now) or held.get("relaxed") or held.get("warned")):
        if now == "clarify":
            # nothing is earlier to reopen to: the changes (a merge of main, a lock file a
            # tool rewrote, a new file) are reported once and the fingerprint is taken again,
            # so the next gate is not held by them for good (SR-592)
            _write(root, intent, now)
        raise FrozenChanged(f"iaso: frozen files changed by other means at {now}: "
                            + ", ".join(changed[:8]) + (
                                "; reported once: the gate passes when run again"
                                if now == "clarify" else
                                f"; undo them, or go back with iaso intent reopen --intent "
                                f"{intent} --to {STAGES[STAGES.index(now) - 1]} --reason <why>"))
    nxt = STAGES[STAGES.index(now) + 1]
    _write(root, intent, nxt)
    return nxt


@dataclasses.dataclass
class Reopened:
    intent: str
    to: str
    reason: str
    questions: list[str]
    changed: list[str] = dataclasses.field(default_factory=list)


def reopen(root: Path | str, intent: str, to: str, reason: str,
           session: str | None = None) -> Reopened:
    """SR-590: the one way back. Reports the frozen files changed by other means (never
    refuses: the way back does not stall), moves the stage back through ``_write`` (unfreezing
    the old stage's files, fingerprinting the new), records the reason, undoes nothing built,
    and raises the one owner question in the question store."""
    now = current(root, intent)
    if to not in STAGES or now is None or STAGES.index(to) >= STAGES.index(now):
        raise ValueError(f"{intent} is at {now}: a reopen goes back to an earlier stage, not {to}")
    if not reason.strip():
        raise ValueError("a reopen needs a reason: --reason <why>")
    changed = check_fingerprint(root, intent)
    _write(root, intent, to)
    path = _file(root, intent)
    state = _state(root, intent)
    state["reopened"] = {"from": now, "reason": reason}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    tmp.replace(path)
    ask = (f"{intent} went back from {now} to {to} because: {reason}. Built work is kept. "
           f"Is that the change you want?")
    file_question(root, session, ask, intent, "Reopen", [
        ("Yes, go back", f"{intent} works at {to} again; what was built stays."),
        ("No, that is not what I want", "Say what you want instead; the loop stays where the "
                                        "reopen put it until you do.")])
    return Reopened(intent, to, reason, [ask], changed)


def file_question(root: Path | str, session: str | None, text: str, record: str, header: str,
                  options: list[tuple[str, str]]) -> None:
    """A loop's own owner question (a reopen, a model disagreement), filed as the judge's are
    (``judge.add_question``): the session points to it, so it is asked (``to_ask``) and the
    question-answer hook closes it; never a store entry no session asks (SR-609)."""
    from datetime import UTC, datetime

    from iaso import questions
    from iaso.api import open_core
    from iaso.understand import files, judge

    core = open_core(Path(root))
    found = core.index().get(record)
    job = f"loop:{record}:{header}:{text}"
    # filed again while unanswered (another session, a takeover): the one question it is; once
    # answered, the same words are a new question with a key of its own, never hidden by the
    # answer to the first
    answered = judge._closures(core)[0]
    key = next((str(q["key"]) for q in questions.open_(root)
                if q.get("job") == job and q.get("key") not in answered), None) \
        or f"{judge.question_key(text)}#{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%f')}"
    judge.add_question(core, session or files.CLI_SESSION, {
        "key": key, "job": job,
        "records": [{"id": found.id, "hash": found.hash} if found is not None else {"id": record}],
        "principle": "", "blocking": True, "diagram": False, "reword": False,
        "question": text, "header": header,
        "options": [{"label": f"{label} (Recommended)" if n == 0 else label,
                     "description": f"{what} Recommended: it is what the loop asked for."
                     if n == 0 else what} for n, (label, what) in enumerate(options)]})


def active(root: Path | str) -> tuple[str, str] | None:
    """(intent, stage) of this checkout's loop ("" while no intent is named yet), or None."""
    state = _state(root, "")
    return (state.get("intent") or "", state["stage"]) if state.get("stage") else None


def _kind(rel: str, stage: str) -> str:
    """What ``stage`` freezes of ``rel`` ("code", "records" or ""), read from the one access
    table (SR-593): a row is frozen at the stages it does not allow. Rows the agent never
    writes but that are not the intent's (log, owner's store) and paths no row names are not
    frozen, as access.decide allows them."""
    row = access.row_for(rel)
    if stage not in STAGES or row is None or row.owner in ("loop", "iaso", "owner"):
        return ""   # the loop's own working files never freeze (SR-592); iaso's log is its own
    if row.owner == "capture":   # record files: written by capture, frozen like the records
        row = next(r for r in access.ROWS if r.name == "records")
    if stage in row.stages:
        return ""
    return "records" if row.owner in ("intent", "capture") else "code"


class FrozenChanged(RuntimeError):
    """A frozen file differs from its fingerprint: it changed by some other means."""


def _frozen_files(root: Path | str, stage: str) -> dict[str, str]:
    """{path: sha1} of the tracked and untracked (not ignored) files ``stage`` freezes."""
    out = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--cached", "--others",
                          "--exclude-standard"], capture_output=True,
                         check=True).stdout.decode("utf-8", "replace")
    found: dict[str, str] = {}
    for rel in filter(None, out.split("\0")):
        if _kind(rel, stage):
            try:
                found[rel] = hashlib.sha1((Path(root) / rel).read_bytes()).hexdigest()
            except OSError:
                pass   # a tracked file deleted in the work tree: the fingerprint names it later
    return found


def _state(root: Path | str, intent: str) -> dict:
    try:
        return json.loads(_file(root, intent).read_text(encoding="utf-8"))
    except (OSError, ValueError, RuntimeError):
        return {}


def check_fingerprint(root: Path | str, intent: str) -> list[str]:
    """SR-591: the frozen files that differ from the fingerprint taken at the last stage change."""
    want = _state(root, intent).get("fingerprint") or {}
    have = _frozen_files(root, _state(root, intent).get("stage", "")) if want else {}
    return sorted(p for p in want.keys() | have.keys() if want.get(p) != have.get(p))


def _chmod(root: Path | str, rels: Iterable[str], writable: bool) -> None:
    for rel in rels:
        path = Path(root) / rel
        try:
            mode = path.stat().st_mode
            path.chmod(mode | 0o200 if writable else mode & ~0o222)
        except OSError:
            pass


def _on_opus(root: Path | str, session: str, agent: str) -> bool:
    """The model at work is an Opus, by the last reply in Claude Code's own transcript of the
    session (default: the present one) or of its sub-agent ``agent``. Not known is no."""
    from iaso.stale import current_session
    from iaso.understand.recover import transcripts_root

    name = f"{session or current_session(root)}{f'/**/agent-{agent}' if agent else ''}.jsonl"
    path = max(transcripts_root().glob(f"*/{name}"), key=lambda p: p.stat().st_mtime,
               default=None)
    if path is None:
        return False
    with path.open("rb") as file:
        size, span = file.seek(0, 2), 1 << 18
        while True:   # from the end: a long session's transcript is hundreds of megabytes
            file.seek(max(0, size - span))
            for line in reversed(file.read().splitlines()):
                try:
                    entry = json.loads(line) if b'"assistant"' in line else {}
                except ValueError:
                    continue   # cut by the window
                model = (entry.get("message") or {}).get("model") \
                    if entry.get("type") == "assistant" else None
                if model and model != "<synthetic>" and (agent or not entry.get("isSidechain")):
                    return "opus" in model.lower()
            if span >= size:
                return False
            span *= 4


def relaxed(root: Path | str, stage: str = "", who: tuple[str, str] = ("", "")) -> bool:
    """SR-703: the trial runs here and an Opus is at work (EX-18), so the lock of ``stage``
    (default: the present one) warns instead of refusing. Never at clarify: nothing is built
    while questions are open (EX-17). ``who``: the session and its sub-agent, as a hook gets them.
    shortcut: a command knows its session only, so a sub-agent's gate or capture counts as the
    session's model; pass the agent when the host tells commands which one runs them."""
    from iaso import trial
    from iaso.config import load_config

    try:
        return ((stage or _state(root, "").get("stage")) != "clarify"
                and trial.on(load_config(Path(root)), "stages") and _on_opus(root, *who))
    except Exception:  # noqa: BLE001 - unreadable settings keep the lock
        return False


def warns(root: Path | str, who: tuple[str, str] = ("", "")) -> bool | None:
    """SR-703: whether a change this stage locks is its first, the one to warn about (kept in
    the stage file); None while locks refuse."""
    if not relaxed(root, who=who):
        return None
    state = _state(root, "")
    if not state.get("stage") or state.get("warned"):
        return False
    path = _file(root)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({**state, "warned": True}), encoding="utf-8")
    tmp.replace(path)
    return True


def let_through(root: Path | str, rel: str, who: tuple[str, str] = ("", "")) -> bool:
    """SR-703: whether the trial lets a write of the locked ``rel`` go on. A file made read-only
    before the trial becomes writable again."""
    if not relaxed(root, who=who):
        return False
    _chmod(root, [rel], True)
    return True


def frozen(root: Path | str, rel: str) -> str:
    """The refusal text for a write of ``rel`` (a path in the checkout) at the active stage,
    or "". Depends on the stage and the path only."""
    got = active(root)
    if not got or got[1] not in STAGES:
        return ""
    intent, stage = got
    if not rel:
        return ""   # outside this checkout
    rel = re.sub(r"^\.iaso/wt/[^/]+/", "", rel.replace("\\", "/").lstrip("/"))
    kind = _kind(rel, stage)
    if not kind:
        return ""
    what = "code and tests" if kind == "code" else "intent records"
    head = (f"iaso: {rel} is frozen: {intent or 'the loop'} is at {stage}, which freezes the "
            f"{what}. ")
    if stage == "clarify":   # SR-592: nothing is earlier, so the gate is the one step on
        return head + "Pass the gate (iaso intent gate clarify) to move on to the stage that " \
                      "allows it."
    back = {"plan": "clarify", "build": "plan", "proven": "build"}[stage]
    reopen = (f"iaso intent reopen --intent {intent or '<INT>'} --to {back} --reason <why>")
    if stage == "proven":   # no gate follows proven: the landing closes the loop
        return head + f"Run {reopen} to change it."
    return head + f"Pass the gate (iaso intent gate {stage}) to move on, or run {reopen} to " \
                  "change it."


# what each stage lets the agent write, and the one step on (SR-592: said before a refusal)
_DOES = {"clarify": ("code and tests", "records (through iaso capture) and the loop's plan "
                     "and brief files", "iaso intent gate clarify"),
         "plan": ("code and tests", "records (through iaso capture), the plan, brief and "
                  "findings; name each acceptance test in the plan, write it at build",
                  "iaso intent gate plan"),
         "build": ("the intent's records", "code and tests (acceptance tests first); iaso's "
                   "own writes (proof, link, repin) pass", "iaso intent done"),
         "proven": ("code, tests, docs and records", "nothing of the work: the landing "
                    "closes the loop", "land the branch")}


def describe(root: Path | str) -> str:
    """One line naming this checkout's stage, what it freezes, what may change and the next
    step, or "" with no stage."""
    got = active(root)
    if not got or got[1] not in _DOES:
        return ""
    intent, stage = got
    frozen_, open_, nxt = _DOES[stage]
    back = "" if stage == "clarify" else (
        f"; to go back: iaso intent reopen --intent {intent or '<INT>'} --to "
        f"{STAGES[STAGES.index(stage) - 1]} --reason <why>")
    return (f"iaso: {intent or 'the loop'} is at {stage}: frozen: {frozen_}; may change: "
            f"{open_}; next: {nxt}{back}")
