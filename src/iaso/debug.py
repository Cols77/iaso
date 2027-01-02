"""The debug workflow (SR-220, SR-221, SR-300, SR-519), standalone: ``iaso debug`` lists the
cases; ``iaso debug run [ID ...] [--dry-run]`` reruns them.

The cases iaso could not settle on its own (today: stale and dangling links) are rerun once
through the step the turn end runs, ``links.repin_after_tests`` (tests, then the meaning
cascade). What each case did and what it still needs is reported as text; a record whose
meaning changed under a decision becomes one owner question through the question tool (SR-300
EX-3), never a card. The iaso line counts the cases in debugging and the ones resolved.
Nothing here confirms anything or changes a record's meaning.
"""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from iaso import casestate
from iaso.paths import is_checkout, state_dir

LINE = "iaso: debug: {n} cases, {resolved} resolved, {open} still in debugging"
STORE = ("cache", "debug")  # under the records folder
DANGLING = "its target no longer exists, so there is nothing to repin to: relink it"
OWN_KINDS = frozenset({"landing-step", "validate"})   # DEC-316: iaso's own, at a landing
FIXED = ("iaso: the iaso defect you hit is fixed in main ({kind}: {detail}); retry {retry}: "
         "until that works the case reads landed, not proven (then iaso debug done {id})")
RELOAD = ("iaso: the iaso defect you hit ({kind}: {detail}) is fixed in main, reload plugins: "
          "this session runs another build ({built}); then retry {retry}")
CAME_BACK = ("iaso: the iaso defect {id} came back ({kind}: {detail}): the old case is "
             "reopened with its history ({n} earlier) and its fix runs again; iaso debug lists it")
# SR-367 (DEC-372): a known problem that changes warns the session that owns its case
PROVEN = ("iaso: the iaso defect you hit is proven fixed ({kind}: {detail}): nothing is left "
          "to retry for it")
BACK_ELSEWHERE = ("iaso: the iaso defect you hit came back in another session ({kind}: "
                  "{detail}): the case is reopened there with its history ({n} earlier); "
                  "iaso debug lists it")
LANDED = casestate.LANDED
LOCK_STALE_S = 30   # a case file is written in milliseconds
REGISTER = ("known-issues.json",)  # under the records folder
RECENT_DAYS = 14
RETRY = {"hook-error": "what ran the {target} hook", "landing-step": "the landing's {target} step",
         "validate": "iaso validate", "report": "what you flagged", "job-failed": "the job"}


def _written(root: Path | str) -> dict[str, float]:
    """When each case file was last written, by file name, in one scan of every checkout."""
    out: dict[str, float] = {}
    for home in _homes(root):
        for path in _folder(home).glob("*.json"):
            with contextlib.suppress(OSError):
                out.setdefault(path.name, path.stat().st_mtime)
    return out


def opened(row: dict[str, Any], written: dict[str, float]) -> float:
    """When a case was filed: stored since then; an older case falls back to its file's time."""
    return float(row.get("opened") or written.get(_name(str(row["id"])), 0.0))


def _name(case_id: str) -> str:
    return re.sub(r"[^\w.-]", "_", case_id) + ".json"


def _folder(root: Path | str) -> Path:
    return state_dir(Path(root)).joinpath(*STORE)


def _homes(root: Path | str) -> list[Path]:
    """SR-658: the repository's checkouts that may hold case files, the main one first: new
    cases are written there, so removing a work copy loses none; a copy's older ones are read
    beside them. Git's own files are read, no process runs."""
    from iaso import log
    from iaso.paths import IasoPaths

    def is_main(path: Path) -> bool:
        top = next((d for d in (path, *path.parents) if is_checkout(d)), None)
        return top is not None and (top / ".git").is_dir() and state_dir(path).is_dir()

    here = Path(root)
    every = [here, *log.sibling_roots(IasoPaths(here))]
    return sorted(every, key=lambda r: not is_main(r))      # stable: ``root`` is next


def _case_path(root: Path | str, case_id: str) -> Path:
    """The file of a case: where it already is, else in the main checkout."""
    paths = [_folder(home) / _name(case_id) for home in _homes(root)]
    return next((p for p in paths if p.exists()), paths[0])


# a whole session id or digest, never a shorter run of letters and digits
_WHOLE_ID = re.compile(r"\b(?:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
                       r"|(?:sha256:)?[0-9a-f]{64}|[0-9a-f]{40})\b")


def _same(text: str) -> str:
    """One cause, one id: the digest ignores the numbers (a pid, a line number) and whole ids
    (the session a message names: one failure was 18 cases, one per session that met it)."""
    return hashlib.sha1(re.sub(r"\d+", "", _WHOLE_ID.sub("", text)).encode()).hexdigest()[:8]


def _symptom(kind: Any, target: Any, detail: Any) -> str:
    """What makes two failures the same case. A failed job's target is that job's own id, new
    for every job, so it is no part of the symptom: the same kind of job failing again is the
    case already open, not one more (report-64e2cb0f)."""
    if kind == "job-failed":
        target = ""
    return _same(f"{kind}:{target}:{detail}")


def _symptom_of(row: dict[str, Any]) -> str:
    """A stored case's symptom as ``_symptom`` gives it now; its own stored one when its
    words are gone."""
    if row.get("kind") and row.get("detail") is not None:
        return _symptom(row.get("kind"), row.get("target") or "", row.get("detail"))
    return str(row.get("symptom") or "")


