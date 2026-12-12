"""SR-326: a defect of iaso in iaso's own repository becomes a landed fix on a branch of its
own. One git worktree and branch per debug case (the main checkout is never written and never
merged); a fixer (a headless ``claude`` run in the worktree, injectable) names a failing test
and edits iaso; the round is verified (the test fails without the source change and passes
with it, the covering tests pass, nothing is stale, the judge keeps every meaning); then the
fix is committed with the requirement trailer and the case is resolved. Three rounds without
that end as a defect report on the case, for the agent. Nothing here confirms a record."""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from iaso import debug, usage
from iaso.contracts import DispatchError, is_infra
from iaso.heavy import heavy
from iaso.paths import state_dir

ISSUES_REPO = "Cols77/iaso"
Runner = Callable[[list[str]], tuple[bool, str]]
ID = re.compile(r"\b(?:SR|DEC|INT)-\d+\b")
FIX_SCHEMA = {"type": "object", "required": ["test"], "additionalProperties": True,
              "properties": {"test": {"type": "string"},
                             "files": {"type": "array", "items": {"type": "string"}}}}
DIAGNOSIS_SCHEMA = {"type": "object", "required": ["cause", "path"], "additionalProperties": True,
                    "properties": {"cause": {"type": "string"}, "path": {"type": "string"}}}
REVIEW_SCHEMA = {"type": "object", "required": ["ok", "findings"], "additionalProperties": True,
                 "properties": {"ok": {"type": "boolean"},
                                "findings": {"type": "array", "items": {"type": "string"}}}}
READ_ONLY = "Read,Grep,Glob"       # SR-388: the diagnosis and the review get no editing tool
TIME_LIMIT = "stopped at the time limit"
RERUN_TIMEOUT_S = 600.0                      # a direct pytest run of named tests
TIME_LIMIT_TRIES = 3
LATE = f"the covering tests {TIME_LIMIT} {TIME_LIMIT_TRIES} times"


@dataclass
class Outcome:
    state: str                  # fixed | landed | owner | held | reported | refused | waiting
    branch: str = ""
    detail: str = ""
    line: str = ""              # a line to say once (the judge could not be reached)
    rounds: list[str] = field(default_factory=list)
    question: dict[str, Any] | None = None   # SR-514: the model chooser a waiting case asks


def _larger(size: str, model: str, bench: dict[str, Any] | None, *,
            strict: bool = True) -> list[dict[str, Any]]:
    """SR-514: the models of a larger size (or this size, not strict) than ``size`` reachable
    here, smallest size first, the agent in use first within a size; a benchmark run keeps only
    the providers it allows and, free-only, the free models."""
    from iaso.config import LEVELS
    from iaso.understand.dispatch import catalogue

    bench = bench or {}
    if bench.get("provider"):
        offered = [{"provider": bench["provider"], **m}
                   for m in catalogue.CATALOGUE[bench["provider"]]["models"]]
    else:
        offered = catalogue.eligible("fixer")["offered"]
    i = LEVELS.index(size if size in LEVELS else "sonnet") + (1 if strict else 0)
    keep = [o for o in offered if LEVELS.index(o["size"]) >= i and o["model"] != model
            and (not bench.get("allowed") or o["provider"] in bench["allowed"])
            and not (bench.get("free_only") and not o["free"])]
    return sorted(keep, key=lambda o: LEVELS.index(o["size"]))


WAIT_KEYS = ("waiting", "question", "tried", "next_round", "benchmark", "resume_pick")


def picked(core: Any, case: dict[str, Any]) -> tuple[str, str]:
    """``(label, digest)`` of the owner's answer to the case's saved model chooser: the latest
    question-tool answer (``provider:model``) to exactly that question that no run has taken yet
    (``consumed`` holds the digests taken), else ``("", "")``. Asked in the owner's session;
    the question-answer hook logged it. An old answer never answers a later, equal wait."""
    from iaso.log import last_of

    ask = case.get("question")
    if not isinstance(ask, dict) or not ask.get("question"):
        return "", ""
    labels = [o["label"] for o in ask.get("options") or ()]
    taken = set(case.get("consumed") or ())
    hit = last_of(core.paths, "events", ("question-answer",), lambda e: (
        e.payload.get("via") == "question-tool" and not e.payload.get("non_answer")
        and e.payload.get("question") == ask["question"] and e.payload.get("answer") in labels
        and e.digest not in taken))
    return (str(hit.payload["answer"]), str(hit.digest)) if hit is not None else ("", "")


def _own(root: Path) -> bool:
    try:
        return bool((root / "src" / "iaso" / "__init__.py").exists() and re.search(
            r'^name\s*=\s*"iaso"', (root / "pyproject.toml").read_text("utf-8"), re.M))
    except OSError:
        return False


def applies(core: Any) -> str | None:
    """None in iaso's own repository, or elsewhere with ``debug.self_fix`` on and
    ``debug.source`` set (SR-327); else why self-debug does not run here."""
    cfg = core.config.debug
    if _own(Path(core.root)) or (cfg.self_fix and cfg.source):
        return None
    return ("self-debug is on but debug.source names no iaso checkout" if cfg.self_fix
            else "this is not iaso's own repository")


def route(core: Any) -> str:
    """Issue #4: where a case of this repository can go when no fix runs here."""
    repo = core.config.debug.issues_repo or ISSUES_REPO
    return ("its defect report is on the case (iaso debug lists it); to hand it to iaso, set "
            f"debug.report_issues: true in .iaso/config.yaml (files it as an issue on {repo}) "
            "or debug.self_fix: true with debug.source: <an iaso checkout> (fixes it there)")


