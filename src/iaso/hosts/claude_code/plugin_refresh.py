"""SR-619: the Claude Code plugin keeps itself current. At a session start, at most once per
``EVERY_S``, a detached ``claude plugin update iaso@iaso`` asks Claude Code's own marketplace
check for a newer plugin (no version rule of ours); the next session start tells the owner when
an update landed on disk that the running session does not have (a restart loads it).

Only a session run by the plugin (``CLAUDE_PLUGIN_ROOT`` set) is touched: an old-style install
in a project's settings is left alone. Advisory: every failure is silent."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from iaso.paths import state_dir

PLUGIN = "iaso@iaso"
EVERY_S = 6 * 3600


def _config_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def _entries() -> list[dict[str, Any]]:
    try:
        data = json.loads((_config_dir() / "plugins" / "installed_plugins.json")
                          .read_text("utf-8"))
        return [e for e in data["plugins"].get(PLUGIN, []) if isinstance(e, dict)]
    except (OSError, ValueError, KeyError, AttributeError):
        return []


def _version(plugin_root: Path) -> str | None:
    try:
        return json.loads((plugin_root / ".claude-plugin" / "plugin.json")
                          .read_text("utf-8")).get("version")
    except (OSError, ValueError, AttributeError):
        return None


def _same(a: str, b: str) -> bool:
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return a == b


def at_session_start(root: Path, *, now: float | None = None) -> str | None:
    """The owner line for this session start (or None), after starting the update check when
    one is due."""
    plugin_root = os.environ.get("CLAUDE_PLUGIN_ROOT")
    if not plugin_root:
        return None
    now = time.time() if now is None else now
    state_file = state_dir(root) / "session" / "plugin-update.json"
    try:
        state = json.loads(state_file.read_text("utf-8"))
    except (OSError, ValueError):
        state = {}
    if not isinstance(state, dict):
        state = {}
    running = _version(Path(plugin_root))
    entries = _entries()
    line = None
    for entry in entries:  # an update from the last check: the same install slot, a new version
        if (entry.get("scope") == state.get("scope")
                and entry.get("projectPath") == state.get("projectPath")
                and running and entry.get("version") and entry["version"] != running
                and not _same(str(entry.get("installPath", "")), plugin_root)):
            line = (f"iaso: the plugin was updated to {entry['version']} on disk; this session "
                    f"runs {running}. Restart Claude Code to load it.")
            break
    if line is None and now - float(state.get("at") or 0) >= EVERY_S:
        mine = next((e for e in entries
                     if _same(str(e.get("installPath", "")), plugin_root)), None)
        claude = shutil.which("claude")
        if mine and claude:
            try:
                state_file.parent.mkdir(parents=True, exist_ok=True)
                state_file.write_text(json.dumps(
                    {"at": now, "scope": mine.get("scope"),
                     "projectPath": mine.get("projectPath")}), "utf-8")
                subprocess.Popen([claude, "plugin", "update", PLUGIN, "-s", str(mine["scope"])],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
            except (OSError, KeyError):
                pass
    return line