def open_case(root: Path | str, *, id: str, kind: str, target: str, detail: str,
              log: str = "", session: str | None = None, by: str = "hook") -> str | None:
    """SR-325: one case file per id, written the moment a failure happens (idempotent; a
    failure to write it is swallowed, since it runs inside the failing step). It keeps the
    session that detected it (DEC-318), told there once its fix is in main (``lines``).
    SR-356, SR-357: a case is found by its symptom too, and a known issue's symptom is that
    issue's case; a closed one seen again reopens with its history, unless its fix is in main
    and this session runs an older plugin (then the session is told to reload plugins).
    Returns the case's id."""
    try:
        from iaso import build, stale

        where = session or stale.current_session(root)
        symptom = _symptom(kind, target, detail)
        issue = known_issue(root, detail)
        id = issue["id"] if issue else id
        rows = all_cases(root)
        old = next((r for r in rows if r["id"] == id), None) or next(
            (r for r in rows if r.get("symptom") == symptom), None) or next(
            (r for r in rows if _symptom_of(r) == symptom), None)
        if old is not None:
            old = _met_again(root, old, where, detail)
        fixed = bool(issue) and issue.get("state") == "fixed"
        row = old or {"id": id, "kind": kind, "target": target, "detail": detail,
                      "state": "open", "log": log, "session": where, "symptom": symptom,
                      "filed_by": by, "opened": round(time.time(), 3),
                      **({"issue": issue["id"]} if issue else {})}
        if old is None and not fixed:
            return _write_case(root, row, queue=True)
        if old is not None and (old.get("state") == "open"
                                or (old.get("branch") and not old.get("landed"))):
            _seen_again(root, old, detail, log)
            return str(old["id"])  # still open, or its fix waits to land: nothing new
        landed = (old or {}).get("landed") or (issue or {}).get("fix")
        if landed and build.outdated(root)[0]:   # SR-357 EX-2: fixed in main, not loaded here
            return _write_case(root, {**row, "state": "resolved", "landed": str(landed),
                                      "session": where})
        prior = old or {"state": "fixed"}   # a known issue fixed before any case of it here
        return _write_case(root, _opened_again({**row, "detail": detail}, prior, landed, where),
                           queue=True)
    except Exception:  # noqa: BLE001 - recording a case never fails the step that failed
        return None


def _met_again(root: Path | str, row: dict[str, Any], session: str, detail: str
               ) -> dict[str, Any]:
    """``row`` with this occurrence in ``seen``: the session that met it and the ids its message
    names, each pair once."""
    ids = _WHOLE_ID.findall(detail)
    seen = list(row.get("seen") or ())
    if (session, ids) in [(row.get("session"), _WHOLE_ID.findall(str(row.get("detail")))),
                          *((s["session"], s["ids"]) for s in seen)]:
        return row
    seen.append({"session": session, "ids": ids, "at": round(time.time(), 3)})
    _update(root, [row["id"]], seen=seen)
    return {**row, "seen": seen}


# what a case keeps when it opens again: what it is, how to try it, and its history
KEPT = ("id", "kind", "target", "detail", "log", "symptom", "filed_by", "opened", "issue", "retry",
        "screen", "where", "duplicates", "origin", "seen")


def _opened_again(row: dict[str, Any], prior: dict[str, Any], landed: Any,
                  session: str) -> dict[str, Any]:
    was = {**{k: prior.get(k) for k in ("state", "proven", "closed", "session", "detail",
                                        "report")},
           "landed": landed}
    return {**{k: row[k] for k in KEPT if k in row}, "state": "open", "session": session,
            "came_back": session, "since": round(time.time(), 3),
            "history": [*prior.get("history", []), {k: str(v) for k, v in was.items() if v}]}


def reopen(root: Path | str, case_id: str, why: str) -> None:
    """SR-657 EX-7: what first failed fails again on the landed build: the same case is open
    again, with its history, and is taken up."""
    row = next(r for r in all_cases(root) if r["id"] == case_id)
    new = _opened_again(row, {**row, "report": why}, row.get("landed"), str(row.get("session")))
    path = _case_path(root, case_id)
    with _locked(path):
        _save(path, new)
    _touch(root)
    _queue_fix(root, case_id, again=True)