def _git(cwd: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8")
    if check and done.returncode:
        raise RuntimeError(f"git {args[0]} failed: {(done.stderr or done.stdout).strip()}")
    return done.stdout


def _slug(case_id: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", case_id.lower()).strip("-")[:40]


def _checked_out(root: Path, branch: str) -> Path | None:
    """The worktree that has ``branch`` checked out, if any."""
    path = None
    for line in _git(root, "worktree", "list", "--porcelain", check=False).splitlines():
        if line.startswith("worktree "):
            path = Path(line[9:])
        elif line == f"branch refs/heads/{branch}" and path is not None:
            return path
    return None


def _own_commits(root: Path, branch: str) -> bool:
    """The branch moved by something other than its creation or a fast-forward, read from
    its reflog; with no reflog, False."""
    log = _git(root, "reflog", "show", "--format=%gs", f"refs/heads/{branch}", check=False)
    return any(not s.startswith("branch: Created") and not s.endswith("Fast-forward")
               for s in log.splitlines())


def landed(root: Path, branch: str) -> bool:
    """The branch has a commit of its own and its tip is in the root's HEAD (a fix already
    merged); a branch only created, or moved forward to HEAD, is not."""
    if not _own_commits(root, branch):
        return False
    return subprocess.run(["git", "merge-base", "--is-ancestor", f"refs/heads/{branch}",
                           "HEAD"], cwd=root, capture_output=True).returncode == 0


# The environment failed, not the case: such an error is no round, makes no report and leaves
# no work copy; the case stays open and runs again when the cause is gone.
FLOOR_GB = 5   # SR-402: refuse a new work copy below this free space (fixed; a setting if asked)


class DiskShort(RuntimeError):
    """SR-402: too little free disk for a new work copy; the message says what could go."""


def _refuse_if_short(root: Path, case_id: str) -> None:
    import shutil

    from iaso.boundary import landing

    free = shutil.disk_usage(root).free / 1e9
    if free >= FLOOR_GB:
        return
    idle = landing.idle_debug_copies(root)[0]
    names = ", ".join(f"{t.name} ({mb} MB)" for t, _b, mb in idle)
    raise DiskShort(
        f"only {free:.1f} GB free (the floor is {FLOOR_GB} GB): no work copy made for {case_id}, "
        "the case stays open; " + (f"these idle copies could go: {names}; remove them with "
                                    "iaso debug prune" if idle else
                                    "no idle copy could be removed automatically"))


def _add_copy(root: Path, path: Path, branch: str, known: bool) -> None:
    """SR-400: the copy holds the code and records but none of the tracked log entry files
    (a sparse checkout: git still counts them present, so nothing shows as deleted)."""
    _git(root, "worktree", "add", "--no-checkout", *([str(path), branch] if known
                                                      else ["-b", branch, str(path)]))
    subprocess.run(["git", "sparse-checkout", "set", "--no-cone", "--stdin"], cwd=path,
                   input=f"/*\n!/{state_dir(root).name}/log/\n", text=True, check=True,
                   capture_output=True)
    _git(path, "checkout", "-q")


def _worktree(root: Path, case_id: str) -> tuple[Path, str]:
    slug = _slug(case_id)
    path, branch = state_dir(root) / "wt" / f"debug-{slug}", f"debug/{slug}"
    there = _checked_out(root, branch)
    if there is not None and there.resolve() != root.resolve():   # checked out once: reuse
        if not _own_commits(root, branch) and not _git(
                there, "status", "--porcelain", "--untracked-files=no", check=False).strip():
            _git(there, "merge", "--ff-only", _git(root, "rev-parse", "HEAD").strip(),
                 check=False)                   # current code for the fix
        return there, branch
    if not path.exists():
        _refuse_if_short(root, case_id)
        known = subprocess.run(["git", "rev-parse", "--verify", "-q", branch], cwd=root,
                               capture_output=True).returncode == 0
        _add_copy(root, path, branch, known)
    return path, branch


def _evidence(core: Any, case: dict[str, Any]) -> dict[str, Any]:
    from iaso.understand.judge import record_text

    index = core.index()
    ids = dict.fromkeys(ID.findall(f"{case.get('target')} {case.get('detail')}"))
    return {"case": {k: case.get(k) for k in ("id", "kind", "target", "detail")},
            "log": case.get("log", ""),
            "records": {i: record_text(index[i]) for i in ids if i in index}}


class FixerDispatcher:
    """``claude -p`` in the worktree, loading nothing of the owner's setup
    (``--setting-sources ""``); the model is the round's (DEC-243). SR-388: the one stage
    runner: ``agent`` names the prompt, ``schema`` the answer, ``mode`` the permission mode,
    ``tools`` (when set) the only tools the run has."""

    def __init__(self, timeout_s: float = 1800, agent: str = "fixer",
                 schema: dict[str, Any] = FIX_SCHEMA, mode: str = "acceptEdits",
                 tools: str | None = None, session: str | None = None,
                 root: Path | None = None) -> None:
        self.timeout_s, self.agent, self.schema, self.mode, self.tools = (
            timeout_s, agent, schema, mode, tools)
        self.session, self.root = session, root   # SR-462: provider per settings

    def command(self, binary: str, model: str) -> list[str]:
        from iaso.understand import agents
        from iaso.understand.dispatch.claude_code import cli_schema

        return [binary, "-p", "--agent", agents.name(self.agent),
                "--agents", json.dumps(agents.definition(self.agent), ensure_ascii=False),
                "--model", model, "--permission-mode", self.mode,
                *(["--tools", self.tools] if self.tools else []),
                "--json-schema", json.dumps(cli_schema(self.schema)), "--output-format", "json",
                "--no-session-persistence", "--setting-sources", "", "--strict-mcp-config",
                "--disable-slash-commands"]

    def __call__(self, *, round: int, worktree: Path, model: str,
                 previous: list[str] | None = None, **given: Any) -> dict[str, Any]:
        from types import SimpleNamespace

        from iaso.config import load_config
        from iaso.contracts import host_unavailable
        from iaso.understand.dispatch import providers

        previous = previous or []
        self.config = load_config(Path(worktree))

        user = json.dumps({"round": round, **given, "earlier_rounds": previous},
                          ensure_ascii=False, indent=1)
        # report-6fb712c4: the hosts of understand.dispatch in order; the next one takes the
        # stage only when this one cannot serve (out of quota, not installed)
        hosts = providers.provider_of(
            SimpleNamespace(root=Path(self.root or worktree), config=self.config),
            self.session, "self-fix")
        from iaso import modelruns
        from iaso.config import model_of

        root = Path(self.root or worktree)
        job = f"self-fix-{self.agent}-round{round}"      # SR-467: every stage is logged
        case = str((given.get("case") or {}).get("id") or "")
        for i, host in enumerate(hosts):
            shown = model_of(self.config, model, host)
            try:
                got = (self.run_codex(user, worktree, model, case) if host == "codex"
                       else self.run_claude(user, worktree, model, case))
                modelruns.record(root, job, "self-fix", host, shown)
                return got
            except Exception as exc:  # noqa: BLE001 - only a host that cannot serve moves on
                modelruns.failed(root, job, "self-fix", host, shown, exc)
                if i + 1 == len(hosts) or not host_unavailable(exc):
                    raise
        raise RuntimeError("no host is configured")   # unreachable: hosts is not empty

    def run_claude(self, user: str, worktree: Path, model: str, case: str = "") -> dict[str, Any]:
        from iaso.config import model_of
        from iaso.hosts.claude_code import claude_binary, claude_missing
        from iaso.understand.dispatch.claude_code import ClaudeCodeDispatcher

        binary = claude_binary()
        if binary is None:
            raise DispatchError("run", claude_missing())
        chosen = model_of(self.config, model, "claude-code")   # SR-464: the level's model
        with usage.call(worktree, "claude-code", f"selfdebug {self.agent}", chosen, case) as seen:
            done = subprocess.run(self.command(binary, chosen), input=user, capture_output=True,
                                  text=True, encoding="utf-8", cwd=worktree,
                                  timeout=self.timeout_s)
            seen["raw"] = done.stdout
            return dict(ClaudeCodeDispatcher.answer_of(done.stdout, done.returncode,
                                                       done.stderr, self.schema))

    def run_codex(self, user: str, worktree: Path, model: str, case: str = "") -> dict[str, Any]:
        """The same stage through ``codex exec`` (report-6fb712c4): the work copy is the working
        directory; the run may write in it unless the stage is read-only (``tools`` set); a
        bare level names the level's Codex model (SR-464)."""
        import shutil
        import tempfile

        from iaso.config import model_of
        from iaso.understand import agents
        from iaso.understand.dispatch.claude_code import cli_schema
        from iaso.understand.dispatch.codex import CodexDispatcher, strict

        binary = shutil.which("codex")
        if binary is None:
            raise DispatchError("run", "the codex command was not found on this machine")
        codex_model = model_of(self.config, model, "codex")      # SR-464: the level's model
        with usage.call(worktree, "codex", f"selfdebug {self.agent}", codex_model, case):
            scratch = Path(tempfile.mkdtemp(prefix="iaso-codex-"))     # outside the work copy
            try:
                (scratch / "schema.json").write_text(
                    json.dumps(strict(cli_schema(self.schema)), ensure_ascii=False),
                    encoding="utf-8")
                command = [binary, "exec", "--ephemeral", "--skip-git-repo-check",
                           "--color", "never", "-C", str(worktree),
                           "-s", "read-only" if self.tools else "workspace-write",
                           "--output-schema", str(scratch / "schema.json"),
                           "-o", str(scratch / "answer.json"),
                           *(["-m", codex_model] if codex_model else []), "-"]
                done = subprocess.run(command, input=f"{agents.load(self.agent)}\n\n{user}",
                                      capture_output=True, text=True, encoding="utf-8",
                                      cwd=worktree, timeout=self.timeout_s)
                try:
                    text = (scratch / "answer.json").read_text(encoding="utf-8")
                except OSError:
                    text = ""
            finally:
                shutil.rmtree(scratch, ignore_errors=True)
            return dict(CodexDispatcher.answer_of(text, done.returncode, done.stderr, self.schema))


@contextlib.contextmanager
def _out(guard: Any) -> Iterator[None]:
    """SR-388: let go of the worker's ``guard`` (when there is one) while an agent run or a
    test run is out."""
    if guard is None:
        yield
        return
    guard.release()
    try:
        yield
    finally:
        guard.acquire()


_JOB = {"n": 0, "old": None}
_JOB_LOCK = threading.Lock()


@contextlib.contextmanager
def _job_env() -> Iterator[None]:
    """``IASO_JOB=selfdebug`` (a hook in an agent's run opens no case) until the last of the
    fixes running at once ends; then what was there before."""
    with _JOB_LOCK:
        if not _JOB["n"]:
            _JOB["old"] = os.environ.get("IASO_JOB")
        _JOB["n"] += 1
        os.environ["IASO_JOB"] = "selfdebug"
    try:
        yield
    finally:
        with _JOB_LOCK:
            _JOB["n"] -= 1
            if not _JOB["n"]:
                if _JOB["old"] is None:
                    os.environ.pop("IASO_JOB", None)
                else:
                    os.environ["IASO_JOB"] = str(_JOB["old"])


def _runner(wt_core: Any) -> Runner:
    """Test ids run through pytest on the worktree's source; source paths through the verify
    lane's covering tests. Every run takes the heavy lock (a no-op under its holder)."""
    from iaso.links import Said, default_runner

    covering, wt = default_runner(wt_core), Path(wt_core.root)

    def run(paths: list[str]) -> tuple[bool, str]:
        with heavy(wt, f"selfdebug {wt.name}: pytest"):
            return _run(paths)

    def _run(paths: list[str]) -> tuple[bool, str]:
        if not all(Path(p.split("::")[0]).name.startswith("test_") for p in paths):
            return covering(paths)
        # no hook GIT_DIR for the fixtures' git init
        from iaso.background import child_env

        try:
            done = subprocess.run(
                [sys.executable, "-m", "pytest", *paths, "-q", "-p", "no:cacheprovider"], cwd=wt,
                capture_output=True, text=True, encoding="utf-8", timeout=RERUN_TIMEOUT_S,
                env={**child_env(), "PYTHONPATH": str(wt / "src"),
                     "PYTHONDONTWRITEBYTECODE": "1"})  # a stale .pyc hid a failure
        except subprocess.TimeoutExpired:
            return False, Said(TIME_LIMIT, late=True)
        # exit 0 passed, 1 tests failed; anything else (id not found, nothing collected) is
        # no ordinary failure
        return done.returncode == 0, Said((done.stdout or done.stderr).strip()[-300:],
                                          other=done.returncode not in (0, 1))

    return run


def _carried(root: Path, wt: Path) -> bool:
    """DEC-116 (report-48c5faa0): the copy's local log entries of the owner's words and its
    live telemetry are in the main checkout's log, so the copy may go; False keeps it, as does
    a nested worktree or an open debug case in the copy (report-8ffde2d0)."""
    from iaso.boundary.landing import _held, carry_local_entries

    try:
        if _held(root, wt):
            return False
        carry_local_entries(root, wt)
    except (OSError, subprocess.CalledProcessError):
        return False
    return True


def _changed(wt: Path) -> list[str]:
    # --sparse: the work copy leaves the log out (SR-400), yet its test runs write entries there
    _git(wt, "add", "-A", "--sparse")
    return _git(wt, "diff", "--cached", "--name-only", "HEAD").split()


def _staged(wt: Path) -> str:
    """The change in the worktree against HEAD, staged; without the log entries."""
    _changed(wt)
    return _git(wt, "diff", "--cached", "HEAD", "--", ".", f":(exclude){state_dir(wt).name}/log")


def _undo(wt: Path) -> None:
    _git(wt, "reset", "-q", "--hard", "HEAD")
    _git(wt, "clean", "-fdq")


def _touched(wt_core: Any, wt: Path) -> dict[str, str]:
    """The text of the records that link to a file the change touches."""
    from iaso.understand.judge import record_text

    changed = set(_changed(wt))
    return {r.id: record_text(r) for r in wt_core.index().values()
            if any((link.target.path or "") in changed for link in getattr(r, "links", ()))}


def _without(wt: Path, test: str, runner: Runner, *spec: str) -> tuple[bool, str] | None:
    """``test`` run with the change to ``spec`` taken out, and the change back after; None when
    there is no such change."""
    with tempfile.TemporaryDirectory() as tmp:
        patch = Path(tmp) / "fix.patch"
        _changed(wt)
        patch.write_bytes(subprocess.run(
            ["git", "diff", "--cached", "--binary", "HEAD", "--", *spec], cwd=wt,
            capture_output=True, check=True).stdout)
        if not patch.stat().st_size:
            return None
        _git(wt, "apply", "-R", str(patch))
        try:
            return runner([test])
        finally:
            _git(wt, "apply", str(patch))


def _late(said: str) -> bool:
    return bool(getattr(said, "late", False))


def _covering(wt: Path, paths: list[str], runner: Runner) -> tuple[bool, str]:
    """``runner`` on ``paths``, counting only the failures the change causes (SR-389: only a
    real failure fails a round). A failed test runs again on its own; failing still, it runs
    with the whole change taken out (the log aside), and failing there too it is not the
    change's (unless the change edits its file). A run stopped at a time limit runs again, no
    model asked (earlier passes are reused); ``TIME_LIMIT_TRIES`` of those end as ``LATE``."""
    whole = (".", f":(exclude){state_dir(wt).name}/log")
    for _ in range(TIME_LIMIT_TRIES):
        ok, said = runner(paths)
        if ok:
            return ok, said
        failed, late = getattr(said, "failed", ()), _late(said)
        changed = set(_changed(wt))
        for test in failed:
            ok, alone = runner([test])
            if ok:
                continue
            if not (_late(alone) or getattr(alone, "other", False)
                    or test.split("::")[0] in changed):
                base = _without(wt, test, runner, *whole)
                if base and not base[0] and not getattr(base[1], "other", False):
                    if not _late(base[1]):
                        continue        # fails without the change too
                    alone = base[1]
            if _late(alone):
                late = True
                break
            return False, said
        if late:
            continue
        if failed and not getattr(said, "other", False):
            return True, "no failure is the change's"
        return False, said
    return False, LATE


RECORD_DIRS = ("intents", "requirements", "decisions", "features", "proofs")


def record_edits(wt: Path) -> list[str]:
    """SR-509: the records (intents, requirements, decisions, features, proofs) the round's own
    change edits, by id. The round starts at HEAD, so the work copy's diff is its own; the pins
    its repins move come after this check, so they never show here."""
    base = state_dir(wt).name
    return sorted({Path(p).stem for p in _changed(wt)
                   if any(p.startswith(f"{base}/{d}/") for d in RECORD_DIRS)})

def _trace_new_code(core: Any, wt_core: Any, wt: Path, case: dict[str, Any],
                    judge: Any) -> str:
    """SR-499: the guards of a normal session before the commit. Each source file the fix adds
    that no record links gets a proposed requirement linked to it, read by the judge before the
    commit; code added to a linked file is read by the judge against the
    requirement it is linked to. Returns why the round fails, or ``""``."""
    from iaso.capture.records import new_record
    from iaso.contracts import Target

    _changed(wt)
    index = wt_core.index()
    linked = {link.target.path: r for r in index.values() for link in r.links
              if link.target.path}
    new = _git(wt, "diff", "--cached", "--diff-filter=A", "--name-only", "HEAD").split()
    untraced = [p for p in new if p.startswith("src/") and p not in linked]
    made = []
    for path in untraced:
        title = f"{path} added by the fix of {case['id']}"[:80]
        record = new_record(wt_core, "requirement", {
            "title": title, "statement": f"{path} does the part of the fix for debug case "
            f"{case['id']} ({case.get('detail', '')[:120]}) and nothing else."})
        wt_core.add_link(record.id, "implemented_by", Target(path=path))
        made.append(record.id)
    asker = getattr(judge, "within_requirement", None)
    if asker is None and (untraced or linked):  # the background job passes none: open the real one
        from iaso.understand.repin import open_judge

        asker = getattr(open_judge(wt_core), "within_requirement", None)
    # SR-499: each new record is judged before the commit
    for path, rid in zip(untraced, made, strict=True):
        if not asker:       # no judge: the record would stay unjudged, so the round holds
            return f"{UNJUDGED}: {path} ({rid})"
        meaning = asker(requirement=_requirement_text(wt_core.index()[rid]), path=path,
                        added=(wt / path).read_text(encoding="utf-8", errors="replace"))
        if not meaning.unchanged:
            return f"{path}: the new record {rid} does not hold: {meaning.reason}"
    if untraced:
        core.log_append("events", "selfdebug-guard", {"case": case["id"], "untraced": untraced,
                                                      "records": made})
    for path, record in linked.items():
        if path not in new and path in set(_changed(wt)) and asker:
            added = [ln for ln in _git(wt, "diff", "--cached", "-U0", "HEAD", "--", path)
                     .splitlines() if ln.startswith("+") and not ln.startswith("+++")]
            if any(re.match(r"\+\s*(def|class) ", ln) for ln in added):   # new behaviour
                meaning = asker(requirement=_requirement_text(record), path=path,
                                added="\n".join(added))
                if not meaning.unchanged:
                    return f"{path}: the added code is not within {record.id}: {meaning.reason}"
    return ""


UNJUDGED = "no judge could read the record the fix adds; nothing is committed"
WORDS = ("title", "statement", "examples", "will", "wont", "assumptions")


def _front(text: str) -> dict[str, Any]:
    import yaml

    parts = text.split("---", 2)
    return (yaml.safe_load(parts[1]) or {}) if len(parts) == 3 else {}


def _ends(record: dict[str, Any]) -> set[tuple[str, str]]:
    return {(str(link.get("kind")), str(link.get("path") or link.get("to")))
            for link in record.get("links") or () if isinstance(link, dict)}


def _rewritten(wt: Path) -> list[tuple[str, str]]:
    """SR-499 EX-3: the requirements and intents the fix rewords, removes or unlinks by editing
    their files; a record the guard step writes is new, so not in HEAD, and not counted."""
    out = []
    for path in _changed(wt):
        if not re.match(r"\.iaso/(requirements|intents)/[^/]+\.md$", path):
            continue
        before = _front(_git(wt, "show", f"HEAD:{path}", check=False))
        if not before:
            continue
        after = _front((wt / path).read_text("utf-8")) if (wt / path).exists() else {}
        if any(before.get(k) != after.get(k) for k in WORDS) or _ends(before) - _ends(after):
            said = (f'"{before.get("title")}": then "{before.get("statement")}", now '
                    + (f'"{after.get("statement")}"' if after else "removed"))
            out.append((str(before.get("id") or Path(path).stem), said))
    return out


def _requirement_text(record: Any) -> str:
    from iaso.understand.judge import record_text

    return record_text(record)


def _verify(core: Any, wt_core: Any, wt: Path, test: str, runner: Runner, judge: Any,
            baseline: set[str], session: str, case: dict[str, Any]) -> tuple[str, str]:
    """``("", note)`` when the round holds, else ``(state, why)``: ``fail`` (try again),
    ``owner`` (a question was filed), ``held`` (no judge) or ``late`` (the tests never ended).
    The note, else part of ``why``, names the record edits put back (SR-509)."""
    note = _put_back(core, wt, case)
    state, why = _checked(core, wt_core, wt, test, runner, judge, baseline, session, case)
    return state, _noted(note, why)


RECORD_RULE = "a fix changes code; records change only through the owner"


def _put_back(core: Any, wt: Path, case: dict[str, Any]) -> str:
    """SR-509 (DEC-777): the records the round's own change edits go back to HEAD and the round
    goes on, but for the rewordings SR-499 EX-3 asks the owner about. Returns what the next
    round's fixer (in earlier_rounds) and the owner (in the outcome) read, or ``""``."""
    ids = set(record_edits(wt)) - {r for r, _ in _rewritten(wt)}
    base = f"{state_dir(wt).name}/"
    edited = [p for p in _changed(wt) if p.startswith(base) and Path(p).stem in ids]
    for path in edited:
        if _git(wt, "ls-tree", "HEAD", "--", path).strip():
            _git(wt, "checkout", "HEAD", "--", path)
        else:
            _git(wt, "rm", "-q", "-f", "--", path)
    if not edited:
        return ""
    names = sorted({Path(p).stem for p in edited})
    core.log_append("events", "selfdebug-guard", {"case": case["id"], "put_back": names})
    return f"the fix's edits to {', '.join(names)} were put back: {RECORD_RULE}"


def _noted(note: str, why: str) -> str:
    return "; ".join(t for t in (note, why) if t)


def _checked(core: Any, wt_core: Any, wt: Path, test: str, runner: Runner, judge: Any,
             baseline: set[str], session: str, case: dict[str, Any]) -> tuple[str, str]:
    from iaso.links import NO_MODEL
    from iaso.understand import judge as judges

    too_long = f"the test {test} {TIME_LIMIT}"
    ok, said = runner([test])
    if _late(said):
        return "late", too_long
    if not ok:
        return "fail", f"the test {test} does not pass with the change"
    without = _without(wt, test, runner, "src")
    if without and _late(without[1]):
        return "late", too_long
    if not without or without[0]:
        return "fail", f"the test {test} does not fail without the source change"
    late: list[str] = []

    def covering(paths: list[str]) -> tuple[bool, str]:
        ok, said = _covering(wt, paths, runner)
        if said == LATE:
            late.append(said)
        return ok, said

    src = [p for p in _changed(wt) if p.startswith("src/")]
    if src and not (ran := covering(src))[0]:
        return ("late", LATE) if late else ("fail", f"the covering tests do not pass ({ran[1]})")
    if rewritten := _rewritten(wt):     # SR-499 EX-3: only the owner changes what a record says
        names = ", ".join(r for r, _ in rewritten)
        text = (f"The automatic fix of iaso's fault {case['id']} would change what a "
                "requirement says, or drop its link to the code: "
                + "; ".join(said for _, said in rewritten) + ". Should the fix change it?")
        judges.add_question(core, session, {
            "key": judges.question_key(text), "job": f"selfdebug:{case['id']}",
            "records": [{"id": r} for r, _ in rewritten], "question": text, "header": "Self-fix",
            "options": [{"label": "Keep the record as it is (Recommended)",
                         "description": "The fix is not committed; the fault stays open for a "
                                        "fix within what the record says. Recommended: a fix "
                                        "never changes your intent on its own."},
                        {"label": "Change it",
                         "description": "The record is changed as the fix needs and reviewed "
                                        "like any change you ask for."}]})
        return "owner", f"the fix would change {names}: one question asked"
    guarded = _trace_new_code(core, wt_core, wt, case, judge)    # SR-499
    if guarded:     # an unreachable judge holds the step, as anywhere else (INT-096 A-1)
        return ("held" if guarded.startswith(UNJUDGED) else "fail"), guarded
    states = [s for s in wt_core.link_states() if s.state in ("stale", "dangling")]
    now = {s.link.id for s in states}
    wanted = sorted(now - baseline | ({case["target"]} & now))
    found = debug.cases(wt_core, wanted, session=session, judge=judge, runner=covering) \
        if wanted else []
    core.log_append("events", "selfdebug-review", {"case": case["id"], "links": wanted,
                                                   "cases": found})
    left = [c for c in found if c["state"] != "resolved"]
    asked = judges.open_questions(wt_core, session) or _meaning_questions(wt_core, left, case)
    for question in asked:
        judges.add_question(core, session, question)
    if asked:
        named = ", ".join(str(c["case"]) for c in left) or "a requirement"
        return "owner", f"the judge reads the meaning of {named} as changed: one question asked"
    if late:
        return "late", LATE
    if any(NO_MODEL in c["what"] for c in left):
        return "held", NO_MODEL
    if left:
        return "fail", "; ".join(f"{c['case']} is still open: {c['what']}" for c in left)
    return "", ""


def _meaning_questions(wt_core: Any, left: list[dict[str, Any]],
                       case: dict[str, Any]) -> list[dict[str, Any]]:
    """SR-326 EX-3 under SR-509: a fix edits no record, so a fix whose code the judge reads as
    changing a requirement's meaning comes to the owner as one question about the behaviour."""
    from iaso.links import CHANGED
    from iaso.understand import judge as judges

    said = CHANGED.split("{")[0]
    changed = [c for c in left if str(c["what"]).startswith(said)]
    if not changed:
        return []
    index = wt_core.index()
    first = changed[0]
    record = index.get(str(first["case"]).split("#")[0])
    title = record.title if record else str(first["case"])
    what = str(first["what"])[len(said):]
    text = (f'A fix of a fault in iaso would change how "{title}" behaves: {what}. '
            "Should the fix change that behaviour?")
    return [{"key": judges.question_key(text), "job": f"selfdebug:{case['id']}",
             "records": [{"id": record.id, "hash": record.hash}] if record else [],
             "question": text, "header": "Behaviour",
             "options": [
                 {"label": "Keep the behaviour (Recommended)",
                  "description": "Does: the fix is not kept and is tried again without changing "
                                 "it. Recommended: a fix repairs a fault; a new behaviour comes "
                                 "through an intent loop of yours."},
                 {"label": "Open an intent loop on it",
                  "description": "Does: the change is set aside for an intent loop, where you "
                                 "decide it. Leaves undone: the fault stays until then."}]}]


def drop_copy(root: Path, wt: Path, branch: str) -> bool:
    """report-251bc353: remove a finished case's work copy in ``.iaso/wt`` once its attempt is
    kept elsewhere (committed on ``branch``, nothing left uncommitted), and the host session
    folder its fixer runs left; any other checkout is never touched. Whether it was removed."""
    wt, root = Path(wt), Path(root)
    try:
        inside = wt.resolve().parent == (state_dir(root) / "wt").resolve()
    except OSError:
        return False
    if not inside or not wt.is_dir() or _changed(wt):
        return False
    head = _git(wt, "rev-parse", "HEAD", check=False).strip()
    if not head or head != _git(root, "rev-parse", "--verify", "-q", branch,
                                check=False).strip():
        return False
    if not _carried(root, wt):
        return False
    _git(root, "worktree", "remove", "--force", str(wt), check=False)
    from iaso.understand.recover import forget_sessions_under

    forget_sessions_under(wt)
    return not wt.exists()


def _coauthor(model: str) -> str:
    """The commit trailer naming the model that ran the round: a level or a Claude model id
    reads as Claude's name; another vendor's model is not Anthropic's, so it gets no trailer."""
    from iaso.config import LEVELS

    found = re.fullmatch(r"claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?", model)
    name = (f"Claude {found[1].title()} {found[2]}{f'.{found[3]}' if found[3] else ''}"
            if found else
            f"Claude {model.title()}" if model in LEVELS else "")
    return f"\n\nCo-Authored-By: {name} <noreply@anthropic.com>\n" if name else "\n"


def _commit(wt: Path, wt_core: Any, case: dict[str, Any], model: str) -> None:
    changed = set(_changed(wt))
    srs = sorted({r.id for r in wt_core.index().values() if r.id.startswith("SR-")
                  for link in r.links if (link.target.path or "") in changed})
    text = f"Fix iaso for debug case {case['id']}: {case.get('detail', '')}"[:200]
    text += (f"\n\nSR: {', '.join(srs)}" if srs else "") + _coauthor(model)
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
        f.write(text)
    try:
        _git(wt, "commit", "-q", "-F", f.name)
    finally:
        Path(f.name).unlink(missing_ok=True)


def fix(core: Any, case: dict[str, Any], *, rounds: int = 3, fixer: Any = None,
        runner: Runner | None = None, judge: Any = None, diagnoser: Any = None,
        reviewer: Any = None, guard: Any = None, pick: str | None = None,
        benchmark: dict[str, Any] | None = None) -> Outcome:
    """SR-514: a failed round never moves to a larger model by itself: the case waits with a
    model chooser (``Outcome.question``, also saved in the case file) and runs again, from the
    round it stopped at, with ``pick="<provider>:<model>"``; a ``benchmark`` run (a dict: allowed
    providers, free_only, provider) waits too and only limits which models are offered."""
    from iaso import stale
    from iaso.api import open_core
    from iaso.judgment import waiting_line

    root = Path(core.root)
    if not _own(root):
        return handle(core, case, rounds=rounds, fixer=fixer, runner=runner, judge=judge,
                      diagnoser=diagnoser, reviewer=reviewer, guard=guard, pick=pick,
                      benchmark=benchmark)
    branch = f"debug/{_slug(case['id'])}"
    if landed(root, branch):        # an earlier fix is in HEAD: nothing to run, nothing to merge
        debug.resolve(root, [case["id"]])
        return Outcome("landed", branch, f"already landed: {branch}")
    from iaso.hosts.claude_code import claude_binary, claude_missing

    if claude_binary() is None and fixer is None:   # no work copy for a missing command
        return Outcome("waiting", branch, f"{claude_missing()}; "
                       "the case stays open and runs again when it is found")
    saved = next((c for c in debug.all_cases(root) if c["id"] == case["id"]), {})
    pick = pick or saved.get("resume_pick") or None     # a resume that was cut off goes on
    waiting = bool(saved.get("question") or saved.get("resume_pick"))   # a wait is open
    if benchmark is None and waiting and saved.get("benchmark"):    # a free-only run stays so
        benchmark = saved["benchmark"]
    if saved.get("question") and not pick:    # no pick: nothing runs
        return Outcome("waiting", branch, saved.get("waiting") or "waiting for the owner's pick",
                       rounds=list(saved.get("tried") or []), question=saved["question"])
    made = not (state_dir(root) / "wt" / f"debug-{_slug(case['id'])}").exists()
    try:
        wt, branch = _worktree(root, case["id"])
    except DiskShort as exc:
        return Outcome("refused", branch, str(exc), line=f"iaso: debug: {exc}")
    wt_core = open_core(wt)
    session = stale.current_session(root)
    baseline = {s.link.id for s in core.link_states() if s.state in ("stale", "dangling")}
    own = runner or _runner(wt_core)

    def runner(paths: list[str]) -> tuple[bool, str]:     # type: ignore[misc] # SR-388
        with _out(guard):       # never wait for the heavy lock holding the guard
            return own(paths)

    # SR-388: three stages, three agent runs; the diagnosis and the review are read-only
    fixer = fixer or FixerDispatcher(session=session, root=root)
    diagnoser = diagnoser or FixerDispatcher(
        agent="diagnoser", schema=DIAGNOSIS_SCHEMA, mode="default", tools=READ_ONLY,
        session=session, root=root)
    reviewer = reviewer or FixerDispatcher(
        agent="reviewer", schema=REVIEW_SCHEMA, mode="default", tools=READ_ONLY,
        session=session, root=root)
    # report-1515dad2, SR-514: earlier rounds' findings and the round reached survive any wait
    # (a usage limit, the owner's pick): the run resumes at the round after the last one tried
    evidence = _evidence(core, case)
    tried = [str(t) for t in saved.get("tried") or case.get("tried") or []]
    start = min(len(tried) + 1, rounds)
    if pick and waiting:   # kept until the resumed round has started: a kill loses no round
        debug._update(root, [case["id"]], resume_pick=pick)
    from iaso.config import LEVELS, model_of
    from iaso.understand import modelmenu

    cfg = core.config
    models = [{"stage": "evidence", "model": model_of(cfg, cfg.understand.judge_model)}]
    end = ""      # what the case's stage reads once this fix ends: nothing, or why it waits
    first = cfg.understand.repin_model
    base = LEVELS.index(first) if first in LEVELS else 1   # a model name counts as sonnet

    def stage(call: Any, name: str, n: int, level: str, model: str, **given: Any) -> Any:
        models.append({"stage": f"round {n} {name}", "level": level, "model": model})
        debug._update(root, [case["id"]], models=models)   # SR-328: the model per stage
        with _out(guard):
            return call(round=n, case=case, worktree=wt, model=model, previous=list(tried),
                        **given)

    with _job_env():
        try:
            for n in range(start, rounds + 1):
                debug._update(root, [case["id"]], stage="fix", round=n, pid=os.getpid())
                if n == start:
                    level, model = first, model_of(cfg, first)
                    if pick:    # the owner's pick (SR-514); shortcut: its provider is not routed
                        model = pick.split(":", 1)[-1]
                        if benchmark and benchmark.get("free_only") and not any(
                                o["model"] == model for o in _larger("haiku", "", benchmark,
                                                                     strict=False)):
                            end, why = "owner", (f"{model} is not a free model; a free-only "
                                                 "run never uses a paid one")
                            debug._update(root, [case["id"]], waiting=why, resume_pick="",
                                          question=saved.get("question"))
                            return Outcome("waiting", branch, why, rounds=tried,
                                           question=saved.get("question"))
                        level = next((o["size"] for o in _larger("haiku", "", None, strict=False)
                                      if o["model"] == model), first)
                        if saved.get("question"):   # the round has started: the wait is over
                            debug._update(root, [case["id"]], waiting="", question=None)
                    elif benchmark and (benchmark.get("provider") or benchmark.get("free_only")):
                        up = _larger(LEVELS[base], "", benchmark, strict=False)
                        if up:
                            level, model = up[0]["size"], up[0]["model"]
                        elif benchmark.get("free_only"):     # never a paid model to start with
                            state, why = "fail", "no free model is reachable"
                            break
                    elif benchmark is None and (owned := modelmenu.pick("fixer")):
                        model = owned[1]    # SR-481: the menu's pick; its provider routes
                        level = next((o["size"] for o in _larger("haiku", "", None, strict=False)
                                      if o["model"] == model), first)
                else:
                    up = _larger(level, model, benchmark)
                    pre = (benchmark or {}).get("next")     # an unattended run's pre-pick
                    if pre is None and benchmark is not None:   # SR-545: else the settings pane's
                        from iaso.settingspane import self_fix

                        pre = self_fix()
                    moved = ""
                    if pre == "stay" or (pre == "up" and up):
                        # SR-514: the owner's pick made up front; the run goes on and logs it
                        if pre == "up":
                            level, model = up[0]["size"], up[0]["model"]
                        moved = (f"stays on {model}" if pre == "stay" else
                                 f"moved up to {up[0]['provider']}:{model}")
                        models.append({"stage": f"round {n} model", "level": level,
                                       "model": model, "by": f"the run's pre-pick: {moved}"})
                        debug._update(root, [case["id"]], models=models)
                        print(f"iaso: debug case {case['id']}: round {n} {moved} "
                              "(the run's pre-pick)")
                    if not moved:
                        # SR-514: with no pre-pick, every run, benchmark or not, waits for the pick
                        last = level == LEVELS[-1]
                        nxt = None if last else LEVELS[LEVELS.index(level) + 1]
                        if not up:      # SR-514 EX-3: say so and stop; no defect report
                            end, why = "owner", (f"the round on {model} failed and no larger "
                                                 "model is reachable here; the case stops, "
                                                 f"nothing was committed (branch {branch})")
                            debug._update(root, [case["id"]], waiting=why, question=None,
                                          tried=[], next_round=0, resume_pick="",
                                          benchmark=None)
                            return Outcome("owner", branch, why, rounds=tried)
                        word = (f"no larger model is set: the {nxt} size names {model} too"
                                if nxt and model_of(cfg, nxt) == model else
                                f"the round on {model} failed")
                        end = "owner"
                        ask = {"question": f"iaso debug case {case['id']}: {word}. Which "
                                           "larger model should the next round use?",
                               "options": [{"label": f"{o['provider']}:{o['model']}",
                                            "description": o.get("reason")
                                            or f"a {o['size']} model"} for o in up]}
                        # readable from the case file, not only the returned Outcome
                        debug._update(root, [case["id"]], stage="owner", waiting=f"{word}; choose "
                                      "the model of the next round", question=ask, tried=tried,
                                      next_round=n, benchmark=benchmark, resume_pick="")
                        return Outcome("waiting", branch, f"{word}; choose the model of the next "
                                       "round", rounds=tried, question=ask)
                try:
                    before = _staged(wt)
                    said = stage(diagnoser, "diagnosis", n, level, model, evidence=evidence)
                    slip = ""   # DEC-777: the stage's slip, not the fix's failure: undo, go on
                    if _staged(wt) != before:
                        _undo(wt)
                        slip = "the read-only diagnosis changed a file; the change was undone"
                    cause = {"cause": str(said.get("cause") or ""),
                             "path": str(said.get("path") or "")}
                    got = stage(fixer, "fix", n, level, model, evidence=evidence,
                                diagnosis=cause)
                    test = str(got.get("test") or "")
                    state, why = ("", "") if test else ("fail", "the fixer named no test")
                    note = _noted(slip, _put_back(core, wt, case) if not state else "")
                    if not state:
                        seen = stage(reviewer, "review", n, level, model, cause=cause,
                                     change=_staged(wt), records=_touched(wt_core, wt))
                        if not seen.get("ok"):
                            state, why = "fail", "the review found: " + "; ".join(
                                map(str, seen.get("findings") or ["it is not ok"]))
                    if not state:
                        debug._update(root, [case["id"]], stage="tests")
                        state, why = _verify(core, wt_core, wt, test, runner, judge, baseline,
                                             session, case)
                    why = _noted(note, why)
                    if not state:       # a refused commit fails the round with its cause
                        _commit(wt, wt_core, case, model)
                except Exception as exc:  # noqa: BLE001 - a round that crashes is a failed round
                    # report-1515dad2: only the run's own failure (DispatchError, not the
                    # findings of a round) says the host cannot serve
                    if (isinstance(exc, DispatchError) and is_infra(str(exc))) \
                            or getattr(exc, "errno", 0) == 28:
                        if made and not _own_commits(root, branch) and not _changed(wt) \
                                and _carried(root, wt):
                            _git(root, "worktree", "remove", "--force", str(wt), check=False)
                        return Outcome("waiting", branch, f"{exc}; not counted as a round, "
                                       "the case stays open and runs again when it is gone",
                                       rounds=tried)
                    state, why = "fail", f"{type(exc).__name__}: {exc}"
                if state == "owner":
                    end = "owner"
                    return Outcome("owner", branch, why, rounds=tried)
                if state == "held":
                    end = "held"
                    line = waiting_line(root, "self-debug", why) or ""
                    return Outcome("held", branch, why, line, tried)
                if not state:
                    # DEC-317: ready to land
                    debug._update(root, [case["id"]], branch=branch, waiting="", question=None,
                                  tried=[], next_round=0, resume_pick="", benchmark=None)
                    debug.resolve(root, [case["id"]])
                    drop_copy(root, wt, branch)   # report-251bc353: the branch keeps it
                    return Outcome("fixed", branch, _noted(f"fixed on {branch}", why),
                                   rounds=tried)
                if state == "late":     # the environment's: no failed round, no level up
                    break
                tried.append(f"round {n}: {why}")
                debug._update(root, [case["id"]], tried=tried)
                if n < rounds:      # the next round starts from HEAD; the last try stays
                    _undo(wt)
        finally:
            debug._update(root, [case["id"]], stage=end, round=0, pid=0)
    said = [*tried, f"not counted as a round: {why}"] if state == "late" else tried
    text = "; ".join(said) + f". Missing: {why}. Nothing was committed (branch {branch})."
    debug.report(root, case["id"], text)
    # the resume (if any) is over: a later plain fix() starts fresh, not at the old round
    debug._update(root, [case["id"]], resume_pick="", next_round=0, tried=[], benchmark=None)
    return Outcome("reported", branch, text, rounds=tried)


def handle(core: Any, case: dict[str, Any], **kw: Any) -> Outcome:
    """SR-327: outside iaso's own repository, the fix in the configured source checkout
    (the repository itself is never written), else a defect report."""
    root = Path(core.root)
    cfg = core.config.debug
    if not (cfg.self_fix and cfg.source):
        return report_elsewhere(core, case)
    from iaso.api import open_core

    src = open_core(Path(cfg.source))
    path = debug._case_path(src.root, case["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    kept = {}   # a wait the source checkout saved (question, tried, next_round...) is kept
    if path.exists():
        try:
            kept = {k: v for k, v in json.loads(path.read_text("utf-8")).items()
                    if k in WAIT_KEYS}
        except (OSError, ValueError):
            kept = {}
    with debug._locked(path):
        debug._save(path, {**case, **kept, "state": "open"})
    out = fix(src, case, **kw)
    # the owner's session reads this checkout's case file: the wait is shown here too
    now = next((c for c in debug.all_cases(src.root) if c["id"] == case["id"]), {})
    debug._update(root, [case["id"]], **{k: now.get(k) for k in WAIT_KEYS if k in now})
    if out.state == "fixed":
        debug.resolve(root, [case["id"]])
    elif out.state == "reported":
        debug.report(root, case["id"], out.detail)
    return out


def report_elsewhere(core: Any, case: dict[str, Any]) -> Outcome:
    """SR-327: the defect report for the agent (the case, iaso's log entry, the repro, what
    is missing), nothing changed; with ``debug.report_issues`` and gh, one issue per case
    carrying only that (DEC-247), its url stored on the case."""
    import shutil

    from iaso.judgment import notice_once

    root, cfg = Path(core.root), core.config.debug
    missing = applies(core) or "the fix did not run"
    repro = "iaso debug" + (f" {case['target']}" if case.get("kind") == "stale-refused" else "")
    text = (f"Defect in iaso, case {case['id']} ({case['kind']}): {case.get('detail', '')}\n"
            f"Log entry: {case.get('log') or '(none)'}\nRepro: {repro}\n")
    debug.report(root, case["id"], text + f"Missing: {missing}")
    line = notice_once(root, f"selfdebug:{missing}", f"iaso: self-debug: {missing}; "
                       "the defect is reported, nothing was changed") or ""
    gh = shutil.which("gh")
    if cfg.report_issues and gh and not case.get("issue"):
        # The local detail and log can contain project source, paths and owner text.
        case_file = debug._case_path(root, case["id"]).name
        public_report = (f"IASO defect ({case['kind']}).\n"
                         f"Local case reference: {case_file}\n"
                         "Repro: iaso debug\n")
        done = subprocess.run(
            [gh, "issue", "create", "-R", cfg.issues_repo or ISSUES_REPO, "--title",
             f"iaso defect: {case['kind']}", "--body-file", "-"],
            input=public_report, capture_output=True, text=True,
            encoding="utf-8")
        if done.returncode == 0 and done.stdout.strip():
            debug._update(root, [case["id"]], issue=done.stdout.strip().splitlines()[-1])
    return Outcome("reported", detail=text + f"Missing: {missing}", line=line)
