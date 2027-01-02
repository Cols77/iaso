"""SR-740: the writes a sandboxed command has iaso's worker make in git's folder. An
agent in the sandbox can leave any request there, so each of these tries what it could ask for."""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from ids.gitrepo import add_worktree, make_repo, run_git

from iaso import gitfolder, ideas, ids, links, log, workcopy
from iaso.api import open_core
from iaso.awareness import gitfiles
from iaso.cli import main
from iaso.normalize import canonical_json
from iaso.paths import IasoPaths

pytestmark = [pytest.mark.sr("SR-740"),
              pytest.mark.skipif(os.name == "nt", reason="Codex's sandbox of a POSIX system")]
PIN = "sha256:" + "a" * 64
IDEA = {"text": "colours", "why": "w", "loop": "", "priority": "next", "reason": "r"}
LATER = {"idea": "colours", "why": "w"}
COPY = {"kind": "fix", "slug": "x", "branch": "fix/x", "serves": {"session": "s1"}}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = make_repo(tmp_path / "r")
    (root / "greet.py").write_text("print('hello')\n", encoding="utf-8")
    run_git(root, "add", "greet.py")
    run_git(root, "commit", "-q", "-m", "greet")
    gitfolder.turn_on(root)
    return root


def ask(root: Path, raw: Any, name: str = "0" * 32) -> Path:
    """Leave a request as any program of the sandbox can, whatever iaso's own client allows."""
    folder = IasoPaths(root).cache / gitfolder.ASKS
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.json"
    path.write_text(raw if isinstance(raw, str) else json.dumps(raw), encoding="utf-8")
    return path


def answer(root: Path, name: str = "0" * 32) -> dict[str, Any]:
    return json.loads((root / ".git" / gitfolder.ANSWERS / f"{name}.json").read_text("utf-8"))


def served(root: Path, what: str, **data: Any) -> dict[str, Any]:
    for old in (root / ".git" / gitfolder.ANSWERS).glob("*.json"):
        old.unlink()
    ask(root, {"what": what, "data": data})
    gitfolder.serve(root, root / ".git")
    return answer(root)


def state(root: Path) -> tuple[Any, ...]:
    """Git's folder but for the answers, the objects and the index git may refresh."""
    git = root / ".git"
    return sorted((p.relative_to(git).as_posix(), p.read_bytes()) for p in git.rglob("*")
                  if p.is_file() and p.relative_to(git).parts[0] not in (
                      gitfolder.ANSWERS, "objects", "index")),


def project(root: Path) -> list[tuple[str, bytes]]:
    return sorted((p.relative_to(root).as_posix(), p.read_bytes()) for p in root.rglob("*")
                  if p.is_file() and ".git" not in p.relative_to(root).parts
                  and "cache" not in p.parts)


@pytest.mark.parametrize("raw", [
    "not json", "[]", "{}", {"what": "ids"},
    {"what": "run", "data": {"command": "id"}},
    {"what": "update-ref", "data": {"args": ["refs/heads/main", "HEAD"]}},
    {"what": "commit", "data": {"files": {"greet.py": "x"}}},
    {"what": "ids", "data": {"counts": {"requirement": 1}, "high": {}}, "env": {"A": "b"}},
    {"what": "ids", "data": {"counts": {"requirement": 1}, "high": {}, "root": "/"}},
    {"what": "ids", "data": {"counts": {"requirement": 51}, "high": {}}},
    {"what": "ids", "data": {"counts": {"requirement": True}, "high": {}}},
    {"what": "ids", "data": {"counts": {"requirement": -1}, "high": {}}},
    {"what": "ids", "data": {"counts": {"toString": 1}, "high": {}}},
    {"what": "ids", "data": {"counts": {"requirement": 1}, "high": {"SR": 10**9}}},
    {"what": "ids", "data": {"counts": {"requirement": 1}, "high": {"../SR": 1}}},
    {"what": "pin", "data": {"pin": "../../config", "text": "x"}},
    {"what": "pin", "data": {"pin": PIN, "text": None}},
    {"what": "ideas", "data": {"ideas": [{**IDEA, "by": "owner"}]}},
    {"what": "ideas", "data": {"ideas": [{**IDEA, "said": {"digest": "d"}}]}},
    {"what": "ideas", "data": {"ideas": [{**IDEA, "priority": "owner"}]}},
    {"what": "ideas", "data": {"ideas": [{**IDEA, "why": ["x"]}]}},
    {"what": "put_off", "data": {"items": [LATER], "loop": "../x", "replaces": []}},
    {"what": "put_off", "data": {"items": [LATER], "loop": "INT-001", "replaces": ["x"]}},
    {"what": "put_off", "data": {"items": [{**LATER, "by": "owner"}], "loop": "INT-001",
                                 "replaces": []}},
])
def test_only_a_named_write_with_plain_data_is_made(repo: Path, raw: Any) -> None:
    before = state(repo)
    ask(repo, raw)
    assert gitfolder.serve(repo, repo / ".git") == 1
    assert set(answer(repo)) == {"no"}
    assert state(repo) == before