def _save(path: Path, row: dict[str, Any]) -> None:
    """Write a case file whole or not at all: a reader never sees half of it."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(row, ensure_ascii=False, indent=1), encoding="utf-8")
    for attempt in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:     # Windows: a reader has the file open for a moment
            if attempt == 19:
                raise
            time.sleep(0.01)


@contextlib.contextmanager
def _locked(path: Path, pause: float = 0.005) -> Iterator[None]:
    """One writer at a time per case file: a sidecar made exclusively, holding its owner's
    token, removed only by its owner; one with an mtime older than LOCK_STALE_S is a dead
    holder's and is broken.
    shortcut: a write stalled for more than LOCK_STALE_S can lose an update; a real file-lock
    API is the upgrade if that is ever seen."""
    lock = path.with_name(path.name + ".lock")
    token = f"{os.getpid()}-{uuid.uuid4().hex}"
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, token.encode())
            os.close(fd)
            break
        except FileExistsError:
            with contextlib.suppress(OSError):
                if time.time() - lock.stat().st_mtime > LOCK_STALE_S:
                    lock.unlink()
                    continue
            time.sleep(pause)
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            if lock.read_text("utf-8") == token:
                lock.unlink()


def _write_case(root: Path | str, row: dict[str, Any], queue: bool = False) -> str:
    path = _case_path(root, row["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with _locked(path):
        _save(path, row)
    _touch(root)
    if queue and (row.get("kind") != "report" or _triaged(root, row)):
        _queue_fix(root, row["id"])
    return str(row["id"])


def _seen_again(root: Path | str, row: dict[str, Any], detail: str, log: str) -> None:
    """A failure seen again takes up the case that waited for it: one with too little evidence
    is diagnosed again with the new one (SR-654 EX-4), a parked one goes back to the owner's
    next question, saying so (SR-656 EX-4)."""
    if (row.get("on") or {}).get("kind") in ("evidence", "tool"):
        release(root, str(row["id"]), detail=detail, log=log or row.get("log", ""))
    elif row.get("parked"):
        _update(root, [str(row["id"])], parked=False, again=True, waiting="", stopped=True)


def release(root: Path | str, case_id: str, **fields: Any) -> None:
    """What the case waited on is there: it is taken up again."""
    _update(root, [case_id], **{"on": None, "waiting": "", "stage": "", "check": None,
                                "cause": None, **fields})
    _queue_fix(root, case_id, again=True)


def finish(root: Path | str, case_id: str, **how: str) -> int:
    """SR-653 EX-2, SR-654: end a case (``closed`` with the reason, or ``proven`` with the date)
    and, with it, the cases that are the same defect and the report all of whose parts have
    ended; a case that waited on it is taken up again. Returns how many cases changed (0 or
    1)."""
    done = _update(root, [case_id], state="resolved", waiting="", question=None, asked=None,
                   on=None, stage="", stopped=False, parked=False, **how)
    rows = {str(r["id"]): r for r in all_cases(root)}
    said = how.get("closed") or "its fix is confirmed"
    for other, row in rows.items():
        if state(row) in casestate.DONE:
            continue
        on = row.get("on") or {}
        if row.get("duplicate_of") == case_id:
            finish(root, other, closed=f"the same defect as {case_id}: {said}")
        elif on.get("kind") == "parts" and case_id in on["what"] and all(
                p not in rows or state(rows[p]) in casestate.DONE for p in on["what"]):
            finish(root, other, closed="each of its parts has ended")
        elif on.get("kind") == "case" and on.get("what") == case_id:
            release(root, other)
    return done


TRIAGE_SCHEMA = {"type": "object", "required": ["verdict"], "additionalProperties": False,
                 "properties": {"verdict": {"type": "string", "enum": ["fault", "new-behaviour"]}}}
TRIAGE_SYSTEM = ("You read one report filed against iaso. Answer fault when it says iaso does "
                 "something wrong (a crash, a wrong result, a broken promise). Answer "
                 "new-behaviour when it asks iaso to do something it never did.")


def classify_report(root: Path | str, words: str) -> str | None:
    """SR-508: one cheap judge call: ``fault``, ``new-behaviour`` or None (no judge reachable)."""
    try:
        from iaso.api import open_core
        from iaso.contracts import Job
        from iaso.understand.dispatch import configured

        core = open_core(Path(root))
        job = Job(id="report-triage-" + _same(words), kind="report-triage")
        got = configured(core, model=str(core.config.understand.judge_model)).run(
            job, system=TRIAGE_SYSTEM, user=json.dumps({"report": words}, ensure_ascii=False),
            schema=TRIAGE_SCHEMA, on_step=lambda _step: None)
        return got.get("verdict") or None
    except Exception:  # noqa: BLE001 - no judge, no verdict: the report waits
        return None


def _triaged(root: Path | str, row: dict[str, Any]) -> bool:
    """SR-508: whether a filed report may be queued. New behaviour asks the owner once (open an
    intent loop or drop it); no judge says once that the report waits. Either way it stays open."""
    verdict = classify_report(root, str(row.get("detail")))
    if verdict == "fault":
        return True
    if verdict is None:
        from iaso.api import open_core
        from iaso.understand.dispatch import providers

        core = open_core(Path(root))
        said = f"{row['id']}: waits for the judge"
        if not providers.said_before(core, "triage-said", said):
            providers.remember_said(core, "triage-said", said)
            print(f"iaso: report {row['id']} is not queued: it waits for the judge")
        _update(root, [row["id"]], stage="held")
        return False
    text = (f'You asked for something new: "{row.get("detail")}". It is not a fault, so it is '
            "not sent to the fixer. Open an intent loop on it, or drop it?")
    from iaso import caseflow

    asked = {
        "question": text,
        "options": [{"label": "Open an intent loop (Recommended)",
                     "description": "Does: starts an intent loop on this request. Leaves undone: "
                                    "nothing is fixed in the background. Recommended: the "
                                    "request adds behaviour, which an intent loop builds."},
                    {"label": "Drop it",
                     "description": "Does: the report is set aside. Leaves undone: the "
                                    "behaviour is not built."}]}
    _update(root, [row["id"]], stage="owner", asked=caseflow.ask_of(asked, "drop"))
    return False


def known_issues(root: Path | str) -> list[dict[str, Any]]:
    """SR-357: the register of known issues (``.iaso/known-issues.json``); none when absent."""
    try:   # JSON, not YAML: the session-start hook never imports yaml (HC2)
        data = json.loads(state_dir(Path(root)).joinpath(*REGISTER).read_text("utf-8"))
    except (OSError, ValueError):
        return []
    rows = data.get("issues") if isinstance(data, dict) else None
    return [r for r in rows or [] if isinstance(r, dict) and r.get("id") and r.get("symptom")]


def known_issue(root: Path | str, text: str) -> dict[str, Any] | None:
    """The known issue whose symptom (a case-insensitive pattern) ``text`` shows, if any."""
    for row in known_issues(root):
        try:
            if re.search(str(row["symptom"]), text, re.IGNORECASE):
                return row
        except re.error:
            continue
    return None


def known_lines(root: Path | str, today: datetime.date | None = None) -> list[str]:
    """SR-357 EX-1: for the session start, the open known issues and the ones fixed lately (an
    issue whose case is open again counts as open), in one or two lines."""
    issues = known_issues(root)
    cases = {r["id"]: r for r in all_cases(root)} if issues else {}
    since = (today or datetime.date.today()) - datetime.timedelta(days=RECENT_DAYS)

    def recent(row: dict[str, Any]) -> bool:
        try:
            return datetime.date.fromisoformat(str(row.get("fixed"))[:10]) >= since
        except ValueError:
            return False

    def named(rows: list[dict[str, Any]]) -> str:
        return "; ".join(f"{r['id']} {r.get('title') or r['symptom']}" for r in rows)

    out, opened = [], [r for r in issues if _is_open(r, cases)]
    fixed = [r for r in issues if not _is_open(r, cases) and recent(r)]
    if opened:
        out.append(f"iaso: known issues open: {named(opened)}")
    if fixed:
        out.append(f"iaso: known issues fixed lately: {named(fixed)}; seen again: "
                   "iaso debug report <what you saw>")
    return out


def _is_open(row: dict[str, Any], cases: dict[str, dict[str, Any]]) -> bool:
    """A known issue is open unless fixed; a fixed one whose case reopened is open again."""
    return row.get("state") != "fixed" or cases.get(row["id"], {}).get("state") == "open"


def known_pane(root: Path | str) -> dict[str, Any]:
    """SR-367: what the band's known problems line counts and its pane lists (``iaso mod
    known``): each issue's symptom, cause, fix, state and its case's history, open ones first."""
    issues = known_issues(root)
    cases = {r["id"]: r for r in all_cases(root)} if issues else {}
    rows = []
    for row in issues:
        case = cases.get(row["id"], {})
        history = [", ".join(filter(None, (h.get("state"), h.get("landed") and f"fix {h['landed']}",
                                           h.get("proven") and f"proven {h['proven']}",
                                           h.get("detail"))))
                   for h in case.get("history", []) if isinstance(h, dict)]
        if case.get("state") == "open" and case.get("history"):
            history.append(f"open again: {case.get('detail', '')}")
        rows.append({**{k: str(row.get(k) or "") for k in
                        ("id", "title", "symptom", "cause", "fix", "fixed")},
                     "state": "open" if _is_open(row, cases) else "fixed", "history": history})
    rows.sort(key=lambda r: r["state"] != "open")   # stable: the register's order within each
    return {"open": sum(r["state"] == "open" for r in rows), "issues": rows}


def _queue_fix(root: Path | str, case_id: str, again: bool = False) -> None:
    """SR-326: in iaso's own repository the case also becomes a background self-debug job. A
    case taken up ``again``, or filed inside a job (a job queues none, SR-104), is marked and
    queued at the next turn of a session, under a job of its own; one passed on by another
    project waits for that turn too: nothing runs here on behalf of a session there. In another
    project the case is passed on (SR-660)."""
    from iaso import elsewhere, selfdebug, stale
    from iaso.api import open_core
    from iaso.understand import queue
    from iaso.understand import selfdebug as kind

    core = open_core(Path(root))
    row = next((r for r in all_cases(root) if r["id"] == case_id), {})
    if selfdebug.applies(core) is not None:
        elsewhere.pass_on(root, row)
        return
    if row.get("filed_by") == elsewhere.BY and not again:
        _update(root, [case_id], take_up=str(time.time_ns()))
        return
    session = stale.current_session(core.root)
    if again or os.environ.get("IASO_JOB"):
        _update(root, [case_id], take_up=str(time.time_ns()))
        if not os.environ.get("IASO_JOB"):
            kind.take_up(core, session)
    else:
        queue.enqueue(core, kind.build(core, session, case=case_id))


def cases_in(root: Path | str) -> list[dict[str, Any]]:
    """The cases whose file is in this one checkout."""
    out: list[dict[str, Any]] = []
    for path in sorted(_folder(root).glob("*.json")):
        try:
            row = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(row, dict) and row.get("id"):
            out.append(row)
    return out


def all_cases(root: Path | str) -> list[dict[str, Any]]:
    """Every case of the repository once, whichever checkout holds it (SR-658); the main
    checkout's file wins over an older one in a work copy."""
    out: dict[str, dict[str, Any]] = {}
    for home in _homes(root):
        for row in cases_in(home):
            out.setdefault(str(row["id"]), row)
    return list(out.values())


