"""The independent evaluator on the owner's cloud machine (the owner, 2026-12-28): iaso sends the
exact commit, starts the evaluator there and reads its answer back over a connection it opens
itself, so nobody carries a verdict by hand. The machine is the one the owner named, once, in their
own terminal (``iaso config runner WHERE:FOLDER``); what is asked and which commit is kept on this
computer beside the owner's word, never in the work copy. An answer counts only for the commit
that was sent, iaso's own saved results aside. In iaso's own repository the evaluator there runs
the iaso of that commit, which must hold the main branch (the owner, 2026-12-31); elsewhere the
installed one. The limit the owner accepted: a script made on purpose could fake an answer on that
machine, as it already could on this computer."""

from __future__ import annotations

import io
import json
import re
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import time
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

# an ssh name, or a Google Cloud machine, which has a new address at each start
RUNNER = re.compile(r"(?:gcloud:([a-z0-9-]+)/([a-z0-9-]+)/([a-z0-9-]+)|([A-Za-z0-9][\w.@-]*))"
                    r":([\w.~/-]+)")
START_S, FETCH_S = 600, 120
UP_TRIES, UP_WAIT_S = 20, 6.0     # a machine just switched on takes no login for a while
NO_RUNNER = ("the owner has not named a cloud machine: they do it once, in their own terminal, "
             "with iaso config runner WHERE:FOLDER (WHERE is an ssh name or "
             "gcloud:MACHINE/ZONE/PROJECT, FOLDER the clone of this project there)")
# On the machine: git, uv, the agent's command, and the clone. The keys the evaluator needs are
# read there from ~/.iaso-secrets.env, when the owner keeps them in it; iaso sends none.
# A damaged download cache there fails every setup: the second try, and what follows, goes without.
SCRIPT = """D=$(cd "$(dirname "$0")" && pwd)
echo $$ > "$D/pid"
export PATH="$HOME/.local/bin:$PATH" GIT_PAGER=cat
if [ -f ~/.iaso-secrets.env ]; then set -a; . ~/.iaso-secrets.env; set +a; fi
cd {folder} && {{ git fetch -q origin || true; }} && git fetch -q "$D/code.bundle" HEAD \\
  && git worktree add -q --detach "$D/tree" {commit} && cd "$D/tree" \\
  && {{ [ ! -f uv.lock ] || uv sync -q --frozen --all-groups \\
       || {{ export UV_NO_CACHE=1; uv sync -q --frozen --all-groups; }}; }} \\
  && export PATH="$D/tree/.venv/bin:$PATH" \\
  && {iaso} evaluate remote "$D/job.json" "$D/result.json"
cd {folder} && git worktree remove --force "$D/tree"
touch "$D/done"
find ~/.iaso-cloud -mindepth 1 -maxdepth 1 -mtime +7 -exec rm -rf {{}} +
"""


def _store(root: Path | str) -> Path:
    from iaso.paths import IasoPaths

    store = IasoPaths(Path(root)).owner_store()
    if store is None:
        raise ValueError("the cloud evaluator needs a git repository")
    return store


def runner(root: Path | str) -> str:
    try:
        said = json.loads((_store(root) / "runner.json").read_text(encoding="utf-8"))["runner"]
    except (OSError, ValueError, KeyError, TypeError):
        return ""
    return said if isinstance(said, str) and RUNNER.fullmatch(said) else ""


def set_runner(root: Path | str, value: str) -> None:
    """The owner's, in their own terminal. Kept on this computer: the name of a machine is
    nothing to commit."""
    from iaso.approvals import require_owner
    from iaso.understand.files import write_json_atomic

    if not RUNNER.fullmatch(value):
        raise ValueError("a cloud machine is WHERE:FOLDER: an ssh name or "
                         "gcloud:MACHINE/ZONE/PROJECT, and the clone of this project there")
    require_owner("config runner", f"let iaso check proofs on {value} and save the results?")
    write_json_atomic(_store(root) / "runner.json", {"runner": value})


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if done.returncode:
        raise ValueError(f"git {args[0]}: {done.stderr.strip()[:200]}")
    return done.stdout.strip()


