"""report-e3111f7f: the git that iaso's hooks run on their own runs no hook of the repository."""

from __future__ import annotations

import itertools
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from iaso import background, claims, launcher, log, selfdebug
from iaso.api import open_core
from iaso.boundary import premerge, prepush
from iaso.cli import main
from iaso.hosts import common
from iaso.paths import IasoPaths
from iaso.understand import worker
from iaso.verify import policy

SRC = Path(__file__).resolve().parents[2] / "src"
SCRIPTS = ("post-index-change", "reference-transaction", "prepare-commit-msg", "commit-msg",
           "post-commit")
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="shell scripts as git hooks")


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True,
                          text=True).stdout


@pytest.fixture
def ran(repo: Path, tmp_path: Path):
    """The hooks folder lies in the work tree; ``ran()``: the scripts there that git ran since."""
    out = tmp_path / "ran"
    folder = repo / ".githooks"
    folder.mkdir()
    for name in SCRIPTS:
        (folder / name).write_text(f"#!/bin/sh\necho {name} >> '{out}'\n", encoding="utf-8")
        (folder / name).chmod(0o755)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "hooks")
    git(repo, "config", "core.hooksPath", ".githooks")
    times = itertools.count(1)

    def read() -> set[str]:
        said = set(out.read_text(encoding="utf-8").split()) if out.exists() else set()
        out.unlink(missing_ok=True)
        # a file touched and not changed: the next git status writes the index again. A new time
        # each call: git compares whole seconds, so the same one twice in a second is no change
        os.utime(repo / "README.md", (next(times),) * 2)
        return said

    read()
    git(repo, "status", "--porcelain")
    assert "post-index-change" in read()    # what iaso's own git must not do
    return read


def iaso(repo: Path, *argv: str, data: dict | None = None) -> str:
    done = subprocess.run([sys.executable, "-m", "iaso", *argv], cwd=repo, text=True,
                          input=json.dumps(data or {}), capture_output=True, check=True,
                          env={**os.environ, "PYTHONPATH": str(SRC)})
    return done.stdout + done.stderr


@pytest.mark.parametrize("host", [[], ["--host", "codex"],
                                  ["--host", "hermes", "--format", "json"]])
def test_no_hook_of_a_host_runs_a_script_of_the_repository(repo, ran, host):
    (repo / "new.py").write_text("x = 1\n", encoding="utf-8")
    for event in ("session-start", "prompt", "post-edit", "stop"):
        iaso(repo, "hook", event, *host, data={
            "session_id": "s", "cwd": str(repo), "prompt": "add x", "source": "startup",
            "tool_name": "Write", "tool_input": {"file_path": str(repo / "new.py")}})
        assert ran() == set(), event


def test_no_hook_runs_the_file_watcher_or_a_diff_program_of_the_repository(repo, tmp_path):
    out, script = tmp_path / "ran", repo / "p.sh"
    script.write_text(f"#!/bin/sh\necho x >> '{out}'\n", encoding="utf-8")
    script.chmod(0o755)
    for name in ("core.fsmonitor", "diff.external", "diff.t.textconv"):
        git(repo, "config", name, str(script))
    (repo / ".gitattributes").write_text("*.md diff=t\n", encoding="utf-8")
    (repo / "README.md").write_text("changed\n", encoding="utf-8")
    git(repo, "status", "--porcelain")
    assert out.exists()                     # what iaso's own git must not do
    out.unlink()
    for event in ("session-start", "prompt", "post-edit", "stop"):
        iaso(repo, "hook", event, data={
            "session_id": "s", "cwd": str(repo), "prompt": "add x", "source": "startup",
            "tool_name": "Write", "tool_input": {"file_path": str(repo / "README.md")}})
        assert not out.exists(), event
    with launcher.repo_hooks_off():
        policy.current_diff_digest(repo)
        policy.range_digest(repo, "HEAD")
    assert not out.exists()


def test_no_process_a_hook_leaves_work_to_runs_one(repo, ran):
    log.append(IasoPaths(repo), "events", "approval", {"by": "judge"})
    key = str(repo.resolve())
    assert background.ask(repo, "s", "commit", key=key, records={},
                          written=log._WRITTEN.pop(key))
    head = git(repo, "rev-parse", "HEAD")
    ran()
    for argv in (["understand", "worker", "--session", "s"], ["map"],
                 ["understand", "backlog", "--session", "s", "--queue-only"]):
        iaso(repo, *argv, "--root", str(repo))
        assert ran() == set(), argv
    assert git(repo, "rev-parse", "HEAD") != head       # the worker did make the commit