def open_cases(root: Path | str) -> list[dict[str, Any]]:
    return [r for r in all_cases(root) if r.get("state") == "open"]


def state(row: dict[str, Any]) -> str:
    """SR-657: the case's one state (``casestate``), the same wherever a case is shown."""
    return casestate.state(row)


def _update(root: Path | str, ids: list[str], **fields: Any) -> int:
    changed = 0
    for case_id in ids:
        path = _case_path(root, case_id)
        if not path.exists():
            continue
        with _locked(path):     # the read and the write are one step
            try:
                row = json.loads(path.read_text("utf-8"))
            except (OSError, ValueError):
                continue
            if any(row.get(k) != v for k, v in fields.items()):
                new = {**row, **fields}
                if state(new) != state(row):    # SR-658: since when it is in this state
                    new["since"] = round(time.time(), 3)
                _save(path, new)
                changed += 1
    if changed:
        _touch(root)
    return changed


def _touch(root: Path | str) -> None:
    from iaso.understand import loops

    loops.touch(Path(root))


def loop_rows(root: Path | str) -> list[dict[str, Any]]:
    """SR-391: one loop-list row per case iaso is fixing and not done with (a resolved,
    proven one is not listed); read only."""
    titles = {r["id"]: str(r.get("title") or "") for r in known_issues(root)}
    out: list[dict[str, Any]] = []
    plain: dict[str, dict[str, Any]] = {}     # symptom -> its one "fix not started" row
    written = _written(root)
    for row in all_cases(root):
        stage, live = str(row.get("stage") or ""), False
        left = ["the fix", "tests", "landing", "the live check"]
        waits, words = "", "open, fix not started"
        now = state(row)
        if now in casestate.DONE:
            continue
        if now == casestate.OWNER:
            words, left, waits = "waits for the owner", ["the owner's answer"], "the owner"
        elif now == casestate.WAITING:
            waits = casestate.waits_on(row)
            words = {"held": "held: no judge model", "turn": "waits its turn: one fix at a time"
                     }.get(stage) or f"waits on {waits}"[:200]
        elif now == casestate.READY:
            words, left = "fix committed, waits to land", ["landing", "the live check"]
        elif now == LANDED:
            words, left = "landed, not checked live", ["the live check"]
        elif now == casestate.FIXING:
            live = True
            words, left = (f"fix being written (round {row.get('round')})", left[1:]) \
                if stage == "fix" else ("fix written, tests running", left[2:])
        goal = titles.get(str(row.get("issue"))) or (str(row.get("detail") or "").splitlines()
                                                     or [""])[0]
        mtime = written.get(_name(str(row["id"])), 0)
        last = datetime.datetime.fromtimestamp(mtime, datetime.UTC).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
        if words == "open, fix not started":
            # one failure opened as several cases (before ``_symptom``) is one loop, not one
            # more idle loop per session that met it (report-64e2cb0f)
            same = _symptom_of(row)
            if same in plain:
                first = plain[same]
                first["same"] += 1
                first["progress"] = f"{words} ({first['same']} cases of the same failure)"
                if last > first["last"]:
                    first["last"], first["idle_since"] = last, last[:10]
                continue
        out.append({
            "kind": "debug", "id": str(row["id"]), "intent": "", "goal": goal[:100],
            "goal_full": goal, "progress": words, "done": [], "left": left, "waits": waits,
            "live": live, "state": "running" if live else "idle", "last": last,
            "idle_since": "" if live else last[:10], "branch": str(row.get("branch") or ""),
            "root": str(root), "session": "", "reopen": False, "send": False, "message": None})
        if words == "open, fix not started":
            plain[same] = {**out[-1], "same": 1}
            out[-1] = plain[same]
    for row in out:
        row.pop("same", None)
    return out


def resolve(root: Path | str, ids: list[str]) -> int:
    """Mark cases resolved; returns how many changed."""
    return _update(root, ids, state="resolved", waiting="", question=None, resume_pick="",
                   benchmark=None)


def report(root: Path | str, id: str, text: str) -> None:
    _update(root, [id], report=text)


def hook_error(root: Path | None, name: str, detail: str) -> None:
    """SR-325 EX-1: a hook that raised leaves one case, the same error once. The id ignores
    the numbers in the traceback (a temp file's pid, line numbers), so one cause is one case
    and one background fix, not one per process that hit it."""
    if root is None:
        return
    lines = detail.strip().splitlines()
    open_case(root, id=f"hook-{name}-{_same(detail)}",
              kind="hook-error", target=name, detail=lines[-1] if lines else name, log=detail,
              by="hook")


