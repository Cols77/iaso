"""report-31313dfd: claude leaves its login variable out of its agent's shell, so a claude
started there (an evaluator's case run, its judge) gets the login from the user's env file
through an apiKeyHelper, read in place and never written into the command line."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from iaso.hosts.claude_code import login_args

TOKEN = "sk-ant-oat01-test-token"


def _env_file(home: Path, monkeypatch: pytest.MonkeyPatch, text: str | None) -> None:
    from iaso.judgment import decider

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))   # Path.home() on Windows
    # the helper runs in a child process: it reads the real place under this HOME
    config = home / ".config" / "iaso" / "judge.json"
    monkeypatch.setattr(decider, "user_config_path", lambda: config)
    if text is None:
        return
    (home / "secrets.env").write_text(text, encoding="utf-8")
    (home / ".config" / "iaso").mkdir(parents=True)
    (home / ".config" / "iaso" / "judge.json").write_text(
        json.dumps({"env_file": str(home / "secrets.env")}), encoding="utf-8")


def test_a_child_without_its_login_variable_reads_it_from_the_env_file(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _env_file(tmp_path, monkeypatch, f"export CLAUDE_CODE_OAUTH_TOKEN={TOKEN}\n")
    args = login_args({"PATH": os.environ["PATH"]})
    assert args[0] == "--settings" and TOKEN not in " ".join(args)
    helper = json.loads(args[1])["apiKeyHelper"]
    out = subprocess.run(helper, shell=True, capture_output=True, text=True, check=True,
                         env={**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)})
    assert out.stdout == TOKEN


@pytest.mark.parametrize("text", [None, "OTHER_KEY=x\n", "ANTHROPIC_API_KEY=sk-ant-api\n"])
def test_no_oauth_token_in_the_env_file_leaves_claude_s_own_login(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str | None) -> None:
    _env_file(tmp_path, monkeypatch, text)
    assert login_args({}) == []


def test_a_login_variable_already_present_is_left_as_it_is(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _env_file(tmp_path, monkeypatch, f"CLAUDE_CODE_OAUTH_TOKEN={TOKEN}\n")
    assert login_args({"ANTHROPIC_API_KEY": "sk-ant-api"}) == []


def test_the_helper_works_from_folders_with_spaces(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    home = tmp_path / "a home"
    home.mkdir()
    _env_file(home, monkeypatch, f"CLAUDE_CODE_OAUTH_TOKEN={TOKEN}\n")
    python = tmp_path / "a python" / "python"
    python.parent.mkdir()
    if sys.platform == "win32":   # a venv python.exe cannot run from a link; a launcher can
        python = python.with_suffix(".cmd")
        python.write_text(f'@"{sys.executable}" %*\r\n', encoding="utf-8")
    else:
        python.symlink_to(sys.executable)
    monkeypatch.setattr(sys, "executable", str(python))
    helper = json.loads(login_args({})[1])["apiKeyHelper"]
    out = subprocess.run(helper, shell=True, capture_output=True, text=True, check=True,
                         env={**os.environ, "HOME": str(home), "USERPROFILE": str(home)})
    assert out.stdout == TOKEN


def _ran(monkeypatch: pytest.MonkeyPatch, module: object, stdout: str) -> list[list[str]]:
    seen: list[list[str]] = []

    def run(argv, **kw):
        seen.append(list(argv))
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr(module, "run", run)
    return seen


def test_the_evaluator_and_the_judge_launches_carry_the_helper(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.contracts import Job
    from iaso.evaluate import run as runmod
    from iaso.understand.dispatch import claude_code

    _env_file(tmp_path, monkeypatch, f"CLAUDE_CODE_OAUTH_TOKEN={TOKEN}\n")
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    seen = _ran(monkeypatch, runmod.proctree, json.dumps({"result": "ok"}))
    runmod._claude_call("claude", tmp_path, "hi", model="haiku", session_id=None, system="",
                        timeout_s=10, env=None, max_turns=None, extra=[], tools=[])
    assert "--settings" in seen[0] and "apiKeyHelper" in seen[0][seen[0].index("--settings") + 1]
    seen = _ran(monkeypatch, claude_code.subprocess,
                json.dumps({"structured_output": {}, "result": ""}))
    dispatcher = claude_code.ClaudeCodeDispatcher(env={"PATH": os.environ["PATH"]})
    monkeypatch.setattr(dispatcher, "_binary", lambda: "claude")
    try:
        dispatcher.run(Job(id="j", kind="read", schema="read", inputs={}), system="s", user="u",
                       schema={"type": "object"}, on_step=lambda step: None)
    except Exception:  # noqa: BLE001 - the answer is not ours to check; the launch is
        pass
    assert "--settings" in seen[0]
