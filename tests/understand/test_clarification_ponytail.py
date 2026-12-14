"""SR-572 (INT-167): iaso recommends the ponytail plugin when it is missing, in ``init`` and
``status``, and the clarify skill tells the agent to use its guidance when present."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from iaso import commands

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def plugins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The host's plugin registry, with no plugin installed."""
    home = tmp_path / "claude-config"
    (home / "plugins").mkdir(parents=True)
    (home / "plugins" / "installed_plugins.json").write_text(
        json.dumps({"version": 2, "plugins": {}}), encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    return home


def _install_ponytail(home: Path) -> None:
    (home / "plugins" / "installed_plugins.json").write_text(json.dumps(
        {"version": 2, "plugins": {"ponytail@ponytail": [{"scope": "user",
                                                         "installPath": "/x"}]}}),
        encoding="utf-8")


def _said(command: str, repo: Path, capsys: pytest.CaptureFixture) -> str:
    capsys.readouterr()
    commands.run(command, ["--root", str(repo)])
    out = capsys.readouterr()
    return (out.out + out.err).lower()


@pytest.mark.sr("SR-572")
@pytest.mark.parametrize("command", ["status", "init"])
def test_sr572_ex1_without_ponytail_one_line_recommends_it(
        command: str, repo: Path, plugins: Path, capsys: pytest.CaptureFixture) -> None:
    said = _said(command, repo, capsys)
    assert len([line for line in said.splitlines() if "ponytail" in line]) == 1


@pytest.mark.sr("SR-572")
def test_sr572_ex2_with_ponytail_no_line(
        repo: Path, plugins: Path, capsys: pytest.CaptureFixture) -> None:
    _install_ponytail(plugins)
    assert "ponytail" not in _said("status", repo, capsys)


@pytest.mark.sr("SR-572")
def test_sr572_the_clarify_skill_uses_ponytails_guidance_when_present() -> None:
    for base in ("plugin/skills", "src/iaso/hosts/claude_code/templates/skills"):
        text = (ROOT / base / "iaso-clarify" / "SKILL.md").read_text(encoding="utf-8").lower()
        assert "ponytail" in text, base