@pytest.mark.parametrize("change", [
    {"kind": "../fix"}, {"kind": "-f"}, {"slug": "../../../x"}, {"slug": "/tmp/x"}, {"slug": ""},
    {"slug": "a b"}, {"slug": "x\n"}, {"branch": "--force"}, {"branch": "-d"}, {"branch": ""},
    {"branch": "../main"}, {"branch": "a..b"}, {"branch": "@{-1}"}, {"branch": "x.lock"},
    {"branch": "/abs"}, {"branch": "main"}, {"branch": ["--force"]},
    {"serves": {"a": {"b": 1}}}, {"serves": []}, {"serves": {"a": "x" * 2000}},
])
def test_a_name_that_leads_out_makes_no_work_copy(repo: Path, change: dict[str, Any]) -> None:
    before, files = state(repo), project(repo)
    assert set(served(repo, "copy", **{**COPY, **change})) == {"no"}
    assert (state(repo), project(repo)) == (before, files)


def test_a_request_is_a_small_plain_file(repo: Path, tmp_path: Path) -> None:
    good = json.dumps({"what": "ids", "data": {"counts": {"requirement": 1}, "high": {}}})
    (tmp_path / "elsewhere").write_text(good, encoding="utf-8")
    folder = ask(repo, good, "1" * 32).parent
    (folder / f"{'1' * 32}.json").unlink()
    (folder / f"{'1' * 32}.json").symlink_to(tmp_path / "elsewhere")
    os.mkfifo(folder / f"{'2' * 32}.json")      # opened plainly, it would hold the worker up
    (folder / f"{'3' * 32}.json").mkdir()
    ask(repo, good + " " * gitfolder.LARGEST, "4" * 32)
    ask(repo, good, "..%2f" + "5" * 27)         # a name that is not an id is not looked at
    os.utime(ask(repo, good, "6" * 32), (1, 1))     # left behind long ago
    assert gitfolder.serve(repo, repo / ".git") == 4
    assert all("no" in answer(repo, n * 32) for n in "1234")
    assert run_git(repo, "for-each-ref", "refs/iaso") == ""


def test_git_runs_no_program_of_the_project(repo: Path, tmp_path: Path) -> None:
    ran = tmp_path / "ran"
    script = repo / "hooks" / "x"
    script.parent.mkdir()
    script.write_text(f"#!/bin/sh\necho ran >> '{ran}'\n", encoding="utf-8")
    script.chmod(0o755)
    for hook in ("reference-transaction", "post-checkout", "post-index-change"):
        (script.parent / hook).symlink_to("x")
    (repo / ".gitattributes").write_text("* filter=x\n", encoding="utf-8")
    run_git(repo, "add", ".gitattributes")
    run_git(repo, "commit", "-q", "-m", "a")
    for key, value in {"core.hooksPath": "hooks", "core.fsmonitor": str(script),
                       "filter.x.smudge": str(script), "filter.x.clean": str(script)}.items():
        run_git(repo, "config", key, value)
    assert "yes" in served(repo, "ids", counts={"requirement": 1}, high={})
    assert "yes" in served(repo, "pin", pin=PIN, text="x")
    assert "yes" in served(repo, "copy", **COPY)
    assert not ran.exists()
    run_git(repo, "update-ref", "refs/x", "HEAD")       # the script does run for other writers
    assert ran.exists()