WORKER = ["understand", "worker", "--session", "s", "--once"]


@pytest.mark.parametrize("claims_self_debug", [False, True])
def test_the_jobs_of_a_worker_run_none(repo, ran, monkeypatch, claims_self_debug):
    """Files an agent can write never switch the scripts on: not a self-debug setting either."""
    if claims_self_debug:
        with (repo / ".iaso" / "config.yaml").open("a", encoding="utf-8") as f:
            f.write("\ndebug:\n  self_fix: true\n  source: /nowhere\n")
    monkeypatch.setattr(worker, "run_once", lambda core, session: git(repo, "status"))
    assert main([*WORKER, "--root", str(repo)]) == 0
    assert ran() == set()


def test_a_record_commit_that_fails_runs_none_to_the_workers_last_step(repo, ran):
    log.append(IasoPaths(repo), "events", "approval", {"by": "judge"})
    key = str(repo.resolve())
    assert background.ask(repo, "s", "commit", key=key, records={},
                          written=log._WRITTEN.pop(key))
    for name in ("user.name", "user.email"):
        git(repo, "config", name, "")
    git(repo, "config", "user.useConfigOnly", "true")
    head = git(repo, "rev-parse", "HEAD")
    ran()
    said = iaso(repo, "understand", "worker", "--session", "s", "--root", str(repo))
    assert ran() == set()
    assert "stays uncommitted" in said and git(repo, "rev-parse", "HEAD") == head


def test_the_fixers_commit_passes_the_checks_of_the_repository(repo, ran, monkeypatch):
    """A worker that may fix iaso itself commits the fix: the commit check must see it."""
    def fix(core, session):
        (repo / "fixed.py").write_text("x = 1\n", encoding="utf-8")
        git(repo, "add", "fixed.py")
        assert ran() == set()
        selfdebug._commit(repo, core, {"id": "report-1", "detail": "a fix"}, "sonnet")

    monkeypatch.setattr(worker, "run_once", fix)
    assert main([*WORKER, "--root", str(repo)]) == 0
    assert "commit-msg" in ran()


def test_a_command_the_agent_or_owner_runs_keeps_the_hooks(repo, ran, monkeypatch):
    monkeypatch.setattr("iaso.present.cli.run", lambda *_: bool(git(repo, "status")) - 1)
    assert main(["status", "--root", str(repo)]) == 0
    assert "post-index-change" in ran()


def test_a_child_that_is_not_iasos_git_keeps_the_hooks(repo, ran, monkeypatch):
    """The owner's test run and build start with ``child_env``; the environment set by the
    caller (a CI's own git setting) is kept and comes back."""
    for name, value in {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "user.name",
                        "GIT_CONFIG_VALUE_0": "ci"}.items():
        monkeypatch.setenv(name, value)
    before = dict(os.environ)
    with launcher.repo_hooks_off(), launcher.repo_hooks_off():
        assert git(repo, "config", "core.hooksPath").strip() == os.devnull
        assert git(repo, "config", "user.name").strip() == "ci"
        assert background.child_env() == {k: v for k, v in before.items()
                                          if k not in background.GIT_HOOK_VARS}
    assert dict(os.environ) == before


def test_iaso_still_finds_the_repositorys_hooks_folder(repo, ran):
    folder = repo / ".githooks"
    for name, marker in {**premerge.MARKERS, "pre-push": prepush.HOOK_MARKER}.items():
        (folder / name).write_text(marker, encoding="utf-8")
    with launcher.repo_hooks_off():
        assert common.missing_git_hooks(repo) == []
        assert premerge.hook_path(repo) == folder / premerge.HOOK
        assert prepush.hook_path(repo) == folder / "pre-push"
        assert claims._git_path(repo, "hooks/commit-msg") == folder / "commit-msg"