def _folder(where: str) -> str:
    found = RUNNER.fullmatch(where)
    return found.group(5) if found else ""


def _ssh(where: str, command: str, limit: float, data: bytes = b"") -> bytes:
    """Run ``command`` there. A Google Cloud machine that is off is switched on first; it is
    left to switch itself off."""
    found = RUNNER.fullmatch(where)
    assert found
    machine, zone, project, host = found.group(1, 2, 3, 4)

    def run(argv: list[str], data: bytes = b"") -> subprocess.CompletedProcess[bytes]:
        try:
            # on Windows gcloud is a .cmd: only its full path starts it, and a " in the command
            # would end the argument there
            return subprocess.run([shutil.which(argv[0]) or argv[0], *argv[1:]], input=data,
                                  capture_output=True, timeout=limit)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError(f"{machine or host} could not be reached: "
                             f"{type(exc).__name__}") from None

    if machine:
        at = [machine, "--project", project, "--zone", zone, "--quiet"]
        login = ["gcloud", "compute", "ssh", *at, "--command"]
        done = run(["gcloud", "compute", "instances", "start", *at])
        for attempt in range(UP_TRIES if not done.returncode else 0):
            if attempt:
                time.sleep(UP_WAIT_S)
            done = run([*login, "true"])
            if not done.returncode:
                break
    else:
        login = ["ssh", "-o", "BatchMode=yes", host]
        done = None
    if done is None or not done.returncode:
        done = run([*login, command], data)
    if done.returncode:
        raise ValueError(f"{machine or host} could not be reached, or refused: "
                         f"{done.stderr.decode('utf-8', 'replace').strip()[-300:]}")
    return done.stdout


def _installed_iaso(root: Path) -> tuple[str, bytes]:
    """The installed plugin's iaso, as its wheel, for a project that is not iaso itself."""
    from iaso import build

    plugin = build._plugin(root)
    for wheel in sorted((Path(plugin) / "vendor").glob("iaso-*.whl")) if plugin else []:
        return wheel.name, wheel.read_bytes()
    raise ValueError("no iaso to send: the plugin is not installed here")


def _holds_main(root: Path) -> None:
    """Refuse a branch that lacks the main branch: its verdict would be on what never lands."""
    from iaso.boundary.premerge import default_branch_of

    main = default_branch_of(root)
    found = subprocess.run(["git", "merge-base", "--is-ancestor", main, "HEAD"], cwd=root,
                           capture_output=True)
    if found.returncode == 1:       # 128: there is no such branch here
        raise ValueError(f"this branch does not hold the newest {main}; merge {main} into it, "
                         "then evaluate")


