"""The end-of-turn work of the understanding layer (JUDGE, SR-105): what the owner's words
confirmed, the turn's upkeep (``_upkeep``) and the jobs it queues, left to the background worker
after the stop (``queue_after_stop``). No card is drawn at a turn's end (SR-373, DEC-384); what
the owner must settle reaches the agent as the stop hook's one next action. Nothing here
confirms anything."""

from __future__ import annotations

import json
import os
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from iaso.paths import state_dir
from iaso.present import owner_text
from iaso.understand import files

UNDER_BUDGET_S = 0.35        # the upkeep (the log's cards, the offers) needs this much left
CALIBRATE_S = 0.9            # rerunning the calibration needs this much left


# --------------------------------------------------------------------------- debug cases


def write_cases(core: Any, sha: str, cases: Sequence[Mapping[str, Any]]) -> None:
    """Write a landing's debug cases to ``.iaso/cache/debug/<sha>.json`` (SR-300): a list of
    ``{id, kind, target, detail, state}``, state ``open`` or ``resolved``. No cases, no file."""
    keys = ("id", "kind", "target", "detail", "state")
    rows = [{k: str(c.get(k) or ("open" if k == "state" else "")) for k in keys} for c in cases]
    if rows:
        files.write_json_atomic(state_dir(Path(core.root)) / "cache" / "debug" / f"{sha}.json",
                                rows)


TOLD_CASES = 20             # a prompt names this many cases; `debug list` prints the rest


def cases_text(cases: Sequence[Mapping[str, Any]], resolved: int = 0,
               workflow: str = "", models: Mapping[str, str] | None = None) -> str:
    """The text block that tells the agent its open cases (SR-300 EX-1); with ``workflow`` it
    names iaso's shipped workflow to run them with (SR-385). Past ``TOLD_CASES`` it names
    the first ones, counts the rest by kind and says how to list them: the whole list reached
    a Codex session as 230,000 tokens."""
    shown = list(cases[:TOLD_CASES])
    more = len(cases) - len(shown)
    lines = [f"- {c['id']} ({c['kind']}) {c['target']}: {c['detail']}" for c in shown]
    if more:
        kinds = Counter(str(c.get("kind")) for c in cases[TOLD_CASES:])
        lines.append(f"- and {more} more ({', '.join(f'{n} {k}' for k, n in kinds.most_common())}"
                     "): `iaso understand debug list` prints them all")
    run = (f"Run them with iaso's workflow {workflow} on Sonnet (a Workflow on Sonnet), "
           f"passing these case ids: {', '.join(str(c['id']) for c in shown)}"
           + (f" and models {json.dumps(dict(models))}" if models else "") + ": " if workflow
           else "Run them as a Workflow on Sonnet: ")
    return (f"iaso: {len(cases)} debug cases open, {resolved} resolved:\n" + "\n".join(lines)
            + "\n" + run + "repin after tests, relink, rerun; a changed "
            "meaning is one question to the owner through the question tool; "
            "`iaso understand debug done <case id>` marks one resolved.")


def open_cases(root: Path) -> tuple[list[dict[str, Any]], int]:
    """``(open cases, resolved count)`` of the debug files that still hold an open case, each
    case id once: every landing writes its own file and repeats the cases still open."""
    rows: dict[str, dict[str, Any]] = {}
    for path in sorted((state_dir(Path(root)) / "cache" / "debug").glob("*.json")):
        found = files.read_json(path)
        if isinstance(found, list) and any(r.get("state") == "open" for r in found):
            for r in found:
                if isinstance(r, dict):
                    key = str(r.get("id"))
                    if rows.get(key, {}).get("state") != "open":  # open in any file stays open
                        rows[key] = r
    return [r for r in rows.values() if r.get("state") == "open"], sum(
        1 for r in rows.values() if r.get("state") == "resolved")


def resolve_cases(root: Path, ids: Sequence[str]) -> int:
    """Mark the cases ``ids`` resolved in every debug file (SR-300 EX-2); how many changed."""
    changed = 0
    for path in (state_dir(Path(root)) / "cache" / "debug").glob("*.json"):
        rows = files.read_json(path)
        if not isinstance(rows, list):
            continue
        hit = [r for r in rows if isinstance(r, dict) and r.get("id") in ids
               and r.get("state") == "open"]
        for row in hit:
            row["state"] = "resolved"
        if hit:
            files.write_json_atomic(path, rows)
            changed += len(hit)
    return changed


