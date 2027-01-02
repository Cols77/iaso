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
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from iaso import debug, timebox, usage, workcopy
from iaso.contracts import DispatchError, is_infra
from iaso.heavy import heavy
from iaso.paths import state_dir

ISSUES_REPO = "Cols77/iaso"
Runner = Callable[[list[str]], tuple[bool, str]]
ID = re.compile(r"\b(?:SR|DEC|INT)-\d+\b")
FIX_SCHEMA = {"type": "object", "required": ["test"], "additionalProperties": True,
              "properties": {"test": {"type": "string"},
                             "files": {"type": "array", "items": {"type": "string"}}}}
CHECK_SCHEMA = {"type": "object", "required": ["test", "why"], "additionalProperties": True,
                "properties": {"test": {"type": "string"}, "same_as": {"type": "string"},
                               "screen": {"type": "boolean"}, "where": {"type": "string"},
                               "why": {"type": "string"}}}
DIAGNOSIS_SCHEMA = {"type": "object", "required": ["cause", "path", "verdict"],
                    "additionalProperties": True,
                    "properties": {"cause": {"type": "string"}, "path": {"type": "string"},
                                   "verdict": {"type": "string", "enum": [
                                       "fixable", "several", "elsewhere", "requirement",
                                       "evidence"]},
                                   "parts": {"type": "array", "items": {"type": "string"}},
                                   "waits_on": {"type": "string"},
                                   "behaviour": {"type": "string"},
                                   "missing": {"type": "string"}}}
REVIEW_SCHEMA = {"type": "object", "required": ["ok", "findings"], "additionalProperties": True,
                 "properties": {"ok": {"type": "boolean"},
                                "findings": {"type": "array", "items": {"type": "string"}},
                                "why": {"type": "string",
                                        "enum": ["wrong-fix", "wrong-cause", "not-here"]}}}
READ_ONLY = "Read,Grep,Glob"       # SR-388: the diagnosis and the review get no editing tool
TIME_LIMIT = "stopped at the time limit"
RERUN_TIMEOUT_S = 600.0                      # a direct pytest run of named tests
TIME_LIMIT_TRIES = 3
LATE = f"the covering tests {TIME_LIMIT} {TIME_LIMIT_TRIES} times"


@dataclass
class Outcome:
    # fixed | landed | confirmed | reopened | closed | aside | owner | held | reported |
    # refused | waiting
    state: str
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


def owner_answers(core: Any) -> list[Any]:
    """This checkout's logged question-tool answers, oldest first: read once for all the cases
    a caller asks ``picked`` about."""
    from iaso.log import read_kinds

    return read_kinds(core.paths, "events", ("question-answer",))


def picked(core: Any, case: dict[str, Any],
           answers: list[Any] | None = None) -> tuple[str, str]:
    """``(label, digest)`` of the owner's answer to the case's saved question: the latest
    question-tool answer (one of its labels) to exactly that question that no run has taken yet
    (``consumed`` holds the digests taken), else ``("", "")``. Asked in the owner's session;
    the question-answer hook logged it. An old answer never answers a later, equal wait.
    ``answers``: the ``owner_answers`` a caller with several cases already read."""
    ask = case.get("question") or case.get("asked")
    if not isinstance(ask, dict) or not ask.get("question"):
        return "", ""
    labels = [o["label"] for o in ask.get("options") or ()]
    taken = set(case.get("consumed") or ())
    hit = next((e for e in reversed(owner_answers(core) if answers is None else answers)
                if e.payload.get("via") == "question-tool" and not e.payload.get("non_answer")
                and e.payload.get("question") == ask["question"]
                and e.payload.get("answer") in labels and e.digest not in taken
                and (not ask.get("here") or e.payload.get("session") == ask["session"])), None)
    return (str(hit.payload["answer"]), str(hit.digest)) if hit is not None else ("", "")


def _known() -> list[Path | None]:
    """The checkouts of iaso's that something outside them names, by the rule of the plugin's
    ``scripts/iaso-hook`` (``is_own``): the plugin is loaded from there, or ``iaso_source`` in
    this machine's settings names it. The code of a checkout only runs where that held, or
    where a command of its own was started, so the checkout this iaso runs from counts too."""
    from iaso import elsewhere

    plugin, source = os.environ.get("IASO_PLUGIN_ROOT"), Path(__file__).resolve().parents[1]
    return [Path(plugin).parent if plugin else None, elsewhere.source(),
            source.parent if source.name == "src" else None]


def _own(root: Path) -> bool:
    """Whether ``root`` is a checkout of iaso's repository (``_known``) or a work copy its git
    lists. What the files in it say is never enough: any project can hold them, and a fix there
    starts an agent and the project's tests, outside a host's sandbox."""
    from iaso.awareness import gitfiles

    return looks_own(root) and any(base is not None and gitfiles.beside(base, root)
                                   for base in _known())


def looks_own(root: Path) -> bool:
    try:
        return bool((root / "src" / "iaso" / "__init__.py").exists() and re.search(
            r'^name\s*=\s*"iaso"', (root / "pyproject.toml").read_text("utf-8"), re.M))
    except OSError:
        return False


def applies(core: Any) -> str | None:
    """None in iaso's own repository, else why no fix runs here (SR-327)."""
    if _own(Path(core.root)):
        return None
    return ("self-debug is on but your settings name no iaso checkout" if core.config.debug.self_fix
            else "this is not iaso's own repository")


def route(core: Any) -> str:
    """Issue #4: where a case of this repository can go when no fix runs here."""
    from iaso.launcher import iaso_home

    return ("its defect report is on the case (iaso debug lists it); to hand IASO's own errors on, "
            f"name in {iaso_home() / 'config.yaml'}, under understand:, iaso_source: <an iaso "
            "checkout> (they are passed to it), or post_defects: true (each is filed as an issue "
            f"on {ISSUES_REPO}, with nothing of this project)")