def start(core: Any, ids: list[str], *, model: str | None = None,
          minutes: int | None = None) -> list[str]:
    """Send HEAD and what to check, and let the evaluator run there; nothing waits here."""
    from iaso import selfdebug
    from iaso.evaluate import proofcheck
    from iaso.understand.files import write_json_atomic

    root = Path(core.root)
    where = runner(root)
    if not where:
        raise ValueError(NO_RUNNER)
    if _git(root, "status", "--porcelain", "--untracked-files=no"):
        raise ValueError("this work copy has uncommitted changes; commit them, then evaluate")
    _holds_main(root)
    groups = proofcheck.grouped(core, ids)
    commit, run = _git(root, "rev-parse", "HEAD"), f"{time.strftime('%Y%m%dT%H%M%S')}-" \
        f"{uuid.uuid4().hex[:8]}"
    job = {"run": run, "commit": commit, "model": model, "evaluations": [
        {"name": n, "subject": text, "minutes": minutes or 30 * len(members)}
        for n, (text, members) in groups.items()]}
    own = selfdebug._own(root)
    script = SCRIPT.format(folder=_quoted(_folder(where)), commit=commit,
                           iaso="python -m iaso" if own else 'uvx --from "$D"/iaso-*.whl iaso')
    with tempfile.TemporaryDirectory(prefix="iaso-") as scratch:
        bundle = Path(scratch) / "code.bundle"
        known = [f"^{sha}" for sha in _git(root, "rev-parse", "--remotes=origin").split()]
        if f"^{commit}" in known:     # git makes no empty bundle: this commit, not all history
            known = [f"^{sha}" for sha in _git(root, "rev-parse", f"{commit}^@").split()]
        _git(root, "bundle", "create", "-q", str(bundle), "HEAD", *known)
        packed = io.BytesIO()
        with tarfile.open(fileobj=packed, mode="w") as tar:
            for name, data in (("code.bundle", bundle.read_bytes()),
                               *([] if own else [_installed_iaso(root)]),
                               ("job.json", json.dumps(job).encode()),
                               ("run.sh", script.encode())):
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(data), 0o600
                tar.addfile(info, io.BytesIO(data))
    for path, old in _jobs(root):       # a lost run is over once its requirements go again
        if old.get("lost") and {r.id for _, m in groups.values() for r in m} & {*old["given"]}:
            path.unlink()
    _ssh(where, f"umask 077; D=~/.iaso-cloud/{run}; mkdir -p $D && tar xf - -C $D && "
                "(nohup sh $D/run.sh > $D/log 2>&1 < /dev/null &)", START_S, packed.getvalue())
    write_json_atomic(_store(root) / "cloud" / f"{run}.json", {
        **job, "where": where, "root": str(root.resolve()),
        "branch": _git(root, "rev-parse", "--abbrev-ref", "HEAD"),
        "given": {r.id: r.hash for _, members in groups.values() for r in members},
        "members": {n: [r.id for r in members] for n, (_, members) in groups.items()}})
    return [f"iaso: the evaluator checks {', '.join(r.id for _, m in groups.values() for r in m)} "
            f"at {commit[:9]} on the owner's cloud machine; iaso evaluate fetch saves its answer "
            "once it is there. Commit nothing on this branch before that"]


def _quoted(folder: str) -> str:
    """A path for the shell there, with its ``~`` left to that shell."""
    return "~/" + shlex.quote(folder[2:]) if folder.startswith("~/") else shlex.quote(folder)


def _jobs(root: Path) -> list[tuple[Path, dict[str, Any]]]:
    here = str(root.resolve())
    found = []
    for path in sorted((_store(root) / "cloud").glob("*.json")):
        try:
            job = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(job, dict) and job.get("root") == here:
            found.append((path, job))
    return found


def _moved(root: Path, job: Mapping[str, Any]) -> bool:
    """Whether this checkout is anything else than what was sent, iaso's own results aside."""
    from iaso import ownresults

    return (_git(root, "rev-parse", "--abbrev-ref", "HEAD") != job["branch"]
            or bool(_git(root, "status", "--porcelain", "--untracked-files=no", "--", ".",
                         ":!.iaso"))       # a verdict counts only for the words it was given
            or not ownresults.only_added(root, str(job["commit"])))