def run_debug(argv: Sequence[str]) -> int:
    """``iaso understand debug list`` and ``iaso understand debug done <case id>...``."""
    import sys

    from iaso.cliutil import resolve_root

    if argv[:1] == ["list"]:
        rows, resolved = open_cases(resolve_root(None))
        for c in rows:
            print(f"- {c['id']} ({c['kind']}) {c['target']}: {c['detail']}")
        print(f"iaso: {len(rows)} open, {resolved} resolved")
        return 0
    if len(argv) < 2 or argv[0] != "done":
        print("usage: iaso understand debug list | done <case id>...", file=sys.stderr)
        return 2
    root = resolve_root(None)
    changed = resolve_cases(root, list(argv[1:]))
    left, resolved = open_cases(root)
    print(f"iaso: {changed} debug cases resolved; {len(left)} open, {resolved} resolved")
    return 0 if changed else 1


# --------------------------------------------------------------------------- what was told


class Told:
    """What the owner was already told in this session (``told.json``): the notices said once
    and the owner-words confirmations."""

    def __init__(self, root: Any, session: str, now: str) -> None:
        self.path = files.session_dir(root, session) / "told.json"
        raw = files.read_json(self.path)
        data = raw if isinstance(raw, Mapping) else {}
        self.since = str(data.get("since") or now)
        self.notices = set(str(d) for d in data.get("notices") or ())
        self.confirmed = set(str(d) for d in data.get("confirmed") or ())
        self.mark = str(data.get("mark") or "")   # SR-554: the newest owner label looked at
        self.dirty = not data

    def save(self) -> None:
        if self.dirty:
            files.write_json_atomic(self.path, {"since": self.since,
                                                "notices": sorted(self.notices),
                                                "confirmed": sorted(self.confirmed),
                                                "mark": self.mark})