def from_landing(root: Path | str, found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """DEC-316: where self-debug runs, iaso's own defects a landing found (a failed step, a
    validate error) open real cases, queued for the background fix like hook errors; the
    cases left (stale links, judge questions, tests) stay with the agent (SR-300). In another
    project whose owner named iaso's checkout, a failed step of the landing is passed on."""
    from iaso import elsewhere, selfdebug
    from iaso.api import open_core

    try:
        own = OWN_KINDS if selfdebug.applies(open_core(Path(root))) is None else \
            OWN_KINDS & set(elsewhere.KINDS) if elsewhere.source() else frozenset()
    except Exception:  # noqa: BLE001 - the landing's cases are never lost
        return found
    for c in found:
        if c["kind"] in own:
            open_case(root, id=f"{c['id']}-{_same(str(c['detail']))}", kind=c["kind"],
                      target=str(c["target"]), detail=str(c["detail"]), by="hook")
    return [c for c in found if c["kind"] not in own]


def landed(root: Path | str, head: str) -> None:
    """DEC-318, SR-657: at a landing, a fixed case whose fix is now in main is marked landed,
    naming main's commit, and tried again there in the background."""
    from iaso import caseflow

    for row in all_cases(root):
        if row.get("branch") and not row.get("landed") and (
                at := caseflow.landed_as(Path(root), str(row["branch"]), head)):
            _update(root, [row["id"]], landed=at)
            if row.get("kind") != "repin":
                _queue_fix(root, str(row["id"]), again=True)
    caseflow.landed_since(Path(root))       # SR-654 EX-1: a cause that has landed


def in_main(root: Path | str, branch: str) -> bool:
    """The branch has work of its own and its tip is in the main checkout's head."""
    from iaso import selfdebug, workcopy

    return selfdebug.landed(workcopy.main_root(Path(root)), branch)


def merge_duplicates(root: Path | str) -> list[str]:
    """SR-518: at a landing, every open case whose symptom matches an older open case is
    linked to the oldest one (``duplicate_of``; the oldest lists them in ``duplicates``).
    Nothing is closed: closing is ``iaso debug done --reason``. Resolved cases are never
    linked. Returns the ids newly linked."""
    written = _written(root)

    keepers: dict[str, dict[str, Any]] = {}
    linked: list[str] = []
    for row in sorted(open_cases(root), key=lambda r: opened(r, written)):
        symptom = _symptom_of(row)
        keeper = keepers.setdefault(symptom, row) if symptom else row
        if keeper is row:
            continue
        if row.get("duplicate_of") != keeper["id"]:
            _update(root, [row["id"]], duplicate_of=keeper["id"])
            linked.append(str(row["id"]))
        keeper["duplicates"] = [*keeper.get("duplicates", []), str(row["id"])]
    for keeper in keepers.values():
        if keeper.get("duplicates"):
            known = _case_path(root, keeper["id"]).stat().st_mtime
            _update(root, [keeper["id"]], duplicates=sorted(set(keeper["duplicates"])))
            os.utime(_case_path(root, keeper["id"]), (known, known))   # it stays the oldest
    return linked


def _ago(at: float) -> str:
    s = max(time.time() - at, 0)
    return (f"{int(s // 86400)} d" if s >= 86400 else f"{int(s // 3600)} h" if s >= 3600
            else f"{int(s // 60)} min") if at > 0 else "an unknown time"


def next_steps(rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    """SR-658: every unfinished case in order, each with its state, next step, who acts and
    since when. Read from the case files alone: no test, no model, no git."""
    out = []
    for row in casestate.order(rows):
        step, who = casestate.next_step(row)
        out.append({"case": str(row["id"]), "state": state(row), "next": step, "who": who,
                    "since": _ago(casestate.since(row)),
                    "what": (str(row.get("detail") or row.get("kind")).splitlines() or [""])[0]})
    return out


def _step_line(n: int, c: dict[str, str]) -> str:
    return (f"{n}. {c['case']}: {c['state']} for {c['since']}; next: {c['next'][:110]} "
            f"({c['who']}); {c['what'][:80]}")


def _next(root: Path | str, as_json: bool) -> int:
    todo = next_steps(all_cases(root))
    if as_json:
        from iaso.cliutil import emit

        emit({"cases": todo}, True)
        return 0
    print(f"iaso: debug: {len(todo)} unfinished cases")
    for n, case in enumerate(todo, 1):
        print("  " + _step_line(n, case))
    return 0


def _for_coordinator(rows: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """The coordinator's list at every turn; what the owner has to answer is asked apart."""
    from iaso.coordinator import SHOWN

    todo = next_steps(rows)
    if not todo:
        return []
    more = f"\n  and {len(todo) - SHOWN} more: iaso debug next" if len(todo) > SHOWN else ""
    return [("coordinator", f"iaso: you coordinate: {len(todo)} unfinished iaso cases, in order; "
             "get each next step moving. iaso debug land <case> lands a fix that is ready "
             "without asking the owner, or says what holds it; any other branch lands as "
             "before:\n" + "\n".join("  " + _step_line(n, c) for n, c in
                                    enumerate(todo[:SHOWN], 1)) + more)]


def lines(root: Path | str, session: str,
          rows: list[dict[str, Any]] | None = None) -> list[tuple[str, str]]:
    """``(key, text)`` for the agent's next prompt. SR-658: the session the owner named
    coordinator gets the list of every unfinished case, a fix ready to land among them
    (DEC-317: iaso never merges it); any other hears of its own cases only. A case it detected
    whose fix is in main is fixed, with what to retry (DEC-318: nothing held it). SR-356: it
    reads landed, not proven, or says to reload plugins when this session runs an older build;
    a case that came back in this session says so, with its history. SR-367: the session that
    owns a case is told when it is proven, or when it came back in another session."""
    from iaso import build, coordinator

    rows = all_cases(root) if rows is None else rows
    leads = bool(session) and coordinator.named(root) == session
    out = _for_coordinator(rows) if leads else []
    late: tuple[bool, str] | None = None
    for row in rows:
        what = {k: str(row.get(k) or "") for k in ("id", "branch", "kind", "detail", "target")}
        n = len(row.get("history") or [])
        before = (row.get("history") or [{}])[-1]
        if row.get("state") == "open" and row.get("came_back") == session:
            out.append((f"back:{row['id']}:{n}", CAME_BACK.format(n=n, **what)))
        elif row.get("state") == "open" and row.get("came_back") and isinstance(
                before, dict) and before.get("session") == session:
            out.append((f"back:{row['id']}:{n}", BACK_ELSEWHERE.format(n=n, **what)))
        elif row.get("branch") and not row.get("landed"):
            continue                    # its next step is the coordinator's: the list names it
        elif state(row) == LANDED and row.get("session") == session:
            retry = RETRY.get(what["kind"], "what failed ({target})").format(**what)
            late = late or build.outdated(root)
            out.append((f"reload:{row['id']}", RELOAD.format(retry=retry, built=late[1], **what))
                       if late[0] else (f"fixed:{row['id']}", FIXED.format(retry=retry, **what)))
        elif row.get("kind") == "github-issue" and row.get("session") == session \
                and row.get("closed") and not row.get("consumed"):
            out.append((f"issue:{row['id']}", f"iaso: issue {what['target']} on GitHub needs no "
                        f"fix: {row['closed']}. Tell the owner in one line."))
        elif row.get("proven") and row.get("session") == session:
            out.append((f"proven:{row['id']}", PROVEN.format(**what)))
    return out


def flag(root: Path | str, words: str, by: str = "agent") -> str:
    """DEC-319: what the owner or the agent noticed (a wrong result, not a crash) is a case,
    queued for the same background fix as a crash."""
    case_id = f"report-{_same(words)}"
    return open_case(root, id=case_id, kind="report", target="flagged", detail=words,
                     by=by) or case_id


def cases(core: Any, selectors: list[str], *, dry_run: bool = False,
          session: str | None = None, **test_doubles: Any) -> list[dict[str, str]]:
    """One ``{case, state, what}`` per stale or dangling link of ``selectors`` (record IDs or
    link ids; none: every record with one). ``state`` is ``resolved``, ``would resolve`` (dry
    run) or ``open``; ``what`` says what happened or what is missing."""
    from iaso import stale
    from iaso.links import LinkError, repin_after_tests

    states = [s for s in core.link_states() if s.state in ("stale", "dangling")]
    records = selectors or sorted({s.link.source for s in states})
    where = session or stale.current_session(core.root)
    out: list[dict[str, str]] = []
    for record in records:
        wanted = record.split("#")[0]
        out += [{"case": s.link.id, "state": "open", "what": DANGLING} for s in states
                if s.state == "dangling" and s.link.source == wanted
                and (record == wanted or s.link.id == record)]
        try:
            step = repin_after_tests(core, record, session=where, dry_run=dry_run,
                                     **test_doubles)
        except LinkError as exc:
            out.append({"case": record, "state": "open", "what": str(exc)})
            continue
        out += [{"case": c["link"], "state": "resolved",
                 "what": f"repinned ({c.get('tier', 'tests pass')})"} for c in step.changes]
        out += [{"case": link, "state": "would resolve", "what": why} for link, why in step.would]
        out += [{"case": link, "state": "open", "what": why} for link, why in step.refused]
    return out


def what(row: dict[str, Any]) -> str:
    """A case's listing words; SR-520: a closed one shows ``closed: <reason>``."""
    if row.get("closed") and row.get("state") != "open":
        return f"closed: {row['closed']}"
    return str(row.get("report") or row.get("detail") or row.get("kind"))


def _store_cases(root: Path | str, found: list[dict[str, str]],
                 dry_run: bool) -> list[dict[str, str]]:
    """The store's cases beside the links: a refused link whose rerun resolved it (or that is
    no longer stale) is marked resolved; the other kinds have no step to rerun yet."""
    out: list[dict[str, str]] = []
    for row in all_cases(root):
        link = str(row["target"])
        if row.get("state") == "open" and row.get("kind") == "stale-refused":
            mine = [c for c in found if c["case"] == link]
            if all(c["state"] == "resolved" for c in mine) and not dry_run:
                resolve(root, [row["id"]])
                row["state"] = "resolved"
            if mine:
                continue  # listed with the links
        # SR-519 EX-3: a rerun lists a case as resolved or open
        out.append({"case": row["id"], "what": what(row),
                    "state": "resolved" if state(row) in casestate.DONE else "open",
                    "filed_by": str(row.get("filed_by") or "unknown")})  # SR-507: old cases
    return out


def _elsewhere(core: Any, still_open: set[str]) -> None:
    """SR-327: outside iaso's own repository a case whose rerun failed again ends with a
    defect report (or, configured, a fix in the source checkout), once."""
    from iaso import selfdebug

    if selfdebug._own(Path(core.root)):
        return
    for row in open_cases(core.root):
        if row["id"] in still_open and not row.get("report"):
            if line := selfdebug.handle(core, row).line:
                print(line)


def _list(root: Path | str, as_json: bool) -> int:
    """SR-519: plain ``iaso debug`` lists the stored cases and counts them; it runs no test,
    no test-map rebuild and no model (the rerun pass is ``iaso debug run``)."""
    found = [{"case": r["id"], "state": state(r),
              "what": what(r), "filed_by": str(r.get("filed_by") or "unknown")}  # SR-507
             for r in all_cases(root)]
    resolved = sum(c["state"] in casestate.DONE for c in found)
    still = len(found) - resolved
    if as_json:
        from iaso.cliutil import emit

        emit({"cases": found, "open": still, "resolved": resolved}, True)
        return 0
    print(f"iaso: debug: {len(found)} cases, {still} open, {resolved} resolved"
          + ("; iaso debug run reruns the open ones" if still else ""))
    for c in found:
        print(f"  {c['case']}: {c['state']}: {c['what']} (filed by {c['filed_by']})")
    return 0


def _done(root: Path | str, ids: list[str], reason: str = "") -> int:
    """``iaso debug done <id>...``: cases settled by hand are resolved. SR-356 EX-1: a landed
    case is proven only from a session running main's build (where it was checked live).
    SR-520: with ``--reason`` the cases are closed (stale or duplicate): the reason is kept and
    no proven date is set, so no build check applies."""
    from iaso import build

    if reason:
        from iaso.progress import _alive

        busy = [str(r["id"]) for r in all_cases(root) if r["id"] in ids and r.get("state") == "open"
                and _alive(r.get("pid"))]
        for case_id in busy:
            print(f"iaso: debug: {case_id} is not closed: its fixer is running (pid "
                  f"{next(r['pid'] for r in all_cases(root) if r['id'] == case_id)}); "
                  "close it after it ends")
        done = sum(finish(root, i, closed=reason) for i in ids if i not in busy)
        print(f"iaso: debug: {done} cases closed: {reason}")
        return 0

    late, built = build.outdated(root)
    held = [r["id"] for r in all_cases(root)
            if late and r["id"] in ids and state(r) == LANDED]
    for case_id in held:
        print(f"iaso: debug: {case_id} stays {LANDED}: this session runs another "
              f"build ({built}); check it again once it runs the fix, then iaso debug done "
              f"{case_id}")
    done = sum(finish(root, i, proven=datetime.date.today().isoformat())
               for i in ids if i not in held)
    print(f"iaso: debug: {done} cases marked resolved")
    return 1 if held else 0


def _prune(root: Path | str) -> int:
    """SR-535: ``iaso debug prune`` runs the sweep now; branches stay."""
    from iaso import workcopy

    found = workcopy.sweep(Path(root))
    for line in found["kept"]:
        print(f"iaso: debug: {line}")
    print(f"iaso: debug: removed {len(found['removed'])} unused work copies"
          + (": " + ", ".join(found["removed"]) if found["removed"] else ""))
    return 0


VERIFY_JUDGE: Any = None   # seam: tests set a judge; None reads the configured model


def _verify(core: Any, ids: list[str], worktree: str | None, test: str | None) -> int:
    """SR-510: ``iaso debug verify <case> --worktree W --test T`` runs the background fixer's
    verification (``selfdebug._verify``) on a work copy. 0 when it holds, else 1 with why."""
    from iaso import selfdebug, stale
    from iaso.api import open_core

    if len(ids) != 1 or not worktree or not test:
        print("usage: iaso debug verify <case id> --worktree W --test T", file=sys.stderr)
        return 2
    case = next((c for c in all_cases(core.root) if c["id"] == ids[0]),
                {"id": ids[0], "target": ""})
    wt = Path(worktree)
    baseline = {s.link.id for s in core.link_states() if s.state in ("stale", "dangling")}
    state, why = selfdebug._verify(core, open_core(wt), wt, test, selfdebug._runner(open_core(wt)),
                                   VERIFY_JUDGE, baseline, stale.current_session(core.root), case)
    if state:
        print(f"iaso: debug verify: {ids[0]}: {state}: {why}")
        return 1
    print(f"iaso: debug verify: {ids[0]}: the fix holds" + (f" ({why})" if why else ""))
    return 0


def _fix(core: Any, ids: list[str], proof_evaluator: bool = False) -> int:
    """``iaso debug fix [id]``: the self-debug workflow on demand (SR-326)."""
    from iaso import selfdebug

    if (why := selfdebug.applies(core)) is not None:
        ended = [selfdebug.handle(core, c) for c in open_cases(core.root)
                 if not ids or c["id"] in ids]
        if passed := [o.line for o in ended if o.state == "passed"]:
            print("\n".join(passed))
        else:
            print(f"iaso: debug fix: {why}: no fix runs here; {selfdebug.route(core)}")
        return 0 if ended and len(passed) == len(ended) else 1
    todo = [c for c in open_cases(core.root) if not ids or c["id"] in ids]
    outcomes = [(c["id"], selfdebug.fix(core, c)) for c in todo]
    unverified = 0
    for (case_id, out), case in zip(outcomes, todo, strict=False):
        print(out.line or f"  {case_id}: {out.state}: {out.detail}")
        if proof_evaluator and out.state == "fixed":   # SR-396 EX-5: chosen at launch
            from iaso.evaluate import proofcheck

            try:
                why = proofcheck.check_fix(core.root, case, out.branch)
            except Exception as exc:  # noqa: BLE001 - a check's crash is not a verdict
                why = f"the evaluator's run failed: {type(exc).__name__}: {exc}"
            if why:
                text = f"not merged: the proof evaluator did not verify the fix: {why}"
                print(f"  {case_id}: {text}")
                _update(core.root, [case_id], branch="")   # not ready to land (DEC-470)
                report(core.root, case_id, text)
                unverified += 1
    return 0 if outcomes and not unverified and all(
        o.state in ("fixed", "closed") for _, o in outcomes) else 1


def on_branch(core: Any, work: Any, *, dry_run: bool = False) -> tuple[Any, str]:
    """SR-351 (DEC-323): ``work(core)`` -> result, made in iaso's own repository in a worktree
    on ``debug/repin`` (built from main's committed head, so uncommitted or untracked work in
    main is not seen), the edits committed there with the SR trailer and announced as ready to
    land (``lines``); the checkout is left unchanged. The branch starts over from main's head
    each pass (the links are re-derived, so an unlanded earlier commit is replaced, and kept
    when this pass changes nothing). Elsewhere, ``work(core)`` runs in place. ``(result,
    error)``: error says why the commit failed (the edits are then dropped)."""
    from iaso import selfdebug
    from iaso.api import open_core

    root = Path(core.root)
    if dry_run or not (root / ".git").is_dir() or not selfdebug._own(root):
        return work(core), ""
    wt = prev = result = None
    try:
        wt, branch = selfdebug._worktree(root, "repin")
        prev = selfdebug._git(wt, "rev-parse", "HEAD").strip()
        head = selfdebug._git(root, "rev-parse", "HEAD").strip()
        selfdebug.keep(wt)
        selfdebug._git(wt, "reset", "-q", "--hard", head)
        wt_core = open_core(wt)
        result = work(wt_core)
        selfdebug._git(wt, "add", "-u")
        changed = selfdebug._git(wt, "diff", "--cached", "--name-only").split()
        if not changed:
            selfdebug._git(wt, "reset", "-q", "--hard", prev)
            return result, ""
        names = sorted({Path(f).stem for f in changed})
        linked = {link.target.record for n in names if n in wt_core.index()
                  for link in wt_core.index()[n].links if link.target.record}
        srs = sorted({n for n in (*names, *linked) if n.startswith("SR-")})
        sr_line = f"SR: {', '.join(srs)}\n\n" if srs else ""
        text = (f"Repin the stale links of {', '.join(names)}\n\n{sr_line}"
                "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>\n")
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False,
                                         encoding="utf-8") as f:
            f.write(text)
        try:
            selfdebug._git(wt, "commit", "-q", "-F", f.name)
        finally:
            Path(f.name).unlink(missing_ok=True)
    except Exception as exc:  # noqa: BLE001 - the case is reported open with the reason
        if wt is not None:
            with contextlib.suppress(Exception):    # what cannot be kept is not taken out either
                selfdebug.keep(wt)
                selfdebug._git(wt, "reset", "-q", "--hard", *([prev] if prev else []))
        why = str(getattr(exc, "stderr", None) or exc).strip()
        return result, f"the repin pass failed: {why}"
    for row in all_cases(root):   # one announcement: an unlanded earlier pass is replaced
        if row.get("kind") == "repin" and not row.get("landed"):
            _case_path(root, row["id"]).unlink(missing_ok=True)
    sha = selfdebug._git(wt, "rev-parse", "--short", "HEAD").strip()
    path = _case_path(root, f"repin-{sha}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"id": f"repin-{sha}", "kind": "repin", "target": branch,
                                "detail": f"repinned {', '.join(names)}", "state": "resolved",
                                "branch": branch, "reviewed": ""}, indent=1), encoding="utf-8")
    return result, ""


