"""The shared instruction block never takes one machine's absolute launcher path
(report-f91e87da)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from hosts_helpers import make_project

from iaso.hosts.codex import install as codex
from iaso.hosts.hermes import install as hermes

pytestmark = pytest.mark.sr("SR-283")


@pytest.fixture
def project(repo: Path, write_record, tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes-home"))
    make_project(repo, write_record, decision=False)
    return repo


@pytest.mark.parametrize("launcher", ["path", "uv", "venv"])
def test_codex_refresh_keeps_the_machine_path_out_of_agents_md(
        project: Path, tmp_path: Path, launcher: str) -> None:
    agents = project / "AGENTS.md"
    codex.install(project, launcher=launcher)
    shared = agents.read_bytes()
    hooks = project / ".codex" / "hooks.json"
    local = (tmp_path / "plugin" / "bin" / "iaso").as_posix()
    codex.install(project, argv=[local])          # a hooks file with a machine-local launcher
    data = json.loads(hooks.read_text("utf-8"))
    data["hooks"].pop("PreToolUse")               # refresh has work to do
    hooks.write_text(json.dumps(data), "utf-8")

    assert codex.refresh(project) is True

    assert "plugin" in hooks.read_text("utf-8")   # the hooks keep it
    assert tmp_path.name not in agents.read_text("utf-8")
    assert agents.read_bytes() == shared


def test_hermes_refresh_keeps_the_machine_path_out_of_the_block(
        project: Path, tmp_path: Path) -> None:
    agents = project / "AGENTS.md"
    hermes.install(project, launcher="uv")
    shared = agents.read_bytes()
    local = (tmp_path / "plugin" / "bin" / "iaso").as_posix()
    hermes.install(project, argv=[local])
    plugin = hermes.plugin_dir() / "plugin.py"
    plugin.write_text(plugin.read_text("utf-8") + "# old\n", "utf-8")

    assert hermes.refresh(project) is True

    assert local in plugin.read_text("utf-8")
    assert agents.read_bytes() == shared


def test_a_machine_path_written_by_an_older_iaso_is_replaced(
        project: Path, tmp_path: Path) -> None:
    local = (tmp_path / "plugin" / "bin" / "iaso").as_posix()
    codex.install(project, launcher="path")
    agents = project / "AGENTS.md"
    agents.write_text(agents.read_text("utf-8").replace("`iaso ", f"`{local} "), "utf-8")

    codex.install(project, argv=[local])

    assert local not in agents.read_text("utf-8")