def _iso(epoch: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


# --------------------------------------------------------------------------- the parts


# The kinds the turn's upkeep decides from: the worker lives long and the log grows, so it
# reads these and no other (report-30e224a3).
UPKEEP_KINDS = ("verdict", "calibration", "trial", "rejection", "approval", "revocation")


def _confirmations(core: Any, turn: Any, told: Told | None = None) -> tuple[str, ...]:
    """What the owner's words confirmed for this turn's message, then what they confirmed for
    an earlier message whose read finished after that turn ended (told once)."""
    try:
        from iaso.understand import read

        lines = [str(line) for line in read.confirmation_lines(core, turn)]  # READ's wording
    except (ImportError, AttributeError):
        return ()
    if told is None:
        return tuple(lines)
    digest = turn.get("prompt_digest") if isinstance(turn, Mapping) else turn
    index = core.index()
    judged: set[str] = set()
    from iaso import words

    said_by = words.held(core)
    for entry in words.events_of(core, ("approval",)):
        payload = entry.payload
        if (entry.kind != "approval" or payload.get("by") not in ("owner-words", "auto-model",
                                                                 "auto-judge")
                or entry.digest in told.confirmed):
            continue
        told.confirmed.add(entry.digest)
        told.dirty = True
        if payload["by"] != "owner-words":   # SR-251: judge approvals counted, once, no id
            if entry.at >= told.since:
                judged.update(str(r.get("id")) for r in payload.get("records") or ()
                              if isinstance(r, Mapping) and str(r.get("id")) in index)
            continue
        if payload.get("prompt_digest") == digest or entry.at < told.since:
            continue                      # this turn's own (above), or older than the session
        payload = words.joined(core, entry, said_by)   # DEC-116: the words are local
        said = owner_text.CONFIRM_YOU_SAID.format(evidence=payload.get("evidence", ""))
        for record in payload.get("records") or ():
            item = index.get(str(record.get("id")))
            lines.append(f"{item.title}: {said}" if item is not None else said)
    if judged:
        statuses = core.status(sorted(judged))
        n = sum(s.approved_by in ("auto-judge", "auto-model") for s in statuses.values())
        if n:
            lines.append(f"{n} {owner_text.JUDGE_APPROVED}")
    return tuple(lines)


def _labels_since_calibration(entries: Sequence[Any]) -> bool:
    """Whether an owner label (a trial answered, an owner-words confirmation, a rejection, an
    undo) came after the latest calibration from logged scores."""
    last = -1
    for position, entry in enumerate(entries):
        if entry.kind == "calibration" and entry.payload.get("source") == "logged":
            last = position
    return any(e.kind in ("trial", "rejection")
               or (e.kind == "approval" and e.payload.get("by") == "owner-words")
               or (e.kind == "revocation" and e.payload.get("by") == "undone")
               for e in entries[last + 1:])


def _upkeep(core: Any, session: str, recalibrate: bool) -> None:
    """The turn's upkeep, from the logs alone (no model): rerun the calibration from the logged
    scores after an owner label. No trial card is drawn (SR-252 EX-6)."""
    from iaso import words

    entries = words.events_of(core, UPKEEP_KINDS)   # never the whole log (report-30e224a3)
    if recalibrate and any(e.kind == "verdict" for e in entries) and _labels_since_calibration(
            entries):
        try:
            from iaso.capture import calibrate

            calibrate.calibrate(core)
        except Exception:  # noqa: BLE001 - upkeep never fails the turn
            pass


def _turn_upkeep(core: Any, session: str, turn: Mapping[str, Any], transcript: Any, *,
                 roomy: bool = True, calibrate: bool = True) -> tuple[str, ...]:
    """What the owner's words confirmed (told once), then the upkeep and the queued jobs."""
    started = float(turn.get("turn_start") or 0) or time.time()
    told = Told(core.root, session, _iso(started))
    label_mark = _newest(core.root, LABEL_KINDS)   # before the look: a label logged during it shows
    confirmations = _confirmations(core, turn, told)
    if label_mark != told.mark:
        told.mark, told.dirty = label_mark, True
    told.save()
    if roomy:
        try:
            _upkeep(core, session, calibrate)
        except Exception:  # noqa: BLE001 - the upkeep never costs the owner their summary
            pass
        try:
            from iaso import levels
            from iaso.understand import backlog, question, tidy

            backlog.resume(core, session)    # a pass a failure interrupted goes on (spec 8)
            # SR-162: the model reads the open questions after this turn; SR-554: none open
            # anywhere, nothing to read (and no record-wide status to build)
            # where the owner is asked nothing, no model sorts what waits for them; the first
            # turn end with the check at block again reads all of it
            asks = levels.level("ask.judge", core.root)
            if asks == levels.BLOCK and _questions_waiting(core.root):
                tidy.enqueue(core, session)
            if asks != levels.OFF:
                question.enqueue(core, session, transcript)   # SR-167: a question to raise
        except Exception:  # noqa: BLE001 - queueing never costs the owner their summary
            pass
    return confirmations


AFTER_STOP = "after_stop.json"   # the turn whose end left work for the worker (SR-375)


LABEL_KINDS = ("approval", "trial", "rejection", "revocation")


def _newest(root: Any, kinds: Sequence[str]) -> str:
    """The newest timestamp among the logged files of ``kinds`` (file names only)."""
    best = ""
    for kind in kinds:
        try:
            names = os.listdir(state_dir(Path(root)) / "log" / kind)
        except OSError:
            continue
        for name in names:
            if name.endswith(".json") and name[:1].isdigit():
                best = max(best, name.split("-")[0])
    return best


def _questions_waiting(root: Any) -> bool:
    """SR-554: whether any session's ``judge_questions.json`` holds a question (file reads
    only, no record status)."""
    for path in (state_dir(Path(root)) / "session").glob("*/judge_questions.json"):
        raw = files.read_json(path)
        if isinstance(raw, list) and raw:
            return True
    return False


def log_mark(root: Any) -> int:
    """SR-554: the newest change time of the log's folders and the records' files, from file
    stats alone; ``status.json`` records it as ``built_mark``. shortcut: a change to the code
    alone moves nothing here (the stop hook's own turn fields cover that), so the counts wait
    for the next log or record change."""
    base, newest = state_dir(Path(root)), 0
    records = [base / d for d in ("requirements", "decisions", "features", "intents", "ncs",
                                  "proofs", "evidence")]
    try:
        logs = [p for p in (base / "log").iterdir() if p.is_dir()]
    except OSError:
        logs = []
    for folder in (*records, *logs):
        try:
            newest = max(newest, folder.stat().st_mtime_ns)
            if folder in records:     # an edit in place moves the file, not its folder
                newest = max([newest, *(e.stat().st_mtime_ns for e in os.scandir(folder))])
        except OSError:
            continue
    return newest


def _last_reply(transcript: Any) -> bool:
    try:
        from iaso.understand import clarify

        return bool(((clarify.conversation(transcript, "") or {}).get("last_reply") or "").strip())
    except Exception:  # noqa: BLE001 - unsure: start the worker
        return True


def upkeep_waiting(root: Any, session: str, transcript: Any = None) -> bool:
    """SR-554: whether a turn end left upkeep for the worker, decided from file stats and
    names alone: a reply to read, an owner label newer than the last told mark or calibration,
    an interrupted pass, a waiting judge question, counts that moved since they were built."""
    folder = files.session_dir(Path(root), session)
    if _last_reply(transcript) or (folder / "backlog.json").exists() or _questions_waiting(root):
        return True
    told = files.read_json(folder / "told.json")
    mark = str(told.get("mark") or "") if isinstance(told, Mapping) else ""
    if not isinstance(told, Mapping) or _newest(root, LABEL_KINDS) > max(
            mark, _newest(root, ("calibration",))):
        return True
    built = files.read_json(state_dir(Path(root)) / "session" / "status.json")
    return not isinstance(built, Mapping) or built.get("built_mark") != log_mark(root)


def queue_after_stop(root: Any, session: str, turn: Mapping[str, Any],
                     transcript: Any = None) -> None:
    """SR-375: the stop hook's work its reader does not need before the next step (the
    owner-words confirmations, the upkeep, the jobs to queue) is left to the background
    worker, started now; SR-554: only when ``upkeep_waiting`` finds some, so a turn end with
    nothing waiting starts no full process. Never raises (a hook calls this)."""
    try:
        files.write_json_atomic(files.session_dir(Path(root), session) / AFTER_STOP,
                                {"turn": dict(turn), "transcript": transcript})
        from iaso.understand import worker

        if upkeep_waiting(root, session, transcript):
            worker.start_detached(Path(root), session)
        # else the file stays; the next turn end or a started worker takes it
    except Exception:  # noqa: BLE001 - the next turn end queues it again
        pass


def drop_dead_claims(root: Any, session: str) -> None:
    """SR-554: ``after_stop.json.<pid>`` claims of workers that no longer run are not work."""
    from iaso.understand.worker import _pid_alive

    for claim in files.session_dir(Path(root), session).glob(f"{AFTER_STOP}.*"):
        pid = claim.name.rsplit(".", 1)[-1]
        if pid.isdigit() and not _pid_alive(int(pid)):
            claim.unlink(missing_ok=True)


def after_stop(core: Any, session: str) -> None:
    """In the worker: the work a turn end left (``queue_after_stop``); its lines reach the
    agent at the next prompt (``worker.say``)."""
    path = files.session_dir(Path(core.root), session) / AFTER_STOP
    drop_dead_claims(core.root, session)
    # claimed by an atomic rename, so one worker does it and an ``after_stop.json*`` file
    # means its lines are not all said yet
    claimed = path.with_name(f"{AFTER_STOP}.{os.getpid()}")
    try:
        os.replace(path, claimed)
    except OSError:
        return
    forget = getattr(core, "forget_log", None)
    if forget is not None:   # a turn ended since this core last read: the log moved
        forget()
    try:
        data = files.read_json(claimed)
        if not isinstance(data, Mapping):
            return
        turn = data.get("turn") if isinstance(data.get("turn"), Mapping) else {}
        from iaso import levels
        from iaso.understand import worker

        levels.SESSION = session        # its loop's levels count, as in its hooks
        for line in _turn_upkeep(core, session, turn, data.get("transcript")):
            worker.say(core.root, session, line)
        from iaso.hosts.claude_code.snapshot import refresh_counts

        refresh_counts(core, if_moved=True)   # the status line counts the stop hook left
    finally:
        claimed.unlink(missing_ok=True)


ASK_OWNER = ("iaso: only the owner can settle this; ask the owner now with the question tool, "
             "in plain words with options and no id; choose nothing yourself:")


def owner_line(core: Any, session: str, *, regression: str = "") -> str:
    """SR-373: the owner's one plain line at a turn end, only when something needs them: a
    regression on confirmed behaviour (worded by the stop hook), else a merge that waits for
    their decision. Nothing inside an open intent loop (the band shows its step) and nothing
    already said in the session; the judge's questions reach the owner through the agent's
    question tool (SR-361), never here."""
    from iaso.understand.cmd_intent import loops

    if any(d.get("step") != "proven" and not d.get("handed_to")
           for _, d in loops(core.root, session)):
        return ""
    line = regression
    if not line:
        try:
            from iaso.mergedriver.conflicts import open_conflicts

            n = len(open_conflicts(core))
        except Exception:  # noqa: BLE001 - an advisory lane never fails the stop
            n = 0
        line = (f"iaso: a merge waits for your decision on {n} conflicting "
                f"record{'s' if n > 1 else ''}") if n else ""
    told = Told(core.root, session, _iso(time.time()))
    if not line or line in told.notices:
        return ""
    told.notices.add(line)
    told.dirty = True
    told.save()
    return line