def test_a_configuration_of_the_project_stops_every_write(repo: Path) -> None:
    (repo / "mine.cfg").write_text("[core]\n\tpager = x\n", encoding="utf-8")
    run_git(repo, "config", "include.path", "../mine.cfg")
    said = served(repo, "ids", counts={"requirement": 1}, high={})
    assert "mine.cfg" in said["no"]


def test_git_never_runs_in_the_copy_that_asks(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An agent can point a work copy's .git file at a configuration of its own."""
    other, folders = add_worktree(repo, tmp_path / "w", "w"), []
    run = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: folders.append(k.get("cwd")) or run(
        *a, **k))
    ask(other, {"what": "ids", "data": {"counts": {"requirement": 2}, "high": {"SR": 7}}})
    gitfolder.serve(repo, repo / ".git")
    assert answer(repo) == {"yes": {"requirement": ["SR-008", "SR-009"]}}
    assert folders and other not in folders


def test_whoever_asks_each_write_does_no_more_than_it_says(repo: Path) -> None:
    """A request of another program of the sandbox can't be told apart from iaso's own."""
    before = project(repo)
    assert served(repo, "ids", counts={"requirement": 1}, high={})["yes"]["requirement"] \
        == ["SR-001"]
    assert served(repo, "ids", counts={"requirement": 1}, high={"SR": 0})["yes"]["requirement"] \
        == ["SR-002"]       # a number given out never comes back
    served(repo, "pin", pin=PIN, text="first")
    served(repo, "pin", pin=PIN, text="second")
    assert links._kept_text(repo, PIN) == "first"       # a version kept is never replaced
    served(repo, "ideas", ideas=[IDEA])
    assert [row["by"] for row in ideas._read(ideas.path(repo))] == ["agent"]
    head = run_git(repo, "rev-parse", "HEAD")
    assert "yes" in served(repo, "copy", **COPY)
    assert run_git(repo, "rev-parse", "HEAD", "fix/x") == head * 2
    assert project(repo) == before      # the worker writes nothing in the project


def test_a_part_put_off_again_keeps_its_one_idea_and_an_owners_stays(repo: Path) -> None:
    ideas.add(repo, "sounds", by="owner", loop="INT-001")
    said = [served(repo, "put_off", items=[later], loop="INT-001", replaces=[])
            for later in (LATER, {**LATER, "idea": "all colours", "same_as": "I-2"},
                          {**LATER, "idea": "no sounds", "same_as": "I-1"},
                          {**LATER, "idea": "Sounds"})]
    assert [set(s) for s in said] == [{"yes"}, {"yes"}, {"no"}, {"no"}]
    assert [(r["by"], r["text"], r.get("earlier")) for r in ideas.load(repo)] == [
        ("owner", "sounds", None), ("agent", "all colours", ["colours"])]


def test_a_link_in_the_place_of_the_copies_leads_no_write_out(repo: Path, tmp_path: Path) -> None:
    away = tmp_path / "away"
    away.mkdir()
    (repo / ".iaso").mkdir(exist_ok=True)
    (repo / ".iaso" / "wt").symlink_to(away)
    served(repo, "copy", **COPY)
    assert list(away.iterdir()) == []


# ---- what a note in the project can make iaso commit outside the sandbox ----------------------


def _commits(root: Path) -> str:
    return run_git(root, "log", "--format=", "--name-only")