def _answers(job: Mapping[str, Any], raw: bytes) -> list[Any] | None:
    """The verdicts of ``job``, each for what was asked; None when the text is anything else."""
    from iaso.evaluate import fault
    from iaso.evaluate.proofcheck import VERDICTS, Verdict, texts

    try:
        said = json.loads(raw)
        if said["run"] != job["run"] or said["commit"] != job["commit"]:
            return None
        rows = {str(v["name"]): v for v in said["verdicts"]}
        if set(rows) != set(job["members"]) or len(rows) != len(said["verdicts"]):
            return None
        out = []
        for name, v in rows.items():
            if v["verdict"] not in VERDICTS or not str(v["summary"]).strip():
                return None
            out.append(Verdict(name, v["verdict"], str(v["summary"]), Path(),
                               *(kind(v[key]) for key, kind in (
                                   ("checked", str), ("limit", bool), ("check", str),
                                   ("expect", str), ("failure", str))),
                               # a machine with an older iaso names no fault
                               fault.complete(v.get("fault")), texts(v.get("remarks"))))
        return out
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def fetch(core: Any) -> tuple[list[dict[str, Any]], list[str], bool]:
    """Read and record every answer this work copy waits for: the rows recorded, what else to
    say, and whether one is still being worked on. It takes no name and no file."""
    from iaso.evaluate import proofcheck
    from iaso.understand.files import write_json_atomic

    root = Path(core.root)
    rows: list[dict[str, Any]] = []
    said: list[str] = []
    waiting = False
    jobs = [(path, job) for path, job in _jobs(root) if not job.get("lost")]
    for path, job in jobs:
        asked, folder = ", ".join(job["given"]), f"~/.iaso-cloud/{job['run']}"
        if job["where"] != runner(root):
            path.unlink()
            said.append(f"iaso: {asked}: the owner named another cloud machine since; start the "
                        "evaluator again")
            continue
        raw = _ssh(job["where"], f"cd {folder} && if [ -e done ] && [ -s result.json ]; then "
                   "echo done; cat result.json; elif [ -e done ]; then echo failed; "
                   "tail -c 600 log; elif ps -ww -p $(cat pid) -o args= | "    # no quotes: see run
                   f"grep -q {job['run']}; then echo running; else echo failed; "
                   "echo the machine went off before the evaluator was done; fi", FETCH_S)
        state, _, rest = raw.partition(b"\n")
        if state == b"running":
            waiting = True
            said.append(f"iaso: {asked}: the evaluator is still at work on the cloud machine")
            continue
        path.unlink()
        verdicts = _answers(job, rest) if state == b"done" else None
        if verdicts is None:
            why = rest.decode("utf-8", "replace").strip()[-400:] if state == b"failed" \
                else "its answer is not one to what was asked"
            write_json_atomic(path, {**job, "lost": why})   # SR-719: said until it is run again
            said.append(f"iaso: {asked}: nothing saved, the evaluator's run on the cloud machine "
                        f"gave no verdict: {why}")
        elif _moved(root, job):
            said.append(f"iaso: {asked}: nothing saved, this branch changed since "
                        f"{str(job['commit'])[:9]} was sent; start the evaluator again")
        else:
            rows += proofcheck.record(core, job["members"], job["given"], verdicts,
                                      model=job["model"])
    if not jobs:
        said.append("iaso: no evaluator was started on the cloud machine from here")
    return rows, said, waiting


def remote(job_file: Path, result_file: Path) -> int:
    """On the machine, in the tree that was sent: run the evaluators and leave their answer."""
    from concurrent.futures import ThreadPoolExecutor

    from iaso.evaluate import proofcheck
    from iaso.understand.files import write_json_atomic

    job, tree = json.loads(job_file.read_text(encoding="utf-8")), Path.cwd()

    def one(e: Mapping[str, Any]) -> dict[str, Any]:
        v = proofcheck.guarded(proofcheck.evaluate, tree, e["name"], e["subject"],
                               model=job["model"], minutes=e["minutes"])
        return {"name": v.name, "verdict": v.verdict, "summary": v.summary, "checked": v.checked,
                "limit": v.limit, "check": v.check, "expect": v.expect, "failure": v.failure,
                "fault": v.fault, "remarks": list(v.remarks)}

    with ThreadPoolExecutor(max_workers=len(job["evaluations"]) or 1) as pool:
        verdicts = list(pool.map(one, job["evaluations"]))
    write_json_atomic(result_file, {"run": job["run"], "commit": _git(tree, "rev-parse", "HEAD"),
                                    "verdicts": verdicts})
    return 0