def _git(cwd: Path, *args: str, check: bool = True, env: dict[str, str] | None = None) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", env=env)
    if check and done.returncode:
        raise RuntimeError(f"git {args[0]} failed: {(done.stderr or done.stdout).strip()}")
    return done.stdout


def _slug(case_id: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", case_id.lower()).strip("-")[:40]


def _copy_slug(case: dict[str, Any]) -> str:
    """The name of the case's copy and branch. A case that came back after its fix landed gets
    new ones: the old branch is in main, and is kept."""
    n = sum(1 for h in case.get("history") or () if isinstance(h, dict) and h.get("landed"))
    return _slug(str(case["id"])) + (f"-again{n}" if n else "")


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


def _worktree(root: Path, case_id: str, slug: str = "") -> tuple[Path, str]:
    slug = slug or _slug(case_id)
    path, branch = state_dir(root) / "wt" / f"debug-{slug}", f"debug/{slug}"
    there = _checked_out(root, branch)
    if there is not None and there.resolve() != root.resolve():   # checked out once: reuse
        if not _own_commits(root, branch) and not _git(
                there, "status", "--porcelain", "--untracked-files=no", check=False).strip():
            _git(there, "merge", "--ff-only", _git(root, "rev-parse", "HEAD").strip(),
                 check=False)                   # current code for the fix
        return there, branch
    if not path.exists():
        return workcopy.make(root, "debug", slug, {"case": case_id, "pid": os.getpid()}), branch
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
                                  timeout=timebox.cap(self.timeout_s))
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
                                      cwd=worktree, timeout=timebox.cap(self.timeout_s))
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


def _changed(wt: Path, base: str = "HEAD") -> list[str]:
    # --sparse: the work copy leaves the log out (SR-400), yet its test runs write entries there
    _git(wt, "add", "-A", "--sparse")
    return _git(wt, "diff", "--cached", "--name-only", base).split()


def _staged(wt: Path, base: str = "HEAD") -> str:
    """The change in the worktree against ``base``, staged; without the log entries."""
    _changed(wt)
    return _git(wt, "diff", "--cached", base, "--", ".", f":(exclude){state_dir(wt).name}/log")


UNDONE = "refs/iaso/undone/"
UNDONE_DAYS = 14        # how long what was taken out of a copy stays in git


class TakenOver(BaseException):     # noqa: N818 - no error: a round's failure handling lets it by
    """A session works in the case's copy: the fixer ends and leaves the copy as it is."""


def session_in(wt: Path) -> bool:
    """SR-708: an open session has this copy (its newest ledger row names it)."""
    main, there = workcopy.main_root(wt), str(Path(wt).resolve())
    sid = next((r["serves"].get("session") for r in reversed(workcopy.ledger(main))
                if r["path"] == there and r["serves"]), None)
    home = state_dir(main) / "session" / str(sid)
    return bool(sid) and home.is_dir() and not (home / "ended.json").exists()


def _tree(wt: Path) -> str:
    """What the copy holds now, as a git tree; the log's entries are no part of a fix."""
    _changed(wt)
    _git(wt, "reset", "-q", "--", f"{state_dir(wt).name}/log", check=False)
    return _git(wt, "write-tree").strip()


def keep(wt: Path) -> None:
    """SR-708: what is not committed in the copy stays in git for ``UNDONE_DAYS``, whoever
    wrote it (``git for-each-ref refs/iaso/undone``)."""
    _tree(wt)
    if sha := _git(wt, "stash", "create").strip():      # a commit; the stash list is not touched
        _git(wt, "update-ref", f"{UNDONE}{wt.name}/{sha[:12]}", sha)
    for line in _git(wt, "for-each-ref", "--format=%(creatordate:unix) %(refname)",
                     UNDONE).splitlines():
        at, ref = line.split(" ", 1)
        if int(at) < time.time() - UNDONE_DAYS * 86400:
            _git(wt, "update-ref", "-d", ref, check=False)      # another fixer may be first


def _undo(wt: Path, tree: str = "HEAD") -> None:
    """The copy goes back to ``tree``; what that takes out is kept. A session's copy is left."""
    if session_in(wt):
        return
    keep(wt)
    _git(wt, "read-tree", "--reset", "-u", tree)


def keep_round(wt: Path, label: str) -> None:
    """SR-534: a round's changes end as a commit on the copy's branch, so none is lost."""
    _git(wt, "add", "-A")
    if _git(wt, "diff", "--cached", "--name-only").strip():
        # an attempt kept, not a landing: no hook may refuse it
        _git(wt, "commit", "-q", "--no-verify", "-m", f"iaso fixer: {label}"[:200])


def _take_out(wt: Path, before: str, label: str) -> None:
    """The attempt kept since ``before`` stays in the branch's history and out of its code: a
    fix of the wrong cause, or one the owner has to decide on, is not built on."""
    if _git(wt, "rev-parse", "HEAD").strip() != before:
        _git(wt, "revert", "-n", "HEAD")
        keep_round(wt, label)


def _touched(wt_core: Any, wt: Path) -> dict[str, str]:
    """The text of the records that link to a file the change touches."""
    from iaso.understand.judge import record_text

    changed = set(_changed(wt, _base(wt)))
    return {r.id: record_text(r) for r in wt_core.index().values()
            if any((link.target.path or "") in changed for link in getattr(r, "links", ()))}


def _base(wt: Path) -> str:
    """The newest commit that is no kept attempt (SR-534): what the fix is measured against,
    so a later round still sees the whole change of the rounds before it."""
    return _git(wt, "rev-list", "-1", "--invert-grep", "--grep=^iaso fixer: round",
                "HEAD").strip() or "HEAD"