def _pass(core: Any, selectors: list[str], dry_run: bool) -> list[dict[str, str]]:
    found, error = on_branch(core, lambda c: cases(c, selectors, dry_run=dry_run),
                             dry_run=dry_run)
    if error and found is None:
        return [{"id": "repin", "state": "open", "what": error}]
    if error:
        found = [{**c, "state": "open", "what": error} if c["state"] == "resolved" else c
                 for c in found]
    return found


def run(command: str, argv: list[str]) -> int:
    import argparse

    from iaso.api import open_core
    from iaso.cliutil import add_common, emit, resolve_root

    parser = argparse.ArgumentParser(
        prog=f"iaso {command}",
        description="List the debug cases and count them open and resolved, running nothing. "
                    "iaso debug run [<ID>...] reruns the cases once (stale links through "
                    "tests and the meaning cascade) and says what each did and what it still "
                    "needs. Never confirms.",
        epilog="also: iaso debug next lists every unfinished case in order, with its next step, "
               "who acts and since when; iaso debug land <case id> lands a reviewed fix when every "
               "check is green and no requirement changed, or says what holds it; iaso debug "
               "backlog checks every older case on today's main and shows its new state; "
               "iaso debug fix [<case id>...] runs the self-debug workflow on open cases; "
               "iaso debug usage totals the tokens of the model calls; iaso debug prune removes "
               "the unused work copies; iaso debug done <case id>... "
               "[--reason <words>] closes cases settled by hand (with a reason: stale or "
               "duplicate, never proven); iaso debug "
               "report <words> opens a case from a description")
    add_common(parser)
    parser.add_argument("selector", nargs="*", help="record IDs or link ids; default: all")
    parser.add_argument("--apply", action="store_true",
                        help="iaso debug backlog: do what the pass showed (without it, the pass "
                             "only shows each old case's new state and why)")
    parser.add_argument("--dry-run", action="store_true",
                        help="iaso debug run: ask the models only: no tests, no repin, "
                             "no owner question")
    parser.add_argument("--reason", default="",
                        help="iaso debug done --reason <words>: close stale or duplicate cases "
                             "with that reason, never counted as proven")
    parser.add_argument("--proof-evaluator", action="store_true",
                        help="iaso debug fix: the owner picked the independent evaluator for "
                             "this run's fixes at launch")
    parser.add_argument("--worktree", help="iaso debug verify: the work copy holding the fix")
    parser.add_argument("--test", help="iaso debug verify: the test that fails without the fix")
    parser.add_argument("--owner", action="store_true",
                        help="iaso debug report: the words are the owner's own (SR-507)")
    args = parser.parse_intermixed_args(argv)   # `report --owner <words>` (SR-507)
    core = open_core(resolve_root(args.root))
    if args.selector[:1] == ["verify"]:
        return _verify(core, args.selector[1:], args.worktree, args.test)
    if args.selector[:1] == ["done"]:
        return _done(core.root, args.selector[1:], args.reason.strip())
    if args.selector == ["next"]:
        return _next(core.root, args.as_json)
    if args.selector == ["backlog"]:
        from iaso import backlog

        return backlog.apply(core) if args.apply else backlog.show(core)
    if args.selector[:1] == ["land"] and len(args.selector) == 2:
        from iaso import caseflow, stale

        ok, said = caseflow.land(core.root, args.selector[1], stale.current_session(core.root))
        print(f"iaso: debug: {said}")
        return 0 if ok else 1
    if args.selector[:1] == ["prune"]:
        return _prune(core.root)
    if args.selector[:1] == ["usage"]:
        from iaso import usage

        print("\n".join(usage.totals(core.root)) or "iaso: debug: no model call recorded yet")
        return 0
    if args.selector[:1] == ["fix"]:
        return _fix(core, args.selector[1:], args.proof_evaluator)
    if args.selector[:1] == ["report"]:
        words = " ".join(args.selector[1:]).strip()
        if not words:
            print("usage: iaso debug report <what is wrong, in words>", file=sys.stderr)
            return 2
        from iaso import selfdebug, stale

        # SR-357: a known issue's symptom is that issue; SR-507: who filed it
        case_id = flag(core.root, words, by="owner" if args.owner else "agent")
        said = [text for key, text in lines(core.root, stale.current_session(core.root))
                if f"{key}:".partition(":")[2].startswith(f"{case_id}:")]
        if said:
            print("\n".join(said))
        elif (why := selfdebug.applies(core)) is None:
            print(f"iaso: debug: case {case_id} opened; the fix runs in the background")
        else:   # issue #4: no fix can run here, so the case ends with its report at once
            row = next((c for c in all_cases(core.root) if c["id"] == case_id), None)
            if row and not row.get("report"):
                selfdebug.report_elsewhere(core, row)
            issue = next((c.get("issue") for c in all_cases(core.root)
                          if c["id"] == case_id), None)
            print(f"iaso: debug: case {case_id} opened; no fix runs here ({why}): "
                  + (f"its defect report is filed as {issue}" if issue
                     else selfdebug.route(core)))
        return 0
    if not args.selector and not args.dry_run:
        return _list(core.root, args.as_json)
    if args.selector[:1] == ["run"]:   # SR-519: the rerun pass is iaso debug run
        args.selector = args.selector[1:]
    found = _pass(core, args.selector, args.dry_run)
    if not args.selector:
        found += _store_cases(core.root, found, args.dry_run)
        if not args.dry_run:
            _elsewhere(core, {c["case"] for c in found if c["state"] == "open"})
    resolved = sum(c["state"] != "open" for c in found)
    if args.as_json:
        emit({"cases": found, "resolved": resolved}, True)
    else:
        print(LINE.format(n=len(found), resolved=resolved, open=len(found) - resolved))
        for c in found:
            by = f" (filed by {c['filed_by']})" if c.get("filed_by") else ""
            print(f"  {c['case']}: {c['state']}: {c['what']}{by}")
    return 1 if resolved < len(found) else 0


if __name__ == "__main__":
    sys.exit(run("debug", sys.argv[1:]))
