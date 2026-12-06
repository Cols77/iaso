"""report-d6c86341: a first run with no judge key. The README names the command that works,
the restart and the judge; init says the judge is off and both ways on, and the owner can keep
it off; a check that cannot run yet writes its line once, none while the copy is being built,
and the line goes once the copy runs; the agent is told to keep iaso's internals out of what
it tells the owner."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from iaso.present import owner_text

from .helpers import (
    LAUNCHER,
    PLUGIN,
    REPO,
    SH,
    adopted_repo,
    env_with,
    git_repo,
    hook_data,
    needs_sh,
    ready_home,
    recording_python,
    run_hook,
    slashes,
    user_launcher,
    write_script,
)

NOT_READY = "iaso's private copy is not ready, so this check did not run"
TEMPLATES = REPO / "src" / "iaso" / "hosts" / "claude_code" / "templates"


def _flat(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


# -- (1) the README

def test_readme_names_the_command_that_works_the_restart_and_the_judge() -> None:
    text = _flat(REPO / "README.md")
    assert "`/iaso:iaso init`" in text
    assert "`/iaso init`" not in text            # "Unknown command: /iaso" in Claude Code
    assert "Restart the session" in text
    assert "set up the judge" in text and "keep the judge off" not in text   # no such choice


# -- (2) the judge: off is said plainly, with the way to turn it on

@pytest.fixture
def plugin_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    monkeypatch.setenv("IASO_PLUGIN_ROOT", str(PLUGIN))
    monkeypatch.setenv("IASO_HOME", str(home))
    for name in ("OPENROUTER_API_KEY", "TYPESAFE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    user_launcher(home)
    return home


def _run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    from iaso.cli import main

    assert main(argv) == 0
    return capsys.readouterr().out


def test_init_says_the_judge_is_off_and_how_to_turn_it_on(
        tmp_path: Path, plugin_home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = git_repo(tmp_path / "repo")
    out = _run(["init", "--root", str(root)], capsys)
    notice = owner_text.INIT_JEV_UNSET
    assert notice in out
    assert "the judge is off" in notice
    assert "set up the judge" in notice
    assert "(JEV) is the outside model" in notice    # the term is explained where it is used


def test_jev_status_opens_in_plain_words_when_nothing_is_set_up(
        tmp_path: Path, plugin_home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from iaso.capture import jevcmd
    from iaso.capture.autoapprove import SETUP_HINT

    root = git_repo(tmp_path / "repo")
    _run(["init", "--root", str(root)], capsys)
    status = _run(["jev", "status", "--root", str(root)], capsys).splitlines()
    assert status[:2] == [jevcmd.STATUS_WHAT, jevcmd.STATUS_UNSET]
    assert "set up the judge" in jevcmd.STATUS_UNSET and "openrouter" in SETUP_HINT


# -- (3) the private copy not ready

def _errors(root: Path) -> list[str]:
    path = root / ".iaso" / "session" / "errors.log"
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


@needs_sh
def test_not_ready_line_is_written_once_per_check_and_goes_when_the_copy_runs(
        tmp_path: Path) -> None:
    root = adopted_repo(tmp_path / "repo")
    home = tmp_path / "home"
    env = env_with(IASO_HOME=str(home), CLAUDE_PROJECT_DIR=str(root))
    for _ in range(3):                               # three turns before the copy is there
        for event in ("prompt", "stop"):
            result = run_hook(event, root, hook_data(event), env)
            assert (result.returncode, result.stdout) == (0, "")
    assert _errors(root) == [f"iaso hook prompt: {NOT_READY}", f"iaso hook stop: {NOT_READY}"]
    # another check's own failure stays in the log when the not-ready lines go
    with (root / ".iaso" / "session" / "errors.log").open("a", encoding="utf-8") as log:
        log.write("iaso hook stop: the check failed (exit 3)\n")
    calls = tmp_path / "calls.log"
    ready_home(home, recording_python(tmp_path / "env" / "python", calls))
    assert run_hook("prompt", root, hook_data("prompt"), env).returncode == 0
    assert "argv:-m iaso hook prompt" in calls.read_text(encoding="utf-8").splitlines()
    assert _errors(root) == ["iaso hook stop: the check failed (exit 3)"]
    assert not (root / ".iaso" / "session" / "not-ready").exists()


@needs_sh
def test_no_line_while_the_copy_is_being_built(tmp_path: Path) -> None:
    """The first-run window: the build holds its lock, and a check that cannot run yet is
    expected, so nothing is written."""
    root = adopted_repo(tmp_path / "repo")
    home = tmp_path / "home"
    (home / "lock").mkdir(parents=True)
    env = env_with(IASO_HOME=str(home), CLAUDE_PROJECT_DIR=str(root))
    for event in ("prompt", "stop"):
        result = run_hook(event, root, hook_data(event), env)
        assert (result.returncode, result.stdout) == (0, "")
    assert _errors(root) == []


def _fake_uv(folder: Path, calls: Path) -> Path:
    python = recording_python(folder / "python-template", calls)
    write_script(folder / "uv", (
        'for a; do last=$a; done\n'
        'if [ "$1" = venv ]; then\n'
        '  mkdir -p "$last/bin"\n'
        f'  cp "{slashes(python)}" "$last/bin/python"\n'
        '  chmod +x "$last/bin/python"\n'
        'fi\n'
        'exit 0'))
    return folder


@needs_sh
def test_init_typed_mid_session_builds_the_copy_the_hooks_look_for(tmp_path: Path) -> None:
    """The session starts in a project not adopted, where no hook begins the build. The
    agent's shell then runs ``iaso init`` through the plugin's launcher, which builds the copy
    first: in the hooks' own home (the env file names it), so the next hook runs the check
    and writes no not-ready line."""
    assert SH is not None
    data = tmp_path / "plugin-data"
    env_file = tmp_path / "claude-env.sh"
    env_file.write_text("", encoding="utf-8")
    calls = tmp_path / "calls.log"
    fakebin = _fake_uv(tmp_path / "fakebin", calls)
    root = git_repo(tmp_path / "repo")
    base = env_with([fakebin], CLAUDE_PROJECT_DIR=str(root), HOME=str(tmp_path / "userhome"))
    base.pop("IASO_HOME", None)
    hooks_env = dict(base, CLAUDE_PLUGIN_DATA=str(data), CLAUDE_ENV_FILE=str(env_file))
    for _ in range(2):
        run_hook("session-start", root, hook_data("session-start"), hooks_env)
    lines = env_file.read_text(encoding="utf-8").splitlines()
    assert lines.count(f'export IASO_HOME="{slashes(data)}"') == 1
    # the agent's shell: Claude Code's env file, no CLAUDE_PLUGIN_DATA
    agent = subprocess.run(
        [SH, "-c", f'. "{slashes(env_file)}"; sh "{slashes(LAUNCHER)}" --iaso-bootstrap'],
        env=base, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    assert agent.returncode == 0, agent.stderr
    assert (data / "current.json").is_file()
    assert not (tmp_path / "userhome" / ".iaso").exists()
    adopted_repo(root)                               # what `iaso init` then does
    assert run_hook("prompt", root, hook_data("prompt"), hooks_env).returncode == 0
    assert "argv:-m iaso hook prompt" in calls.read_text(encoding="utf-8").splitlines()
    assert _errors(root) == []


# -- (4) iaso's internals stay out of what the owner is told

def test_the_agent_is_told_to_keep_internals_out_and_explain_iasos_words() -> None:
    command = _flat(TEMPLATES / "iaso-command.md")
    assert "Never name an iaso command, flag, file or folder to them" in command
    assert "never narrate your own steps or retries" in command
    for term in ("the judge (JEV:", "requirement (SR:", "a defect (", "a loop (", "to waive (",
                 "to repin or relink (", "never with a build number"):
        assert term in command, term
    intent = _flat(TEMPLATES / "skills" / "iaso-intent" / "SKILL.md")
    assert "never an iaso command, flag or file name" in intent
    assert "never your own steps or retries" in intent
    records = _flat(TEMPLATES / "skills" / "iaso-records" / "SKILL.md")
    assert "To the owner: plain words, never a command or your steps." in records
    states = _flat(TEMPLATES / "skills" / "iaso-clarify" / "references" / "clarify-states.md")
    assert '"set up the judge" turns it on' in states