@pytest.mark.parametrize("by", ["note", "request"])
def test_a_note_of_the_agent_commits_only_records(repo: Path, by: str) -> None:
    record, entry = ".iaso/requirements/SR-001.md", {
        "v": 1, "kind": "approval", "at": "2027-01-02T00:00:00Z", "marker": "", "prev": "",
        "payload": {"by": "owner", "id": "SR-001"}}
    raw = {**entry, "digest": log.entry_digest(entry)}
    forged = ".iaso/log/approval/20270102T000000.000001Z-0123abcd.json"
    names = [record, "greet.py", ".iaso/config.yaml", ".iaso/../x.py", forged]
    for name in names:
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(canonical_json(raw) + b"\n" if name == forged else b"changed\n")
    if by == "note":
        log._keep_pending(repo, names)
        log.commit_written(repo)
    else:
        log.commit_asked(str(repo), dict.fromkeys(names[:4], True),
                         [forged.removeprefix(".iaso/log/")])
    assert record in _commits(repo)
    assert run_git(repo, "show", "HEAD", "--format=", "--name-only").split() == [record]


# ---- the command's side -----------------------------------------------------------------------


@contextlib.contextmanager
def _sandbox(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """This thread's commands see git's folder read-only; the worker's thread does not."""
    me, real = threading.get_ident(), gitfolder.closed
    with monkeypatch.context() as patch:
        patch.setattr(gitfolder, "closed",
                      lambda root: threading.get_ident() == me or real(root))
        yield


def test_the_commands_work_in_the_sandbox(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with gitfolder.serving(repo), _sandbox(monkeypatch):
        assert ids.reserve(IasoPaths(repo), "requirement", 2) == ["SR-001", "SR-002"]
        assert main(["ideas", "add", "colours", "--why", "w", "--root", str(repo)]) == 0
        copy = workcopy.make(repo, "fix", "x", {"session": "s1"}, free_gb=99)
        again = workcopy.make(repo, "fix", "x", {"session": "s1"}, free_gb=99)
    assert copy == again == repo / ".iaso" / "wt" / "fix-x"
    assert (copy / "greet.py").read_text(encoding="utf-8") == "print('hello')\n"
    assert run_git(copy, "status", "--porcelain") == ""
    assert run_git(copy, "branch", "--show-current").strip() == "fix/x"
    assert [t.path for t in gitfiles.worktrees(repo)] == [repo, copy]
    assert [(r["path"], r["serves"]) for r in workcopy.ledger(repo)] == [
        (str(copy), {"session": "s1"})]
    assert not list((IasoPaths(repo).cache / gitfolder.ASKS).iterdir())


def test_without_the_helper_a_command_says_so_and_waits_once(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gitfolder, "START_S", 0.2)
    monkeypatch.setattr(gitfolder, "_gone", False)
    with _sandbox(monkeypatch):
        with pytest.raises(ids.ref.CannotWrite, match="trust them in Codex"):
            ids.reserve(IasoPaths(repo), "requirement", 1)
        began = time.monotonic()
        with pytest.raises(gitfolder.Closed):
            gitfolder.ask(repo, "ideas", ideas=[IDEA])
    assert time.monotonic() - began < 0.1
    monkeypatch.setattr(gitfolder, "_gone", False)


def test_a_model_is_not_waited_for_in_a_sandbox_without_a_network(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from iaso.contracts import Job
    from iaso.understand import dispatch

    asked: list[str] = []
    inner = SimpleNamespace(name="x", run=lambda *_a, **_k: asked.append("asked") or {})
    logged = dispatch.Logged(inner, repo, open_core(repo).config, "small")
    job, how = Job(id="j", kind="repin"), {"system": "", "user": "", "schema": {},
                                           "on_step": lambda _s: None}
    monkeypatch.setenv("CODEX_SANDBOX_NETWORK_DISABLED", "1")
    with _sandbox(monkeypatch), pytest.raises(dispatch.DispatchError, match="end of the turn"):
        logged.run(job, **how)
    assert not asked
    logged.run(job, **how)      # the worker may inherit the variable: it does ask
    assert asked


def test_a_heavy_job_in_the_sandbox_waits_for_the_running_one(
        repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    from iaso import heavy

    lock = repo / ".git" / "iaso-heavy.lock"
    lock.write_text("the full run\npid 1\n", "utf-8")
    waits: list[float] = []

    def over(seconds: float) -> None:
        waits.append(seconds)
        if len(waits) == 2:
            lock.unlink()

    monkeypatch.delenv(heavy.HELD, raising=False)
    monkeypatch.setattr(heavy.time, "sleep", over)
    with _sandbox(monkeypatch):
        with heavy.heavy(repo, "mine"):
            assert len(waits) == 2
        lock.write_text("left behind\npid 1\n", "utf-8")
        os.utime(lock, (1, 1))
        with heavy.heavy(repo, "mine"):
            assert len(waits) == 2
    assert capsys.readouterr().err.count("waiting for the full run") == 1


def test_nothing_is_served_where_no_codex_hook_ran(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "plain")
    ask(root, {"what": "ids", "data": {"counts": {"requirement": 1}, "high": {}}})
    with gitfolder.serving(root):
        time.sleep(1.2)
    assert run_git(root, "for-each-ref", "refs/iaso") == ""


def test_the_worker_goes_to_no_folder_but_a_checkout_of_this_repository(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso import background
    from iaso.understand import worker

    other, tree = make_repo(tmp_path / "other"), add_worktree(repo, tmp_path / "side", "side")
    went: list[str] = []
    monkeypatch.setattr(background, "ensure_worker", lambda *_a: True)
    monkeypatch.setattr(background, "launch", lambda argv, root, **_k: went.append(str(root)))
    monkeypatch.setattr(log, "commit_asked", lambda key, *_a: went.append(key) or [])
    for folder in (other, tmp_path, repo, tree):
        background.ask(repo, "s", "map", map_root=str(folder))
        background.ask(repo, "s", "commit", key=str(folder), records={}, written=[])
        worker.do_asked(repo, "s", [])
    assert went == [str(repo), str(repo), str(tree), str(tree)]
    # a work copy git lists, with something else put in its place since
    went.clear()
    kept = tree.rename(tmp_path / "kept")
    tree.symlink_to(other)
    linked = add_worktree(repo, tmp_path / "deep" / "x", "deep")
    (tmp_path / "deep").rename(tmp_path / "moved")
    (tmp_path / "deep").symlink_to(tmp_path / "moved")
    pointed = add_worktree(repo, tmp_path / "pointed", "pointed")
    (pointed / ".git").write_text(f"gitdir: {other / '.git'}\n", encoding="utf-8")
    for folder in (tree, linked, pointed, kept):
        background.ask(repo, "s", "map", map_root=str(folder))
        background.ask(repo, "s", "commit", key=str(folder), records={}, written=[])
        worker.do_asked(repo, "s", [])
    assert went == [] and [t.path for t in gitfiles.worktrees(repo)] == [repo]


def test_a_version_that_is_not_kept_is_said_once_when_the_command_ends(
        repo: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    from iaso.contracts import Target

    monkeypatch.setattr(gitfolder, "START_S", 0.0)
    monkeypatch.setattr(gitfolder, "_gone", False)
    monkeypatch.setattr(links, "_NOT_KEPT", {})
    at_end: list[Any] = []
    monkeypatch.setattr(links.atexit, "register", at_end.append)
    for name in ("greet.py", "new.py"):
        (repo / name).write_text("print('changed')\n", encoding="utf-8")
    core = open_core(repo)
    with _sandbox(monkeypatch):
        for name in ("greet.py", "new.py", "greet.py"):
            links._keep_pinned_version(core, Target(path=name), PIN)
    assert len(at_end) == 1 and not capsys.readouterr().err
    at_end[0]()
    said = capsys.readouterr().err
    assert said.count("\n") == 1 and "greet.py, new.py" in said and "Commit it before" in said
    monkeypatch.setattr(gitfolder, "_gone", False)
