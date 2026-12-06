"""CAPTURE CS2: iaso judge status and setup; the secret is never read into, printed by or
written by iaso (R8 commands; sp2 7.3, SR-039)."""

from __future__ import annotations

from pathlib import Path

import pytest
from capture_helpers import KEY, JevStub, run, use_jev

from iaso.api import open_core

pytestmark = pytest.mark.sr("SR-461")

SECRET = "ts-secret-value-0123456789"


def all_bytes(repo: Path) -> bytes:
    return b"".join(p.read_bytes() for p in repo.rglob("*")
                    if p.is_file() and ".git" not in p.parts)


def test_setup_records_only_the_name(repo: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("MY_KEY", SECRET)
    assert run(repo, "judge", "setup", "--env-var", "MY_KEY") == 0
    out = capsys.readouterr().out
    assert "MY_KEY" in out and SECRET not in out
    assert "/iaso judge status" in out
    assert "export " not in out and "$env:" not in out  # R14: no shell for the owner
    core = open_core(repo)
    assert core.config.judgment.backend == "judge"
    assert core.config.judgment.judge["credential_env"] == "MY_KEY"
    [event] = list(core.log_read("events", ["judge-setup"]))
    assert event.payload["credential_env"] == "MY_KEY"
    assert SECRET.encode() not in all_bytes(repo)
    # the commented template stays
    assert "# iaso configuration." in (repo / ".iaso" / "config.yaml").read_text("utf-8")
    assert run(repo, "judge", "setup", "--env-var", "not a name") == 2


def test_status_never_prints_the_secret(repo: Path, monkeypatch, capsys) -> None:
    stub = JevStub()
    try:
        use_jev(repo, stub, monkeypatch)
        assert run(repo, "judge", "status", "--probe") == 0
        out = capsys.readouterr().out
        assert "configured: yes" in out and "credential: present" in out
        assert ("reachable: yes (ok), resolved version heygen-decision-1-turbo "
                "(heygen/heygen-decision-1-turbo)") in out
        assert f"endpoint: {stub.url}/api/alpha/decisions" in out
        assert KEY not in out
        monkeypatch.delenv("OPENROUTER_API_KEY")
        assert run(repo, "judge", "status") == 0
        assert "credential: absent (variable OPENROUTER_API_KEY" in capsys.readouterr().out
    finally:
        stub.close()


@pytest.mark.sr("SR-359")
def test_answered_probe_clears_the_red_line(repo: Path, monkeypatch, capsys) -> None:
    """SR-359 EX-3: a no-key line left from before setup goes once the probe is answered."""
    from iaso.judgment import _judges, judge_down

    stub = JevStub()
    try:
        use_jev(repo, stub, monkeypatch)
        judge_down(repo, "decision", "judge: no key (OPENROUTER_API_KEY not found)",
                   code="no-key")
        assert "decision" in _judges(repo)[1]["down"]
        assert run(repo, "judge", "status", "--probe") == 0
        assert "decision" not in _judges(repo)[1].get("down", {})
    finally:
        stub.close()


def test_status_without_jev(repo: Path, capsys) -> None:
    assert run(repo, "judge", "status", "--json") == 0
    import json

    data = json.loads(capsys.readouterr().out)
    assert data["configured"] is False and data["auto_approve"] == "off"


# -- OpenRouter: the provider preset, the user-level env file (SR-039)

OR_SECRET = "sk-or-secret-value-0123456789"


def _user_config(monkeypatch, tmp_path: Path) -> Path:
    from iaso.judgment import decider as jev_mod

    path = tmp_path / "userhome" / "judge.json"
    monkeypatch.setattr(jev_mod, "user_config_path", lambda: path)
    return path


def test_setup_openrouter_with_an_env_file(repo: Path, tmp_path: Path, monkeypatch,
                                           capsys) -> None:
    import json

    config_path = _user_config(monkeypatch, tmp_path)
    env_file = tmp_path / "elsewhere" / ".env"
    env_file.parent.mkdir()
    env_file.write_text(f"OPENROUTER_API_KEY={OR_SECRET}\n", encoding="utf-8")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert run(repo, "judge", "setup", "--env-var",
               "OPENROUTER_API_KEY", "--env-file", str(env_file)) == 0
    out = capsys.readouterr().out
    assert OR_SECRET not in out and "export " not in out and "$env:" not in out
    assert "found" in out
    jev = open_core(repo).config.judgment.judge
    assert (jev["model"], jev["credential_env"]) == (
        "heygen/heygen-decision-1-turbo", "OPENROUTER_API_KEY")
    assert jev["base_url"] == "https://openrouter.ai"
    raw = (repo / ".iaso" / "config.yaml").read_text(encoding="utf-8")
    assert "base_url" not in raw
    assert json.loads(config_path.read_text(encoding="utf-8")) == {
        "credential_env": "OPENROUTER_API_KEY", "env_file": str(env_file.resolve())}
    assert OR_SECRET.encode() not in all_bytes(repo)
    assert OR_SECRET not in config_path.read_text(encoding="utf-8")
    [event] = list(open_core(repo).log_read("events", ["judge-setup"]))
    assert event.payload["env_file"] is True
    from iaso.judgment.decider import key_source

    assert key_source(repo, name="OPENROUTER_API_KEY") == "env-file"


def test_setup_refuses_an_env_file_inside_the_repository(repo: Path, tmp_path: Path,
                                                          monkeypatch, capsys) -> None:
    config_path = _user_config(monkeypatch, tmp_path)
    (repo / ".env").write_text(f"OPENROUTER_API_KEY={OR_SECRET}\n", encoding="utf-8")
    assert run(repo, "judge", "setup",
               "--env-file", str(repo / ".env")) == 2
    assert "inside the repository" in capsys.readouterr().err
    assert not config_path.exists()
    assert "env_file" not in (repo / ".iaso" / "config.yaml").read_text(encoding="utf-8")


def test_setup_openrouter_defaults_the_variable_name(repo: Path, tmp_path: Path,
                                                     monkeypatch, capsys) -> None:
    config_path = _user_config(monkeypatch, tmp_path)
    assert run(repo, "judge", "setup") == 0
    capsys.readouterr()
    assert open_core(repo).config.judgment.judge["credential_env"] == "OPENROUTER_API_KEY"
    assert not config_path.exists()  # no --env-file: the user-level file is not written


def test_status_shows_provider_endpoint_source_and_normalized_version(
        repo: Path, tmp_path: Path, monkeypatch, capsys) -> None:
    import json

    stub = JevStub(model="heygen/heygen-decision-1-turbo-20260917")
    try:
        config_path = _user_config(monkeypatch, tmp_path)
        env_file = tmp_path / "elsewhere" / ".env"
        env_file.parent.mkdir()
        env_file.write_text(f"OPENROUTER_API_KEY='{OR_SECRET}'\n", encoding="utf-8")
        config_path.parent.mkdir(parents=True)
        config_path.write_text(json.dumps({"credential_env": "OPENROUTER_API_KEY",
                                           "env_file": str(env_file)}), encoding="utf-8")
        monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
        (repo / ".iaso" / "config.yaml").write_text(
            "judgment:\n  backend: judge\n"
            f"  judge: {{base_url: '{stub.url}'}}\n", encoding="utf-8")
        assert run(repo, "judge", "status", "--probe") == 0
        out = capsys.readouterr().out
        assert OR_SECRET not in out
        assert f"endpoint: {stub.url}/api/alpha/decisions" in out
        assert "credential: present (variable OPENROUTER_API_KEY, from env-file;" in out
        assert ("reachable: yes (ok), resolved version heygen-decision-1-turbo "
                "(heygen/heygen-decision-1-turbo-20260917)") in out
        assert "version drift" not in out
        assert run(repo, "judge", "status", "--probe", "--json") == 0
        data = json.loads(capsys.readouterr().out)
        assert data["credential_source"] == "env-file"
        assert data["resolved_version"] == "heygen-decision-1-turbo"
        assert data["resolved_model"] == "heygen/heygen-decision-1-turbo-20260917"
        assert data["version_drift"] is False
        stub.model = "heygen/heygen-decision-2-turbo-20261001"
        assert run(repo, "judge", "status", "--probe") == 0
        drift = "version drift: validated against heygen/heygen-decision-1-turbo"
        assert drift in capsys.readouterr().out
    finally:
        stub.close()


# -- R14/R18: judge status names /iaso commands, never a CLI command (SR-039)


def _cli_commands(text: str) -> list[str]:
    """Every ``iaso <verb>`` in ``text`` that is not the owner's ``/iaso <verb>``."""
    import re

    return re.findall(r"(?<![/\w])iaso (?:judge|config|triage|revoke|confirm)\b[^\n]*", text)


def test_status_names_slash_commands_never_the_cli(repo: Path, monkeypatch, capsys) -> None:
    import json

    # not set up: the auto-approve reason, uncalibrated, in text and in JSON
    assert run(repo, "judge", "status") == 0
    text = capsys.readouterr().out
    assert run(repo, "judge", "status", "--json") == 0
    data = capsys.readouterr().out
    assert "/iaso judge calibrate" in text
    assert _cli_commands(text) == [] and _cli_commands(data) == []
    # set up, auto-approve mirrored on without the owner's own switch
    stub = JevStub()
    try:
        use_jev(repo, stub, monkeypatch)
        from iaso.capture.configfile import update_section

        update_section(repo, "auto_approve", {"enabled": True, "backend": "judge"})
        assert run(repo, "judge", "status", "--probe") == 0
        text = capsys.readouterr().out
        assert "warning: " in text and "only you can turn it on" in text
        assert run(repo, "judge", "status", "--json") == 0
        data = json.loads(capsys.readouterr().out)
    finally:
        stub.close()
    assert _cli_commands(text) == [] and _cli_commands(json.dumps(data)) == []
    assert "in your terminal" not in text
