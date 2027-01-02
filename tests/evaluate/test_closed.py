"""The proof evaluator works closed off (report-95c8be62; the owner, 2027-01-02: "Close off
both"): no home folder, no internet but its models, and no run where that cannot be done."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from iaso.evaluate import closed, proofcheck
from iaso.judgment import decider

pytestmark = pytest.mark.sr("SR-397")
SRC = Path(closed.__file__).resolve().parents[2]
PROBE = """
import json, os, socket, sys, urllib.request
from pathlib import Path
from iaso.judgment.decider import resolve_key
def tried(do):
    try: do(); return "done"
    except Exception as exc: return str(exc)
home, tree, work = Path.home(), Path(sys.argv[1]), Path(sys.argv[2])
print(json.dumps({
    "home": sorted(p.name for p in home.iterdir()),
    "private": (home / "private.txt").exists(), "tree": (tree / "code.py").read_text(),
    "git": sorted(p.name for p in (tree / ".git").iterdir()),
    "tree write": tried(lambda: (tree / "code.py").write_text("x")),
    "work write": tried(lambda: (work / "verdict.json").write_text("{}")),
    "direct": tried(lambda: socket.create_connection(("192.0.2.1", 443), 3)),
    "page": tried(lambda: urllib.request.urlopen("https://elsewhere.example", timeout=9)),
    "database": os.environ.get("DATABASE_URL"),
    "key": resolve_key(None, {}, "OPENROUTER_API_KEY")}))
"""


@pytest.mark.skipif(bool(closed.missing()), reason=f"NOT TRIED: {closed.missing()}")
@pytest.mark.parametrize("home_in_a_system_folder", [False, True])
def test_the_box_shows_the_project_and_nothing_else(
        tmp_path, monkeypatch, home_in_a_system_folder) -> None:
    home, tree, work = (tmp_path / n for n in ("home", "tree", "work"))
    for folder in (home, tree, work):
        folder.mkdir()
    (home / "private.txt").write_text("mine")
    (tree / "code.py").write_text("code")
    git = tree / ".git"
    for name in ("objects", "iaso-questions"):      # git's own, and what iaso keeps beside it
        (git / name).mkdir(parents=True)
    programs = closed.programs()        # before HOME moves: this python may live under it
    monkeypatch.setenv("HOME", str(home))
    if home_in_a_system_folder:     # /opt/people/x, or a service's
        monkeypatch.setattr(closed, "SYSTEM", (*closed.SYSTEM, str(tmp_path)))
        (home / "tool").write_text("a program of the user's")
        programs.append(home / "tool")
    monkeypatch.setattr(decider, "user_config_path", lambda: home / ".config/iaso/judge.json")
    env = {**os.environ, "PYTHONPATH": str(SRC),
           "DATABASE_URL": "postgres://me:made-up@db.example/shop"}
    with closed.box([tree, SRC, *programs], [work], {"model.example"}, git) as box:
        box.lend({"OPENROUTER_API_KEY": "sk-or-v1-made-up"})
        done = subprocess.run(box.argv([sys.executable, "-c", PROBE, str(tree), str(work)], env),
                              env=env, capture_output=True, text=True, timeout=60)
        saw = json.loads(done.stdout or "{}") or pytest.fail(done.stderr)
        assert box.door.refused == ["elsewhere.example"]
    assert saw["private"] is False and saw["tree"] == "code"
    assert set(saw["home"]) == {".config", *(["tool"] if home_in_a_system_folder else [])}
    assert saw["git"] == ["objects"]
    assert "Read-only" in saw["tree write"] and saw["work write"] == "done"
    assert "unreachable" in saw["direct"] and "403" in saw["page"]
    assert saw["database"] is None      # an address that holds a login
    assert saw["key"] == "sk-or-v1-made-up"
    assert (tree / "code.py").read_text() == "code" and (work / "verdict.json").exists()
    assert (home / "private.txt").read_text() == "mine"


def test_where_it_cannot_be_closed_off_it_does_not_run(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(closed, "missing", lambda host="": "no box here")
    monkeypatch.setattr(proofcheck.runmod, "provider_of_session", lambda root: "claude-code")
    monkeypatch.setattr(proofcheck.runmod.proctree, "run", lambda *a, **k: pytest.fail("it ran"))
    got = proofcheck.evaluate(tmp_path, "INT-1", "subject", binary=sys.executable)
    assert (got.verdict, got.summary, got.limit) == ("could not check", "no box here", False)


@pytest.mark.parametrize("container, limit, says", [
    (True, True, "inside this container"), (False, True, "Ubuntu blocks"), (False, False, "off (")])
def test_why_bubblewrap_is_refused_names_what_to_do(monkeypatch, container, limit, says) -> None:
    monkeypatch.setattr(closed.sys, "platform", "linux")
    monkeypatch.setattr(closed.shutil, "which", lambda name: "/usr/bin/bwrap")
    monkeypatch.setattr(closed.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a, 1, "", "bwrap: no " + "x" * 300 + " end\n"))
    monkeypatch.setattr(closed.os.path, "exists", lambda path: container)
    monkeypatch.setattr(closed, "_ubuntu_limit", lambda: limit)
    why = closed.missing()
    assert says in why and why.endswith("end)")     # bwrap's own words, whole


@pytest.mark.skipif(bool(closed.missing()), reason=f"NOT TRIED: {closed.missing()}")
def test_a_linked_python_folder_in_a_system_folder_does_not_break_the_box(
        tmp_path, monkeypatch) -> None:
    """uv's Python under /opt, usual in container images."""
    programs, system = closed.programs(), tmp_path / "opt"
    (system / "py-3.12.1").mkdir(parents=True)
    (system / "py-3.12.1" / "said").write_text("hello")
    (system / "py-3.12").symlink_to(system / "py-3.12.1")
    monkeypatch.setattr(closed, "SYSTEM", (*closed.SYSTEM, str(system)))
    env = dict(os.environ)
    with closed.box([system / "py-3.12", *programs], [], set()) as box:
        done = subprocess.run(box.argv(["cat", str(system / "py-3.12" / "said")], env), env=env,
                              capture_output=True, text=True, timeout=60)
    assert done.stdout == "hello", done.stderr


def test_hermes_says_it_cannot_be_closed_off(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(proofcheck.runmod.proctree, "run", lambda *a, **k: pytest.fail("it ran"))
    got = proofcheck.evaluate(tmp_path, "INT-1", "subject", host="hermes")
    assert got.verdict == "could not check" and "on Hermes yet" in got.summary


def test_the_box_gets_claudes_pass_alone_and_only_one_that_lasts(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    env = {"CLAUDE_CONFIG_DIR": str(tmp_path)}
    assert closed.claude_pass(env, 30) == ""
    for minutes, got in ((60, "short"), (10, "")):
        (tmp_path / ".credentials.json").write_text(json.dumps({
            "mcpOAuth": {"other": {"accessToken": "never"}},
            "claudeAiOauth": {"accessToken": "short", "refreshToken": "never",
                              "expiresAt": (time.time() + minutes * 60) * 1000}}))
        assert closed.claude_pass(env, 30) == got


def test_the_door_leads_to_the_models_and_the_address_the_owner_set() -> None:
    allowed = closed.hosts({"ANTHROPIC_BASE_URL": "https://gate.example/v1"}, "")
    assert {"api.anthropic.com", "openrouter.ai", "gate.example"} <= allowed
    assert "example.com" not in allowed and "" not in allowed
