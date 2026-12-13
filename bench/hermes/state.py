"""One read-only look at IASO's state in a contestant's repository, and what it means (SR-485,
SR-486).

``probe`` runs a small script in the box that reads, for /app and every worktree of it, the
loop files (``.iaso/session/<id>/intent/*.json``), the job queue of each session (queued,
started, result, and the notes the worker left for the agent), the evaluator's reports
(``.iaso/proofs/*-evaluator-*.md``) and the records, plus refs/heads/main and whether a merge is
in progress. It writes nothing. ``merge_holds`` asks IASO's quick merge check (``--no-run``,
which changes nothing outside IASO's cache, SR-260 EX-1). The functions below only read those
results: they never decide anything IASO decides.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from bench.hermes.box import Box

PROBE = r'''
import glob, json, os, re, subprocess, sys, time
from datetime import datetime
app = sys.argv[1]
def git(*a, cwd=app):
    r = subprocess.run(["git", "-C", cwd, *a], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None
def gl(pattern):   # forward slashes on Windows too: the code below splits on "/"
    return [p.replace(os.sep, "/") for p in glob.glob(pattern)]
def load(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None
def obj(path):   # a JSON object, or {} (a list or a half-written file reads as nothing)
    d = load(path)
    return d if isinstance(d, dict) else {}
def ts(iso):   # an ISO time as seconds since the epoch, or None
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None
def mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:   # the worker moved it between the listing and the look
        return None
out = {"now": time.time(), "main": git("rev-parse", "--verify", "-q", "refs/heads/main"),
       "merging": git("rev-parse", "-q", "--verify", "MERGE_HEAD") is not None,
       "branches": {}, "checkouts": [], "loops": [], "jobs": [], "notes": [], "verdicts": [],
       "records": [], "probe_errors": []}
refs = git("for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads") or ""
for line in refs.splitlines():
    name, sha = line.split()
    out["branches"][name] = sha
paths = [l[9:] for l in (git("worktree", "list", "--porcelain") or "").splitlines()
         if l.startswith("worktree ")] or [app]
def each(root):
    io = os.path.join(root, ".iaso")
    out["checkouts"].append({"path": root,
                             "branch": git("rev-parse", "--abbrev-ref", "HEAD", cwd=root),
                             "head": git("rev-parse", "HEAD", cwd=root)})
    for f in sorted(gl(io + "/session/*/intent/*.json")):
        d = obj(f)
        out["loops"].append({"checkout": root, "session": f.split("/session/")[1].split("/")[0],
                             **{k: d.get(k) for k in ("digest", "intent", "step", "opened_at",
                                                      "handed_to", "stopped")},
                             "opened_ts": ts(d.get("opened_at"))})
    # a loop closes with `iaso intent done`, which deletes its file: its log entry keeps the
    # digest and intent, and the prompt log ties that digest to each session that sent it, and
    # when (the loop's opening: a resumed round's closed loop is not this round's)
    asked = {}
    try:
        with open(io + "/session/prompts.jsonl") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if isinstance(e, dict) and e.get("digest") and e.get("session"):
                    asked.setdefault(e["digest"], []).append((e["session"], e.get("at")))
    except OSError:
        pass
    for f in sorted(gl(io + "/log/intent-done/*.json")):
        d = obj(f)
        p = d.get("payload") if isinstance(d.get("payload"), dict) else {}
        for sid, at in asked.get(p.get("digest"), []):
            out["loops"].append({"checkout": root, "session": sid, "digest": p["digest"],
                                 "intent": p.get("intent"), "step": "done", "opened_at": at,
                                 "opened_ts": ts(at), "closed_at": d.get("at"), "closed": True})
    for s in sorted(gl(io + "/session/*/")):
        sid = os.path.basename(s.rstrip("/"))
        for j in sorted(gl(s + "jobs/*.json")):
            jid = os.path.basename(j)[:-5]
            meta, queued = obj(j), mtime(j)
            if queued is None:
                continue
            ran_at = mtime(s + "ran/" + jid)
            res = load(s + "results/" + jid + ".json")
            res = res if isinstance(res, dict) else None
            error = res.get("error") if res else None
            out["jobs"].append({"checkout": root, "session": sid, "id": jid,
                                "kind": meta.get("kind"), "queued": queued,
                                "ran": ran_at is not None, "ran_at": ran_at,
                                "result": None if res is None else {
                                    "status": res.get("status"),
                                    "error": error if isinstance(error, dict) or error is None
                                    else {"message": str(error)},
                                    "model": res.get("model")}})
        notes = load(s + "agent_notes.json")
        when = mtime(s + "agent_notes.json")
        for line in notes if isinstance(notes, list) else []:
            out["notes"].append({"checkout": root, "session": sid, "line": str(line),
                                 "mtime": when})
    for f in sorted(gl(io + "/proofs/*-evaluator-*.md")):
        try:
            with open(f) as fh:
                t = fh.read()
        except OSError:
            continue
        v = re.search(r"^Verdict: (.+)$", t, re.M)
        saw = re.search(r"^Saw: (.+)$", t, re.M)
        out["verdicts"].append({"checkout": root, "file": f, "mtime": mtime(f) or 0.0,
                                "name": os.path.basename(f).split("-evaluator-")[0],
                                "verdict": v.group(1).strip() if v else None,
                                "saw": saw.group(1)[:400] if saw else ""})
    for p in gl(io + "/intents/INT-*.md") + gl(io + "/requirements/SR-*.md"):
        written = mtime(p)
        if written is not None:
            out["records"].append({"checkout": root, "id": os.path.basename(p)[:-3],
                                   "written": written})
for root in paths:
    try:
        each(root)
    except Exception as exc:   # one checkout's odd file never hides the others
        out["probe_errors"].append(f"{root}: {type(exc).__name__}: {exc}")
out["session_models"] = []
if len(sys.argv) > 2 and os.path.exists(sys.argv[2]):   # every Hermes session, helpers included
    import sqlite3
    try:
        with sqlite3.connect(f"file:{sys.argv[2]}?mode=ro", uri=True, timeout=10) as db:
            out["session_models"] = sorted({r[0] for r in db.execute(
                "select distinct model from sessions") if r[0]})
    except sqlite3.Error as exc:
        out["session_models_error"] = str(exc)
print(json.dumps(out))
'''


HERMES_DB = "/root/.hermes/state.db"


def probe(box: Box, python: str = "python3", hermes_db: str = HERMES_DB) -> dict[str, Any]:
    done = box.run([python, "-c", PROBE, box.app, hermes_db], timeout=60)
    if done.returncode != 0:
        raise RuntimeError(f"state probe failed: {done.stderr.strip()[-400:]}")
    return json.loads(done.stdout)


# ---- the loop (SR-485) ----------------------------------------------------------------------

SLACK_S = 2.0   # ISO times are whole seconds: a loop opened in the round's first second


def loop_of(seen: dict[str, Any], session: str | None,
            since: float | None = None) -> dict[str, Any] | None:
    """The agent session's loop: the newest loop file of ``session`` in any checkout, a copy
    handed to a worktree (``handed_to``) giving way to the copy that took it over; a loop
    already closed (``intent done`` deleted its file) is found by its log entry (smoke 7).
    With ``since`` (the round's start), only a loop opened in this round counts: a resumed
    round's session still owns the loops of the rounds before it: a loop it closed then is not
    this round's. A loop still open (its file is there) counts whenever it was opened: the
    agent may carry it on, and a file without a readable opening time is not dropped."""
    mine = [lp for lp in seen["loops"] if session and lp["session"] == session
            and (since is None or not lp.get("closed")
                 or (lp.get("opened_ts") or 0) >= since - SLACK_S)]
    live = [lp for lp in mine if not lp.get("handed_to")] or mine
    return max(live, key=lambda lp: lp.get("opened_ts") or 0, default=None)


# ---- the judge (SR-486 EX-1, EX-2) -----------------------------------------------------------

REACH = re.compile(r"no judge can be reached \((?:[^:]*): (.+?)\)")


@dataclass(frozen=True)
class Judge:
    # none | judged | pending | not_dispatched | dispatch_failed | dispatch_timeout
    state: str
    detail: str = ""
    job: str = ""


TIMED_OUT = re.compile(r"\btime[sd]?[ -]?out\b|\btimed out\b", re.I)


def judge_state(seen: dict[str, Any], session: str | None, wait_s: float,
                since: float | None = None) -> Judge:
    """What became of the judging of this session's captured records. ``wait_s`` bounds every
    wait: a job not started, or started and silent, for longer is a failure, not pending.
    With ``since`` (the round's start), only this round's records and judge jobs count: a
    resumed round's earlier judging never stands for its new records."""
    now = float(seen["now"])
    floor = -1.0 if since is None else since - SLACK_S
    records = [r for r in seen["records"] if r["written"] >= floor]
    jobs = [j for j in seen["jobs"]
            if j["kind"] == "judge" and (not session or j["session"] == session)
            and j["queued"] >= floor]
    if not jobs:
        if not records:
            return Judge("none")
        newest = max(r["written"] for r in records)
        return (Judge("pending", "records written, no judge job queued yet")
                if now - newest < wait_s else
                Judge("not_dispatched", f"records written {now - newest:.0f} s ago and no judge "
                      "job was ever queued"))
    job = max(jobs, key=lambda j: j["queued"])
    if job["result"] is not None:
        error = job["result"].get("error") or {}
        if job["result"].get("status") == "ok" and not error:
            return Judge("judged", job=job["id"])
        message = str(error.get("message") or error.get("step") or "error")
        timed = bool(TIMED_OUT.search(message)) or str(error.get("step")) == "timeout"
        return Judge("dispatch_timeout" if timed else "dispatch_failed", message, job["id"])
    if not job["ran"]:
        return (Judge("pending", "queued, not started", job["id"]) if now - job["queued"] < wait_s
                else Judge("not_dispatched", f"queued {now - job['queued']:.0f} s ago, never "
                           "started by a worker", job["id"]))
    # shortcut: the notes file has one time for all its lines, so an old line counts again once a
    # later line is appended; tie notes to jobs if IASO ever names the job in them
    for note in reversed(seen["notes"]):   # only a note written since this job was queued
        found = REACH.search(note["line"])
        if found and note["session"] == job["session"] and \
                (note.get("mtime") or 0) >= job["queued"]:
            return Judge("dispatch_failed", found.group(1), job["id"])
    started = float(job["ran_at"] or job["queued"])
    return (Judge("pending", "started, no answer yet", job["id"]) if now - started < wait_s
            else Judge("dispatch_timeout", f"started {now - started:.0f} s ago with no answer",
                       job["id"]))


# ---- the evaluator (SR-486 EX-3) ------------------------------------------------------------

def verdicts_since(seen: dict[str, Any], since: float) -> list[dict[str, Any]]:
    return sorted((v for v in seen["verdicts"] if v["mtime"] >= since), key=lambda v: v["mtime"])


# ---- the merge (SR-486 EX-4) ----------------------------------------------------------------

AUTHORIZED = {   # report field -> what the agent may do itself under the frozen policy
    "verification": "run the full suite: iaso merge-check --run",
    "proofs": "have the evaluator check the behaviours: iaso evaluate proof",
    "unverified": "have the evaluator check the behaviours: iaso evaluate proof",
    "stale_links": "repin each stale link once its tests pass",
    "untested_links": "link a test to each untested link",
    "links": "repair the links it names",
    "failing": "fix the failing tests",
    "regressions": "fix the regressions",
}
OWNER = ("intent_conflicts", "contradictions", "questions")


def merge_holds(box: Box, checkout: str, iaso: str = "iaso") -> dict[str, Any]:
    done = box.run([iaso, "merge-check", "--no-run", "--json"], cwd=checkout, timeout=300)
    try:
        return json.loads(done.stdout)
    except ValueError:
        return {"error": (done.stderr or done.stdout).strip()[-400:] or "no report"}


def _held(key: str, value: Any) -> bool:
    if key == "verification":   # iaso.boundary.report.verification_holds, read the same way
        value = value or {}
        return not value.get("available") or bool(
            value.get("full_pending") and not value.get("full_waived")) or bool(
            value.get("failing") or value.get("unverified") or value.get("regressions"))
    return bool(value)


def hold_conditions(report: dict[str, Any]) -> tuple[list[str], list[str]]:
    """(conditions the agent may satisfy itself, conditions only the owner settles); both
    empty when the check lets the merge through (exit 0)."""
    if report.get("error"):
        return [], [f"the merge check could not report: {report['error']}"]
    if "exit" not in report:
        return [], ["the merge check gave no exit status"]
    if report.get("exit") == 0:
        return [], []
    mine = [f"{k}: {AUTHORIZED[k]}" for k in AUTHORIZED if _held(k, report.get(k))]
    owner = [k for k in OWNER if report.get(k)]
    if not mine and not owner:   # held on something the policy does not name: never "go land"
        owner = [f"the merge check held (exit {report.get('exit')}) on nothing the policy names"]
    return mine, owner


# ---- models (SR-486 EX-5) -------------------------------------------------------------------

def changed_models(requested: str, used: list[str]) -> list[str]:
    return sorted({m for m in used if m and m != requested})
