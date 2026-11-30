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
    from iaso.judgment import jev

    monkeypatch.setenv("HOME", str(home))
    # the helper runs in a child process: it reads the real place under this HOME
    monkeypatch.setattr(jev, "user_config_path", lambda: home / ".config" / "iaso" / "jev.json")
    if text is None:
        return
    (home / "secrets.env").write_text(text, encoding="utf-8")
    (home / ".config" / "iaso").mkdir(parents=True)
    (home / ".config" / "iaso" / "jev.json").write_text(
        json.dumps({"env_file": str(home / "secrets.env")}), encoding="utf-8")


def test_a_child_without_its_login_variable_reads_it_from_the_env_file(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _env_file(tmp_path, monkeypatch, f"export CLAUDE_CODE_OAUTH_TOKEN={TOKEN}\n")
    args = login_args({"PATH": os.environ["PATH"]})
    assert args[0] == "--settings" and TOKEN not in " ".join(args)
    helper = json.loads(args[1])["apiKeyHelper"]
    out = subprocess.run(helper, shell=True, capture_output=True, text=True, check=True,
                         env={**os.environ, "HOME": str(tmp_path)})
    assert out.stdout == TOKEN


@pytest.mark.parametrize("text", [None, "OTHER_KEY=x\n"])
def test_no_env_file_login_leaves_claude_s_own_login(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str | None) -> None:
    _env_file(tmp_path, monkeypatch, text)
    assert login_args({}) == []


def test_a_login_variable_already_present_is_left_as_it_is(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _env_file(tmp_path, monkeypatch, f"CLAUDE_CODE_OAUTH_TOKEN={TOKEN}\n")
    assert login_args({"ANTHROPIC_API_KEY": "sk-ant-api"}) == []