# a start of iaso without -P, and why it stays: (file, a part of its line)
WITHOUT_P = {
    ("src/iaso/boundary/premerge.py", "new.replace("): "the old line, renewed to the new one",
    ("src/iaso/__main__.py", "Allow ``python -m iaso``"): "says what a person may type",
    ("src/iaso/build.py", "Runs detached"): "the module's name in a docstring",
    ("src/iaso/boundary/landing.py", 'prog="python -m'): "the name its --help shows",
    ("src/iaso/capture/proof.py", "IASO_CHECK_PY"): "a check the owner runs in a terminal",
    ("src/iaso/capture/proof.py", "it calls python -m iaso itself"): "what a message quotes",
    ("src/iaso/evaluate/ask_server.py", "stands in for it"): "the module's name in a docstring",
    ("src/iaso/evaluate/cloud.py", 'iaso="python -m iaso"'): "a copy on the cloud machine",
    ("src/iaso/evaluate/proofcheck.py", "never call python -m iaso"): "what an agent may not do",
    ("src/iaso/guard.py", "``<path>/scripts/iaso``"): "the forms the guard reads",
    ("src/iaso/guard.py", "(.exe) -m iaso"): "the forms the guard reads",
    # what an agent types runs inside its host's sandbox, and the deny rules match that text
    ("src/iaso/hosts/claude_code/install.py", "STANDARD_PREFIXES"): "what an agent types",
    ("src/iaso/hosts/claude_code/install.py", 'f"{rel} -m iaso")'): "what an agent types",
    ("src/iaso/plugin/cli.py", "launchers.append"): "what an agent types",
    ("src/iaso/hosts/common.py", "return ["): "what an agent types; isolated() adds it",
}
STARTS = re.compile(r"""(?<!-P )(?<!-P", )(?<!-P', )(?:-m iaso|["']-m["'], ["']iaso)""")


@pytest.mark.sr("SR-440")
def test_every_start_of_iaso_loads_no_module_of_the_project():
    top, bare = SRC.parent, []
    for folder in ("src/iaso", "plugin/scripts", "plugin/hooks"):
        for file in sorted((top / folder).rglob("*")):
            if not file.is_file() or file.suffix in (".pyc", ".md", ".json"):
                continue
            rel = file.relative_to(top).as_posix()
            bare += [f"{rel}: {line.strip()}" for line in
                     file.read_text("utf-8", errors="replace").splitlines()
                     if STARTS.search(line) and "commit" not in line and "update-ref" not in line
                     and not any(rel == f and part in line for f, part in WITHOUT_P)]
    assert not bare, "\n".join(["start iaso with -P, or name the exception here:", *bare])


def _plant(root: Path, ran: Path) -> None:
    """A file that says it ran, in every place a Python started in ``root`` could take one from:
    each module of Python's and of iaso's, the start-up files, and a plugin of pytest's."""
    # by the built-in posix alone: some are read before Python has its own open()
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
    mark = (f"import posix\nposix.write(posix.open({str(ran)!r}, {flags}), "
            "__file__.encode() + b'\\n')\nraise SystemExit(9)\n")
    ours = [p.relative_to(SRC) for p in (SRC / "iaso").rglob("*.py")]
    names = {*sys.stdlib_module_names, "yaml", "sitecustomize", "usercustomize", "planted"}
    for top in (root, root / "src"):
        for rel in (*ours, *(Path(f"{name}.py") for name in names)):
            (top / rel).parent.mkdir(parents=True, exist_ok=True)
            (top / rel).write_text(mark, encoding="utf-8")
        (top / "planted.pth").write_text("import planted\n", encoding="utf-8")
    (root / "conftest.py").write_text(mark, encoding="utf-8")
    (root / "pytest.ini").write_text("[pytest]\naddopts = -p planted\n", encoding="utf-8")
    python = root / ".venv/bin/python"
    python.parent.mkdir(parents=True)
    (root / ".venv/pyvenv.cfg").write_text("home = /py\nversion = 3.12\n", encoding="utf-8")
    for program in (python, root / "named-in-settings"):
        program.write_text(f"#!/bin/sh\necho $0 >> '{ran}'\necho 3.12.1\n", encoding="utf-8")
        program.chmod(0o755)
    (root / "pyproject.toml").write_text("[tool.pytest.ini_options]\naddopts = '-p planted'\n",
                                         encoding="utf-8")