def _without(wt: Path, test: str, runner: Runner, *spec: str) -> tuple[bool, str] | None:
    """``test`` run with the change to ``spec`` taken out, and the change back after; None when
    there is no such change."""
    with tempfile.TemporaryDirectory() as tmp:
        patch = Path(tmp) / "fix.patch"
        _changed(wt)
        patch.write_bytes(subprocess.run(
            ["git", "diff", "--cached", "--binary", _base(wt), "--", *spec], cwd=wt,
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
        changed = set(_changed(wt, _base(wt)))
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
    commit; code added to a linked file, tests apart, is read by the judge against every
    requirement it is linked to, at once. Returns why the round fails, or ``""``."""
    from iaso import levels
    from iaso.capture.records import new_record
    from iaso.contracts import Target
    from iaso.query import superseded_ids
    from iaso.trace import is_source

    base = _base(wt)
    changed = set(_changed(wt, base))       # the whole fix, the rounds kept before this one too
    index = wt_core.index()
    linked: dict[str, dict[str, Any]] = {}      # a file's records by id: often more than one
    gone = superseded_ids(index)
    for r in index.values():
        for link in r.links:
            if link.target.path and r.id not in gone:
                linked.setdefault(link.target.path, {})[r.id] = r
    new = _git(wt, "diff", "--cached", "--diff-filter=A", "--name-only", base).split()
    untraced = [p for p in new if is_source(wt_core, p) and p not in linked]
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
    beyond: list[str] = []
    for path, records in linked.items():
        if path in changed and asker and not path.startswith("tests/") \
                and not levels.off("gate.fix-scope", core.root):
            added = [ln for ln in _git(wt, "diff", "--cached", "-U0", base, "--", path)
                     .splitlines() if ln.startswith("+") and not ln.startswith("+++")]
            # new functions must be in a requirement; plain lines in old code may also just
            # repair the fault, or the judge refuses most good fixes (13 of 16 tried)
            fault = "" if any(NEW_CODE.search(ln) for ln in added) else \
                str(case.get("detail") or case["id"])
            if any(CODE.match(ln) for ln in added) and not (fault and path.endswith(".md")):
                meaning = asker(requirement="\n\n".join(
                                    f"{i}:\n{_requirement_text(r)}" for i, r in records.items()),
                                path=path,
                                added="\n".join(added), **({"fault": fault} if fault else {}))
                if not meaning.unchanged:
                    ids = ", ".join(records) if len(records) < 4 else \
                        f"any of its {len(records)} requirements"
                    said = f"{path}: the added code is not within {ids}: {meaning.reason}" \
                        if meaning.unchanged is False else f"{UNJUDGED}: {path}"   # waits
                    if levels.stop("gate.fix-scope", said, core.root):
                        return said
                    beyond.append(said)     # named when the fix lands
    if beyond or case.get("beyond"):
        debug._update(core.root, [str(case["id"])], beyond=beyond)
    return ""


CODE = re.compile(r"^\+\s*[^\s#]")       # not blank, not a comment
NEW_CODE = re.compile(r"^\+\s*(async\s+def|def|class)\s|\blambda\b|\bfunction\b|=>")
UNJUDGED = "no judge could read what the fix adds; nothing is committed"
WORDS = ("title", "statement", "examples", "will", "wont", "assumptions")


def _front(text: str) -> dict[str, Any]:
    import yaml

    parts = text.split("---", 2)
    return (yaml.safe_load(parts[1]) or {}) if len(parts) == 3 else {}


def _ends(record: dict[str, Any]) -> set[tuple[str, str]]:
    return {(str(link.get("kind")), str(link.get("path") or link.get("to")))
            for link in record.get("links") or () if isinstance(link, dict)}


def _edited(wt: Path, base: str, head: str) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    """The requirements and intents the fix edits: path, before, after ({} when removed); a
    record the guard step writes is new, so not in HEAD, and not counted. With ``head``, the
    change of a branch since ``base``, read from git alone (SR-662)."""
    out = []
    base = base or _base(wt)
    for path in (_git(wt, "diff", "--name-only", "--no-renames", base, head).splitlines()
                 if head else _changed(wt, base)):
        if not re.match(r"\.iaso/(requirements|intents)/[^/]+\.md$", path):
            continue
        before = _front(_git(wt, "show", f"{base}:{path}", check=False))
        if not before:
            continue
        after = _front(_git(wt, "show", f"{head}:{path}", check=False)) if head else \
            _front((wt / path).read_text("utf-8")) if (wt / path).exists() else {}
        out.append((path, before, after))
    return out


def _reworded(before: dict[str, Any], after: dict[str, Any]) -> bool:
    return any(before.get(k) != after.get(k) for k in WORDS)


def _rewritten(wt: Path, base: str = "", head: str = "") -> list[tuple[str, str]]:
    """SR-499 EX-3: the requirements and intents the fix rewords or removes."""
    return [(str(before.get("id") or Path(path).stem),
             f'"{before.get("title")}": then "{before.get("statement")}", now '
             + (f'"{after.get("statement")}"' if after else "removed"))
            for path, before, after in _edited(wt, base, head) if _reworded(before, after)]


def _unlinked(wt: Path, base: str = "", head: str = "") -> dict[str, str]:
    """SR-501 EX-4: the records the fix leaves worded as they were but takes a link out of, by
    path, each with why the fix cannot stay so. The owner is asked nothing."""
    return {path: f"it takes {before.get('id') or Path(path).stem}'s link to "
                  f"{', '.join(sorted(end for _, end in gone))} out, and that requirement can "
                  "still cover the code: the link has to stay"
            for path, before, after in _edited(wt, base, head)
            if not _reworded(before, after) and (gone := _ends(before) - _ends(after))}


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
    goes on, but for a rewording (SR-499 EX-3) or a dropped link (SR-501 EX-4). Returns what
    the next round's fixer (in earlier_rounds) and the owner (in the outcome) read, or ``""``."""
    ids = set(record_edits(wt)) - {r for r, _ in _rewritten(wt)} - {
        Path(p).stem for p in _unlinked(wt)}
    base = f"{state_dir(wt).name}/"
    edited = [p for p in _changed(wt) if p.startswith(base) and Path(p).stem in ids]
    if not edited:
        return ""
    keep(wt)
    for path in edited:
        if _git(wt, "ls-tree", "HEAD", "--", path).strip():
            _git(wt, "checkout", "HEAD", "--", path)
        else:
            _git(wt, "rm", "-q", "-f", "--", path)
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
        return "fail", f"the test {test} does not pass with the change: {said}"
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

    from iaso.trace import is_source

    src = [p for p in _changed(wt, _base(wt)) if is_source(wt_core, p)]
    if src and not (ran := covering(src))[0]:
        return ("late", LATE) if late else ("fail", f"the covering tests do not pass ({ran[1]})")
    if rewritten := _rewritten(wt):     # SR-499 EX-3: only the owner changes what a record says
        return "owner", _ask_rewording(core, session, case, rewritten)
    if dropped := _unlinked(wt):        # SR-501 EX-4: put back, so the next round starts linked
        keep(wt)
        _git(wt, "checkout", _base(wt), "--", *dropped)
        return "fail", "; ".join(dropped.values())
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
    if asked:
        _ask(core, session, case, asked)
        named = ", ".join(str(c["case"]) for c in left) or "a requirement"
        return "owner", f"the judge reads the meaning of {named} as changed: one question asked"
    if late:
        return "late", LATE
    if any(NO_MODEL in c["what"] for c in left):
        return "held", NO_MODEL
    if left:
        return "fail", "; ".join(f"{c['case']} is still open: {c['what']}" for c in left)
    return "", ""


def _ask_rewording(core: Any, session: str, case: dict[str, Any],
                   rewritten: list[tuple[str, str]]) -> str:
    names = ", ".join(r for r, _ in rewritten)
    text = (f"The automatic fix of iaso's fault {case['id']} would change what a "
            "requirement says: "
            + "; ".join(said for _, said in rewritten) + ". Should the fix change it?")
    asked = {
        "question": text,
        "options": [{"label": "Keep the record as it is (Recommended)",
                     "description": "The fix is not committed; the fault stays open for a "
                                    "fix within what the record says. Recommended: a fix "
                                    "never changes your intent on its own."},
                    {"label": "Change it",
                     "description": "The record is changed as the fix needs and reviewed "
                                    "like any change you ask for."}]}
    _ask(core, session, case, [asked])
    return f"the fix would change {names}: one question asked"


def _ask(core: Any, session: str, case: dict[str, Any], asked: list[dict[str, Any]]) -> None:
    """The first question of a round is the case's own: it reaches the owner from there
    (``caseflow.ask_behaviour``) and the answer takes the case up again (``caseflow.answered``).
    Any further one is about a record of its own."""
    from iaso import caseflow
    from iaso.understand import judge as judges

    kept = debug._update(core.root, [case["id"]], asked=caseflow.ask_of(asked[0], "again"))
    for question in asked[1:] if kept else asked:       # a fault with no case file: as before
        judges.add_question(core, session, question)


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
    changed = set(_changed(wt, _base(wt)))
    srs = sorted({r.id for r in wt_core.index().values() if r.id.startswith("SR-")
                  for link in r.links if (link.target.path or "") in changed})
    if not srs:     # report-01921ec5: no record links the file; its tests name the requirement
        from iaso.verify import markers

        known = wt_core.index()
        srs = sorted({i for rel in changed if rel.endswith(".py") and (wt / rel).is_file()
                      and (tree := markers.parse((wt / rel).read_text(encoding="utf-8")))
                      for _, _, marks in markers.walk_tests(tree, rel) for i in marks
                      if i in known})
    text = f"Fix iaso for debug case {case['id']}: {case.get('detail', '')}"[:200]
    text += (f"\n\nSR: {', '.join(srs)}" if srs else "") + _coauthor(model)
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
        f.write(text)
    from iaso.launcher import repo_hooks_env

    try:    # the one commit of a worker that the repository's own checks must see
        _git(wt, "commit", "-q", "-F", f.name, env=repo_hooks_env())
    finally:
        Path(f.name).unlink(missing_ok=True)


def _model_named(model: str, first: str) -> str:
    """The size of a model named by its own name; ``first`` when it is not listed."""
    return next((o["size"] for o in _larger("haiku", "", None, strict=False)
                 if o["model"] == model), first)


def _limit(exc: Exception) -> str:
    """SR-655: which limit stopped a run (``machine``: usage, disk, a lock; ``time``), or ""."""
    text = str(exc)
    if isinstance(exc, subprocess.TimeoutExpired) or text.startswith("timeout:"):
        return "time"
    # report-1515dad2: only the run's own failure (DispatchError, not the findings of a round)
    # says the host cannot serve
    if (isinstance(exc, DispatchError) and is_infra(text)) or getattr(exc, "errno", 0) == 28 \
            or (text.startswith("git ") and GIT_BUSY.search(text)):
        return "machine"
    return ""


GIT_BUSY = re.compile(r"\.lock'?: File exists|cannot lock ref|No space left on device", re.I)


def _idle(root: Path, row: dict[str, Any], branch: str, pick: str | None) -> Outcome | None:
    """Why no run starts on this case now, or None: it waits on something, or on the owner."""
    from iaso import caseflow

    if held := caseflow.held_by(root, row):
        return Outcome("aside", branch, held)
    if row.get("stopped") and not pick:
        rounds = list(row.get("tried") or [])
        ask = row.get("question")
        return Outcome("waiting" if ask else "aside", branch, "iaso stopped on it; "
                       "a larger model waits for the owner's pick", rounds=rounds, question=ask)
    return None


def _taken(benchmark: dict[str, Any] | None, model: str) -> bool:
    """Whether a run limited to free models may use ``model``."""
    return not (benchmark or {}).get("free_only") or any(
        o["model"] == model for o in _larger("haiku", "", benchmark, strict=False))


def _first_model(cfg: Any, benchmark: dict[str, Any] | None,
                 root: Path | None = None) -> tuple[str, str]:
    """The size and model a case starts on; no model when a free-only run reaches none."""
    from iaso.config import LEVELS, model_of
    from iaso.understand import modelmenu

    first = cfg.understand.repin_model
    if benchmark and (benchmark.get("provider") or benchmark.get("free_only")):
        # a model name counts as sonnet
        up = _larger(first if first in LEVELS else "sonnet", "", benchmark, strict=False)
        if up:
            return up[0]["size"], up[0]["model"]
        if benchmark.get("free_only"):      # never a paid model to start with
            return first, ""
    elif benchmark is None and (owned := modelmenu.pick("fixer", root)):
        return _model_named(owned[1], first), owned[1]  # SR-481: the menu's pick
    return first, model_of(cfg, first)


def _step_to_try(wt: Path, main: str,
                 call: Callable[[], dict[str, Any]]) -> tuple[dict[str, Any], Any]:
    """The checker's answer, given today's main to read, and the test it wrote (or None)."""
    from iaso import caseflow

    branch = _git(wt, "branch", "--show-current").strip()
    _git(wt, "checkout", "-q", "--detach", main)
    try:
        said = call()
        return said, caseflow.test_of(wt, str(said.get("test") or ""))
    finally:
        _undo(wt)
        _git(wt, "checkout", "-q", branch, check=False)     # refused only in a session's copy


def _seen_on(said: dict[str, Any]) -> dict[str, Any]:
    """Whether only the owner's screen shows the case, and where to look."""
    return {"screen": bool(said.get("screen")), "where": str(said.get("where") or "")}


def look_landed(core: Any, wt: Path, row: dict[str, Any], call: Callable[[], dict[str, Any]],
                runner: Runner) -> dict[str, Any]:
    """SR-657: what first failed, tried again on main, where the fix is now: ``{happens, why}``
    and what the checker saw. The case file is only read."""
    from iaso import caseflow

    main = _git(Path(core.root), "rev-parse", "HEAD").strip()
    fails, why = caseflow.recorded(core, row), "its own step"
    screen, seen = bool(row.get("screen")), {}
    if fails is None and not screen:
        keep_round(wt, "round 0: work found in the copy")   # nothing there is lost
        if retry := row.get("retry") or caseflow.added_test(
                Path(core.root), str(row.get("branch") or ""), main):
            here = _git(wt, "branch", "--show-current").strip()
            passes = caseflow.tried_at(wt, main, retry, runner)
            fails, why = None if passes is None else not passes, retry["test"]
            _git(wt, "checkout", "-q", here, check=False)
        else:       # an older case that kept no step
            said, retry = _step_to_try(wt, main, call)
            seen = _seen_on(said)
            screen = seen["screen"]
            if not screen:
                got = caseflow.check(wt, main, row, retry, str(said.get("why") or ""), runner)
                fails, why = {"yes": True, "no": False}.get(got["happens"]), got["why"]
    if fails is None:
        why = "only the owner's screen shows it" if screen else f"it could not be tried: {why}"
        return {**seen, "happens": "cannot", "why": why}
    return {**seen, "happens": "yes" if fails else "no",
            "why": f"{why} {'fails again' if fails else 'passes'} on the landed build "
                   f"({main[:9]})"}


def _confirm(core: Any, wt: Path, row: dict[str, Any], call: Callable[[], dict[str, Any]],
             runner: Runner) -> Outcome:
    """SR-657: the case is confirmed, or opens again with its history. What cannot be tried
    stays landed and says so."""
    got = look_landed(core, wt, row, call, runner)
    state = settle_landed(Path(core.root), row, got)
    return Outcome(state, str(row.get("branch") or ""), got["why"])


def settle_landed(root: Path, row: dict[str, Any], got: dict[str, Any]) -> str:
    import datetime

    case_id = str(row["id"])
    if got["happens"] == "yes":
        debug.reopen(root, case_id, got["why"])
        return "reopened"
    seen = {k: got[k] for k in ("screen", "where") if k in got}
    debug._update(root, [case_id], check={"happens": got["happens"], "why": got["why"]}, **seen)
    if got["happens"] == "cannot":
        return "landed"
    debug.finish(root, case_id, proven=datetime.date.today().isoformat())
    return "confirmed"


def _own_branch(row: dict[str, Any]) -> str:
    return f"debug/{_copy_slug(row)}"


def look(core: Any, wt: Path, row: dict[str, Any], call: Any, runner: Runner) -> dict[str, Any]:
    """SR-653: what today's main says of a case: ``{happens, why, commit}`` with the test that
    fails there (``retry``) and what the checker saw, or ``{same_as, why}`` for an older case
    again. The case file is only read."""
    from iaso import caseflow

    root = Path(core.root)
    main = _git(root, "rev-parse", "HEAD").strip()
    if (fails := caseflow.recorded(core, row)) is not None:
        return {"happens": "yes" if fails else "no", "why": "its own step "
                + ("still fails" if fails else "passes") + " on today's main"}
    keep_round(wt, "round 0: work found in the copy")   # nothing there is lost
    retry, why, seen = row.get("retry"), "", {}
    if not retry:
        older = caseflow.older_open(root, str(row["id"]))
        said, retry = _step_to_try(wt, main, lambda: call(older))
        why, seen = str(said.get("why") or ""), _seen_on(said)
        if (same := str(said.get("same_as") or "")) in older:
            return {"same_as": same, "why": f"the same defect as {same}: it ends with it"}
    got = caseflow.check(wt, main, row, retry, why, runner)
    return {**seen, **got, **({"retry": retry} if retry and got["happens"] == "yes" else {})}


def settle(root: Path, case_id: str, got: dict[str, Any]) -> str:
    """Write what ``look`` found on the case: ``aside`` (an older case again), ``closed`` (it no
    longer fails) or ``""`` (it goes on)."""
    if same := got.get("same_as"):
        debug._update(root, [case_id], duplicate_of=same)
        return "aside"
    debug._update(root, [case_id],
                  check={k: got[k] for k in ("happens", "why", "commit") if k in got},
                  **{k: got[k] for k in ("retry", "screen", "where") if k in got})
    if got["happens"] != "no":
        return ""
    debug.finish(root, case_id, closed=no_longer(got))
    return "closed"


def no_longer(got: dict[str, Any]) -> str:
    return (f"fixed by {got['commit']}" if got.get("commit") else "no longer fails") \
        + f": {got['why']}"


def _check_first(core: Any, wt: Path, row: dict[str, Any], call: Any,
                 runner: Runner) -> tuple[Outcome | None, dict[str, Any]]:
    """SR-653: before any diagnosis, whether the case still fails on main and whether it is an
    older case again: ``(the outcome that ends the run, or None; the check)``."""
    got = look(core, wt, row, call, runner)
    done = settle(Path(core.root), str(row["id"]), got)
    if done:
        why = no_longer(got) if done == "closed" else got["why"]
        return Outcome(done, _git(wt, "branch", "--show-current").strip(), why), got
    return None, {**got, "test": (got.get("retry") or {}).get("test", "")}


def fix(core: Any, case: dict[str, Any], *, rounds: int = 3, fixer: Any = None,
        runner: Runner | None = None, judge: Any = None, diagnoser: Any = None,
        reviewer: Any = None, checker: Any = None, guard: Any = None, pick: str | None = None,
        benchmark: dict[str, Any] | None = None) -> Outcome:
    """One case, as far as it can go now (INT-184): the check (SR-653), the diagnosis and its
    verdict (SR-654), then up to ``rounds`` counted rounds on the usual model, each failure
    recorded with its reason, which decides the next step (SR-655). A case iaso stops on waits
    for the owner's pick of a larger model (SR-656, SR-514): ``pick="<provider>:<model>"`` runs
    one more round there. A ``benchmark`` run (a dict: allowed providers, free_only, provider)
    limits which models are offered and may carry its pick made up front (``next``)."""
    from iaso import caseflow, stale
    from iaso.api import open_core
    from iaso.judgment import waiting_line
    from iaso.progress import _alive

    root = Path(core.root)
    if not _own(root):
        return handle(core, case)
    case_id = str(case["id"])
    saved = next((c for c in debug.all_cases(root) if c["id"] == case_id), {})
    branch = _own_branch({**case, **saved})
    confirming = debug.state(saved) == debug.LANDED if saved else False
    if not confirming and landed(root, branch):     # an earlier fix is in HEAD: nothing to merge
        debug.resolve(root, [case_id])
        debug._update(root, [case_id], branch=branch,
                      landed=_git(root, "rev-parse", "HEAD").strip())
        debug._queue_fix(root, case_id, again=True)     # tried again there, in its turn
        return Outcome("landed", branch, f"already landed: {branch}")
    from iaso.hosts.claude_code import claude_binary, claude_missing

    if claude_binary() is None and fixer is None:   # no work copy for a missing command
        return Outcome("waiting", branch, f"{claude_missing()}; "
                       "the case stays open and runs again when it is found")
    if saved.get("stage") in ("fix", "tests") and saved.get("pid") != os.getpid() \
            and _alive(saved.get("pid")):      # SR-658: every checkout's worker sees every case
        return Outcome("refused", branch, "another worker is fixing this case")
    pick = pick or saved.get("resume_pick") or None     # a resume that was cut off goes on
    if not confirming and (idle := _idle(root, saved, branch, pick)):
        return idle
    if benchmark is None and saved.get("benchmark"):    # a free-only run stays so
        benchmark = saved["benchmark"]
    tried = [str(t) for t in saved.get("tried") or case.get("tried") or []]
    if pick and not _taken(benchmark, model := pick.split(":", 1)[-1]):
        why = f"{model} is not a free model; a free-only run never uses a paid one"
        debug._update(root, [case_id], waiting=why, resume_pick="")
        return Outcome("waiting", branch, why, rounds=tried, question=saved.get("question"))
    theirs = "the session working in its copy"

    def yielded() -> Outcome:       # the job waits and runs again; the case says why
        debug._update(root, [case_id], waiting=theirs)
        return Outcome("waiting", branch, "a session works on this case; it runs again when "
                       "that session has ended", rounds=tried)

    there = _checked_out(root, branch)
    if there is not None and session_in(there):
        return yielded()
    try:
        wt, branch = _worktree(root, case_id, _copy_slug({**case, **saved}))
    except workcopy.Refused as exc:
        return Outcome("refused", branch, str(exc), line=f"iaso: debug: {exc}")
    wt_core = open_core(wt)
    session = stale.current_session(root)
    baseline = {s.link.id for s in core.link_states() if s.state in ("stale", "dangling")}
    own = runner or _runner(wt_core)

    def runner(paths: list[str]) -> tuple[bool, str]:     # type: ignore[misc] # SR-388
        with _out(guard):       # never wait for the heavy lock holding the guard
            got = own(paths)
        if session_in(wt):
            raise TakenOver
        return got

    # SR-388: separate agent runs; the diagnosis and the review are read-only
    def agent(name: str, schema: dict[str, Any], **how: Any) -> FixerDispatcher:
        return FixerDispatcher(agent=name, schema=schema, session=session, root=root, **how)

    fixer = fixer or agent("fixer", FIX_SCHEMA)
    checker = checker or agent("checker", CHECK_SCHEMA)
    diagnoser = diagnoser or agent("diagnoser", DIAGNOSIS_SCHEMA, mode="default", tools=READ_ONLY)
    reviewer = reviewer or agent("reviewer", REVIEW_SCHEMA, mode="default", tools=READ_ONLY)
    evidence = _evidence(core, case)
    from iaso.config import LEVELS, model_of

    cfg = core.config
    models = [{"stage": "evidence", "model": model_of(cfg, cfg.understand.judge_model)}]
    level, model = _first_model(cfg, benchmark, core.root)
    if pick:        # the owner's pick (SR-514); shortcut: its provider is not routed
        model = pick.split(":", 1)[-1]
        level = _model_named(model, cfg.understand.repin_model)
        debug._update(root, [case_id], resume_pick=pick)    # until its round ends: a kill
        #                                                     loses neither the pick nor the round
    elif not model:
        why = "no free model is reachable"
        debug.report(root, case_id, f"{why}. Missing: {why}.")
        return Outcome("reported", branch, why, rounds=tried)
    # report-1515dad2: the findings and the cause survive any wait, so a run goes on at the
    # round it stopped at
    start = len(tried) + 1
    last = start if pick else max(rounds, start)
    cause: dict[str, str] | None = saved.get("cause") or None
    end = ""        # what the case's stage reads once this run ends
    after: dict[str, Any] = {}      # what else the case file says then

    def stage(call: Any, name: str, n: int, **given: Any) -> Any:
        models.append({"stage": f"round {n} {name}" if n else name, "level": level,
                       "model": model})
        debug._update(root, [case_id], models=models)   # SR-328: the model per stage
        with _out(guard):
            said = call(round=n, case=case, worktree=wt, model=model, previous=list(tried),
                        **given)
        if session_in(wt):
            raise TakenOver
        return said

    def limited(kind: str, why: str) -> Outcome:
        """SR-655: a limit is waited for and never counted; the same time limit twice in a row
        is the same failure twice, so it stops the case."""
        text = f"{why}; not counted as a round"
        if kind == "time" and caseflow.same_failure(str(saved.get("limit") or ""), why):
            tried.append(text)
            return stop(why)
        after.update(waiting=f"the limit it met: {why}", limit=why)
        return Outcome("waiting", branch, f"{text}, the case stays open and runs again when it "
                       "is gone", rounds=tried)

    def stop(why: str) -> Outcome:
        """SR-656: no more runs before the owner's pick; the chooser is saved in the case file,
        and asked with the other stopped cases at the owner's next turn."""
        row = {**saved, **case, "tried": tried, "level": level, "model": model}
        ask = caseflow.question([row], benchmark)
        nxt = LEVELS[LEVELS.index(level) + 1] if level in LEVELS[:-1] else None
        word = (f"no larger model is set: the {nxt} size names {model} too"
                if nxt and model_of(cfg, nxt) == model else f"the rounds on {model} failed")
        if ask is None:     # SR-514 EX-3: said, and no defect report
            word = f"{word} and no larger model is reachable here"
        after.update(stopped=True, question=ask, waiting="" if ask else caseflow.NO_LARGER,
                     level=level, model=model, benchmark=benchmark, resume_pick="", limit="")
        return Outcome("waiting" if ask else "owner", branch,
                       f"{word}: {why}. The attempts are commits on {branch}", rounds=tried,
                       question=ask)

    if confirming:
        with _job_env():
            try:
                return _confirm(core, wt, saved, lambda: stage(
                    checker, "check", 0, evidence=evidence, older_cases={}), runner)
            except TakenOver:
                return yielded()
            except Exception as exc:  # noqa: BLE001 - a check that breaks confirms nothing
                if _limit(exc):
                    return Outcome("waiting", branch, str(exc))
                debug._update(root, [case_id], check={"happens": "cannot", "why": str(exc)[:300]})
                return Outcome("landed", branch, f"it could not be tried: {exc}")
    with _job_env():
        n = 0
        try:
            debug._update(root, [case_id], stage="fix", round=start, pid=os.getpid(), on=None,
                          duplicate_of=None, asked=None, waiting="", question=None)
            checked = saved.get("check")
            if not (checked or tried or pick):
                try:
                    done, checked = _check_first(
                        core, wt, saved or case, lambda older: stage(
                            checker, "check", 0, evidence=evidence, older_cases=older), runner)
                except Exception as exc:  # noqa: BLE001 - a check that breaks closes nothing
                    if kind := _limit(exc):
                        return limited(kind, str(exc))
                    done, checked = None, {"happens": "cannot",
                                           "why": f"{type(exc).__name__}: {exc}"[:300]}
                    debug._update(root, [case_id], check=checked)
                if done:
                    return done
            retry = next((c for c in debug.all_cases(root) if c["id"] == case_id),
                         {}).get("retry")
            if retry:       # the check's failing test, ready for the fixer
                checked = {**(checked or {}), "test": retry["test"]}
            for n in range(start, last + 1):
                debug._update(root, [case_id], stage="fix", round=n)
                if n > start:       # an unattended run's pick made up front (SR-514, SR-545)
                    pre = (benchmark or {}).get("next")
                    if pre is None and benchmark is not None:
                        from iaso.settingspane import self_fix

                        pre = self_fix()
                    up = _larger(level, model, benchmark) if pre == "up" else []
                    if pre == "up" and not up:
                        return stop(tried[-1])
                    if pre in ("up", "stay"):
                        if up:
                            level, model = up[0]["size"], up[0]["model"]
                        moved = (f"moved up to {up[0]['provider']}:{model}" if up
                                 else f"stays on {model}")
                        models.append({"stage": f"round {n} model", "level": level,
                                       "model": model, "by": f"the run's pre-pick: {moved}"})
                        debug._update(root, [case_id], models=models)
                        print(f"iaso: debug case {case_id}: round {n} {moved} "
                              "(the run's pre-pick)")
                why_not = ""        # what the review says went wrong
                try:
                    slip = ""
                    if cause is None:
                        before, found = _staged(wt), _tree(wt)
                        said = stage(diagnoser, "diagnosis", n, evidence=evidence, check=checked)
                        if _staged(wt) != before:   # DEC-777: the stage's slip, not the fix's
                            _undo(wt, found)
                            slip = ("the read-only diagnosis changed a file; the change was "
                                    "undone")
                        verdict = caseflow.verdict_of(said)
                        if verdict and verdict != "fixable":
                            end, text = caseflow.set_aside(root, case, said)
                            end, state = ("owner", "owner") if end == "owner" else ("", "aside")
                            return Outcome(state, branch, text, rounds=tried)
                        if verdict:
                            cause = {"cause": str(said.get("cause") or ""),
                                     "path": str(said.get("path") or "")}
                            debug._update(root, [case_id], cause=cause)
                    state, why, note, test = "", "", slip, ""
                    if cause is None:       # SR-654 EX-5: no fixer runs on it
                        state, why = "fail", "the diagnosis gave no usable verdict"
                    else:
                        before = begun = _staged(wt)    # a held or cut run left its work
                        if retry and caseflow.put(wt, retry):
                            before = _staged(wt)
                        got = stage(fixer, "fix", n, evidence=evidence, diagnosis=cause,
                                    check=checked)
                        test = str(got.get("test") or "")
                        if not begun and _staged(wt) == before:     # SR-655 EX-5
                            state, why = "fail", "the fixer changed no file"
                        elif not test:
                            state, why = "fail", "the fixer named no test"
                        else:
                            note = _noted(slip, _put_back(core, wt, case))
                            wt_core.store.invalidate()  # the fixer edits files, not this core
                    if not state:
                        seen = stage(reviewer, "review", n, cause=cause,
                                     change=_staged(wt, _base(wt)), records=_touched(wt_core, wt))
                        if not seen.get("ok"):
                            why_not = str(seen.get("why") or "wrong-fix")
                            state, why = "fail", "the review found: " + "; ".join(
                                map(str, seen.get("findings") or ["it is not ok"]))
                    if not state:
                        debug._update(root, [case_id], stage="tests")
                        state, why = _verify(core, wt_core, wt, test, runner, judge, baseline,
                                             session, case)
                    why = _noted(note, why)
                    if not state:       # a refused commit fails the round with its cause
                        retry = retry or caseflow.test_of(wt, test)
                        _commit(wt, wt_core, case, model)
                except Exception as exc:  # noqa: BLE001 - a round that crashes is a failed round
                    if kind := _limit(exc):
                        return limited(kind, str(exc))
                    state, why = "fail", f"{type(exc).__name__}: {exc}"
                kept = _git(wt, "rev-parse", "HEAD").strip()
                if state == "owner":
                    end = "owner"
                    keep_round(wt, f"round {n} asks the owner: {why}")   # SR-326 EX-3, SR-534
                    _take_out(wt, kept, f"round {n} taken out: the owner decides on it")
                    after.update(tried=[*tried, f"round {n}: {why}"])
                    return Outcome("owner", branch, why, rounds=tried)
                if state == "held":
                    end = "held"
                    line = waiting_line(root, "self-debug", why) or ""
                    return Outcome("held", branch, why, line, tried)
                if state == "late":
                    return limited("time", why)
                if not state:       # DEC-317: ready to land
                    after.update(branch=branch, waiting="", question=None, tried=[], cause=None,
                                 resume_pick="", benchmark=None, stopped=False, limit="",
                                 retry=retry, held="",
                                 reviewed=caseflow.change_of(root, "HEAD", branch))
                    debug.resolve(root, [case_id])
                    return Outcome("fixed", branch, _noted(f"fixed on {branch}", why),
                                   rounds=tried)
                tried.append(f"round {n}: {why}")
                if why_not in ("wrong-cause", "not-here"):  # diagnosed again before any fix
                    cause = None
                debug._update(root, [case_id], tried=tried, cause=cause, limit="",
                              failed=why_not or "wrong-fix")
                keep_round(wt, f"round {n} failed: {why}")   # SR-534: a failed round is a commit
                if cause is None:
                    _take_out(wt, kept, f"round {n} taken out: it fixed the wrong cause")
                if len(tried) > 1 and caseflow.same_failure(tried[-1], tried[-2]):
                    return stop(f"the same failure twice: {tried[-1]}")
            return stop(tried[-1])
        except TakenOver:
            return yielded()
        finally:
            debug._update(root, [case_id], stage=end, round=0, pid=0, **after)


def handle(core: Any, case: dict[str, Any]) -> Outcome:
    """SR-327, SR-660: outside iaso's own repository a defect of iaso goes, stripped, to iaso's
    checkout named in the owner's settings, and through the same flow there; else it ends with a
    defect report. The repository itself is never written."""
    from iaso import elsewhere

    if new := elsewhere.pass_on(core.root, case):
        text = f"passed on to IASO's own checkout as {new}"
        return Outcome("passed", detail=text, line=f"iaso: debug: {case['id']}: {text}")
    return report_elsewhere(core, case)


def report_elsewhere(core: Any, case: dict[str, Any]) -> Outcome:
    """SR-327: the defect report for the agent (the case, iaso's log entry, the repro, what
    is missing), nothing changed. When this machine's owner turned posting on and gh is there,
    one issue per case carries what ``elsewhere.stripped`` lets through, its url kept on the
    case."""
    import shutil

    from iaso import elsewhere
    from iaso.judgment import notice_once

    root = Path(core.root)
    missing = applies(core) or "the fix did not run"
    repro = "iaso debug run" + (f" {case['target']}" if case.get("kind") == "stale-refused" else "")
    text = (f"Defect in iaso, case {case['id']} ({case['kind']}): {case.get('detail', '')}\n"
            f"Log entry: {case.get('log') or '(none)'}\nRepro: {repro}\n")
    debug.report(root, case["id"], text + f"Missing: {missing}")
    line = notice_once(root, f"selfdebug:{missing}", f"iaso: self-debug: {missing}; "
                       "the defect is reported, nothing was changed") or ""
    gh = shutil.which("gh")
    if gh and not case.get("issue") and elsewhere.posts() \
            and (what := elsewhere.stripped(case)) is not None:
        done = subprocess.run(
            [gh, "issue", "create", "-R", ISSUES_REPO, "--title",
             f"iaso defect: {what['kind']} {what['target']}", "--body-file", "-"],
            input=f"{what['detail']}\n\n{what['log']}\n", capture_output=True, text=True,
            encoding="utf-8")
        if done.returncode == 0 and done.stdout.strip():
            debug._update(root, [case["id"]], issue=done.stdout.strip().splitlines()[-1])
    return Outcome("reported", detail=text + f"Missing: {missing}", line=line)
