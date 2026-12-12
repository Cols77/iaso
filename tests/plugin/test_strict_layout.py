"""SR-555 EX-3: the plugin passes `claude plugin validate --strict`: no files in bin/, the
scripts run by path from scripts/, the agent's PATH still has `iaso`, and an icon."""

from __future__ import annotations

import json
import re
import struct

import pytest

from plugin.helpers import PLUGIN, REPO

pytestmark = pytest.mark.sr("SR-555")

BIN = r"plugin/bin|PLUGIN / \"bin\"|/bin/iaso-hook|bin/gate\.sh|plugin_root/bin"
SCRIPTS = ("gate.sh", "iaso", "iaso-hook", "iaso.cmd")


def test_plugin_has_no_bin_folder_files() -> None:
    assert not (PLUGIN / "bin").exists() or not any((PLUGIN / "bin").iterdir())
    assert all((PLUGIN / "scripts" / name).is_file() for name in SCRIPTS)


def test_every_hook_command_runs_a_script_that_exists() -> None:
    hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text("utf-8"))["hooks"]
    commands = [h["command"] for groups in hooks.values() for g in groups for h in g["hooks"]]
    assert commands
    for command in commands:
        found = re.search(r"\$\{CLAUDE_PLUGIN_ROOT\}/(\S+?)\"", command)
        assert found and found.group(1).startswith("scripts/"), command
        assert (PLUGIN / found.group(1)).is_file(), command


def test_session_start_puts_the_scripts_folder_on_the_agents_path() -> None:
    text = (PLUGIN / "scripts" / "iaso-hook").read_text("utf-8")
    assert 'bin="$plugin_root/scripts"' in text and "CLAUDE_ENV_FILE" in text


def test_no_source_still_names_the_bin_folder() -> None:
    for rel in ("src/iaso/launcher.py", "src/iaso/guard.py", "src/iaso/capture/proof.py",
                "scripts/build_plugin.py", "SECURITY.md", "bench/hermes/vm/prepare-arm.sh"):
        text = (REPO / rel).read_text("utf-8")
        assert not re.search(BIN, text), rel


def test_plugin_has_a_small_square_icon() -> None:
    icon = PLUGIN / ".claude-plugin" / "icon.png"
    data = icon.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) < 2_000_000
    width, height = struct.unpack(">II", data[16:24])
    assert width == height and 512 <= width <= 2048