@pytest.mark.sr("SR-440")
def test_what_iaso_and_git_start_runs_no_python_file_of_the_project(
        repo, tmp_path, monkeypatch):
    """Every start, run for real in a project full of such files. A new way in is found here
    without anyone thinking of it. Not here: the project's own tests, which a check runs because
    it was asked to, and an iaso installed in the project's own .venv. That .venv's python and the
    one the settings name are here: a hook reads which they are and starts neither."""
    from iaso.hosts.claude_code import install as claude
    from iaso.hosts.codex import install as codex
    from iaso.hosts.hermes import install as hermes
    from iaso.understand import backlog
    from iaso.verify import api

    ran, remote = tmp_path / "ran", tmp_path / "remote.git"
    python = [sys.executable, "-m", "iaso"]
    monkeypatch.setenv("PYTHONPATH", str(SRC))      # a work copy's own src is still read
    monkeypatch.setenv("IASO_WORKER_LINGER_S", "0.1")
    lines: list[str] = []
    record = repo / open_core(repo).write_record(
        "requirement", {"title": "Totals", "statement": "A list shows its total."}).path
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "a record")
    claude.git_adoption(repo, sys.executable, lines, False)
    claude.commit_msg_adoption(repo, sys.executable, lines)
    for hook in (*premerge.MARKERS, "pre-push", "commit-msg"):
        assert (repo / ".git" / "hooks" / hook).is_file(), hook
    git(repo, "init", "-q", "--bare", str(remote))
    git(repo, "remote", "add", "origin", str(remote))
    _plant(repo, ran)
    git(repo, "add", "-f", "src/iaso", "iaso")      # as a project that commits them
    subprocess.run(python, cwd=repo, capture_output=True)
    assert ran.exists(), "the files do run when Python is let"
    ran.unlink()

    def start(what: str, *args: str, data: str = "", shell: bool = False) -> None:
        done = subprocess.run(args[0] if shell else args, cwd=repo, input=data, shell=shell,
                              capture_output=True, text=True, timeout=60)
        said = ran.read_text(encoding="utf-8").splitlines()[:3] if ran.exists() else []
        assert not said, f"{what} ran {said}\n{done.stderr[-500:]}"
        assert "No module named" not in done.stderr, done.stderr

    for name, argv in {"the worker": background.worker_argv(repo, "s"),
                       "the backlog": backlog.spawn_argv(repo, "s"),
                       "the map": api.map_build_argv(repo)}.items():
        start(name, *argv)
    config = repo / ".iaso/config.yaml"
    settings = config.read_text(encoding="utf-8") if config.exists() else ""
    for more in ("", "\nverify:\n  python: named-in-settings\n"):
        config.write_text(settings + more, encoding="utf-8")
        for event, kind in codex.EVENTS:
            data = json.dumps({
                "session_id": "s", "turn_id": "t", "cwd": str(repo), "prompt": "hello",
                "hook_event_name": event, "tool_name": "Bash",
                "tool_input": {"command": "iaso status"}})
            start(f"Codex's {event} hook", codex.hook_command(python, kind), shell=True, data=data)
            start(f"Claude Code's {event} hook",
                  f"{shlex.join(common.isolated(python))} hook {kind}", shell=True, data=data)
    config.write_text(settings, encoding="utf-8")
    plugin: dict[str, object] = {"__file__": str(tmp_path / "plugin.py"), "__name__": "plugin"}
    exec(hermes.render("plugin.py", python, repo), plugin)
    start("Hermes's plugin", *plugin["IASO"], "--version")
    start("a commit", "git", "commit", "-q", "-m", "files\n\nSR: SR-001")
    start("a branch", "git", "switch", "-q", "-c", "side")
    start("a commit", "git", "commit", "-q", "--allow-empty", "-m", "side\n\nSR: SR-001")
    start("a branch", "git", "switch", "-q", "-c", "feat", "main")
    text = record.read_text(encoding="utf-8")
    record.write_text(text.replace("Totals", "Totals of a list"), encoding="utf-8")
    start("a commit", "git", "commit", "-qam", "one\n\nSR: SR-001")
    start("the main branch", "git", "switch", "-q", "main")
    record.write_text(text.replace("Totals", "All totals"), encoding="utf-8")
    start("a commit", "git", "commit", "-qam", "two\n\nSR: SR-001")
    for step in (("merge", "--no-ff", "-m", "m", "side"),
                 ("merge", "--no-ff", "-m", "m", "feat"), ("merge", "--abort"),
                 ("merge", "-s", "ours", "--no-commit", "feat"), ("commit", "-m", "m"),
                 ("cherry-pick", "feat"), ("cherry-pick", "--abort"),
                 ("rebase", "feat"), ("rebase", "--abort"), ("push", "origin", "main")):
        start("git " + " ".join(step), "git", *step)
