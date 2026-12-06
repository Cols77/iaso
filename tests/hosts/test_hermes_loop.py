"""SR-476: a whole iaso workflow in Hermes: the intent loop's skills speak Hermes (its
clarify tool, its delegate_task sub-agents), and a scripted loop reaches ``intent done``."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from hosts.test_hermes import FakeCtx, _load_plugin
from hosts_helpers import git

from iaso.hosts.hermes import install as hermes

_REAL_ENV = dict(os.environ)    # before the isolation fixtures strip HOME and the credentials

LOOP_SKILLS = ("iaso-records", "iaso-clarify", "iaso-intent", "iaso-debug")
# what exists only in Claude Code: the agent is told to use it, and Hermes has no such tool
CLAUDE_ONLY = re.compile(
    r"AskUserQuestion|Claude Code's question tool|TodoWrite|ExitPlanMode|mcp__|claude -p"
    r"|\bWorkflow tool\b|\bAgent tool\b|\bTask tool\b")


def _skill(project: Path, name: str) -> str:
    path = hermes.plugin_dir() / "skills" / name / "SKILL.md"
    assert path.is_file(), f"{name} is not installed for Hermes"
    return path.read_text("utf-8")


@pytest.mark.sr("SR-476")
def test_the_intent_loop_skills_are_installed_for_hermes(repo: Path) -> None:
    hermes.install(repo, launcher="path")
    for name in LOOP_SKILLS:
        assert _skill(repo, name).startswith("---"), name


@pytest.mark.sr("SR-476")
def test_no_installed_skill_names_a_claude_only_tool(repo: Path) -> None:
    hermes.install(repo, launcher="path")
    for name in LOOP_SKILLS:
        text = _skill(repo, name)
        found = CLAUDE_ONLY.search(text)
        assert not found, (name, found.group(0))
        assert "{iaso}" not in text


@pytest.mark.sr("SR-476")
def test_the_skills_say_which_hermes_tools_do_what_claude_codes_do(repo: Path) -> None:
    hermes.install(repo, launcher="path")
    intent = _skill(repo, "iaso-intent")
    assert "clarify" in intent                      # the question tool
    assert "delegate_task" in intent                # the workflow's phases, as sub-agents
    assert "intent gate plan" in intent and "intent done" in intent   # each phase ends on a gate
    for name in ("iaso-records", "iaso-clarify"):
        assert "clarify" in _skill(repo, name), name


@pytest.mark.sr("SR-476")
def test_the_plugin_registers_the_loop_skills_and_the_session_marker(repo: Path) -> None:
    hermes.install(repo, launcher="path")
    plugin = _load_plugin(hermes.plugin_dir(), "iaso_loop_skills")
    ctx = FakeCtx()
    plugin.register(ctx)
    assert set(LOOP_SKILLS) <= set(ctx.skills)
    assert os.environ[plugin.MARKER] == "hermes"


# ---------------------------------------------------------------------------- live

KEY = "OPENROUTER_API_KEY"
LIVE = pytest.mark.skipif(
    not (_REAL_ENV.get("IASO_LIVE_HERMES") == "1" and _REAL_ENV.get(KEY)
         and shutil.which("hermes", path=_REAL_ENV.get("PATH", ""))),
    reason="live: set IASO_LIVE_HERMES=1 with OPENROUTER_API_KEY in the environment and "
           "hermes installed")

REQUEST = ("/iaso intent add a function shout(text) to shout.py that returns the text in "
           "capitals with an exclamation mark at the end")
OWNER = ("Yes, that is what I mean. Go ahead: no other changes. I will see it working when "
         "an independent check runs shout('hi') and gets 'HI!'.")
MAX_TURNS = 8


@pytest.mark.hermes_live
@pytest.mark.sr("SR-476")
@LIVE
def test_ex1_live_a_scripted_intent_loop_in_hermes_reaches_done_without_a_debug_case(
        tmp_path: Path) -> None:
    from iaso import debug
    from iaso.api import open_core
    from iaso.commands import init_repo

    scratch = tmp_path / "scratch"
    scratch.mkdir()
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@example.com"),
                 ("config", "user.name", "T"), ("commit", "-q", "--allow-empty", "-m", "initial")):
        git(scratch, *args)
    init_repo(scratch)
    # the judge as an evaluation names it (SR-477, DEC-690): approvals through this
    # repository's judge settings (OpenRouter, the judge's key), judge jobs through Hermes
    from iaso.capture.configfile import update_section
    from iaso.evaluate.run import _name_the_judge
    from iaso.hosts.hermes.models import DEFAULT_MODEL

    _name_the_judge(scratch, Path(__file__).resolve().parents[2])
    update_section(scratch, "understand", {"dispatch": "hermes", "model": DEFAULT_MODEL})
    git(scratch, "add", ".iaso")
    git(scratch, "commit", "-q", "-m", "iaso adopted, judge named")
    from hosts.hermes_live_profile import GUARD_BYPASS, live_profile

    hermes_bin = shutil.which("hermes", path=_REAL_ENV["PATH"])

    def finished() -> bool:
        return any(e.kind == "intent-done" for e in open_core(scratch).events())

    with live_profile(hermes_bin, _REAL_ENV) as home:
        env = {**_REAL_ENV, **GUARD_BYPASS, "HERMES_HOME": str(home),
               "PATH": str(Path(sys.executable).parent) + os.pathsep + _REAL_ENV["PATH"]}
        done = subprocess.run(
            [sys.executable, "-m", "iaso", "hosts", "install", "hermes", "--model-setup",
             "--root", str(scratch)], capture_output=True, text=True, env=env, cwd=scratch)
        assert done.returncode == 0, done.stdout + done.stderr
        message, resume = REQUEST, []
        for _turn in range(MAX_TURNS):
            done = subprocess.run([hermes_bin, "-z", message, "--yolo", *resume], env=env,
                                  cwd=scratch, capture_output=True, text=True, timeout=1500)
            assert done.returncode == 0, done.stderr[-400:]
            if finished():
                break
            message, resume = OWNER, ["--continue"]
    assert finished(), "the loop did not reach intent done"
    assert debug.open_cases(scratch) == []
