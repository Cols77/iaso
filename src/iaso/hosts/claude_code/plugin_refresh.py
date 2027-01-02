"""SR-619: the Claude Code plugin keeps itself current. At every session start a detached
``claude plugin update iaso@iaso`` asks Claude Code's own marketplace check for a newer plugin
(no version rule of ours); a session that starts while one runs shares it. The next session
start tells the owner when an update landed on disk that the running session does not have (a
restart loads it).

Only a session run by the plugin (``CLAUDE_PLUGIN_ROOT`` set) is touched: an old-style install
in a project's settings is left alone. Advisory: every failure is silent."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from iaso.paths import IasoPaths, state_dir

PLUGIN = "iaso@iaso"
HUNG_S = 300        # an update still running after this long no longer stands for a new check
LOCK_STALE_S = 30   # the lock is held for milliseconds: an older one is a dead session's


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


def _projects(root: Path) -> list[str]:
    """The project folders Claude Code may know this checkout by: its own, then, for a git
    worktree, its main checkout's."""
    common = IasoPaths(root)._common_dir()
    main = [str(common.parent)] if common is not None and common.name == ".git" else []
    return list(dict.fromkeys([str(root), *main]))


def _for_project(entries: list[dict[str, Any]], root: Path) -> list[dict[str, Any]]:
    """The installs a session here can be running, its own project's first. Installs of one
    version share a folder, so another project's entry has the same ``installPath``."""
    return [e for project in _projects(root) for e in entries
            if e.get("projectPath") and _same(str(e["projectPath"]), project)] \
        + [e for e in entries if not e.get("projectPath")]


def settings_files(root: Path) -> list[Path]:
    """Claude Code's settings files for this project: the user's, then the project's own."""
    return [_config_dir() / "settings.json",
            *(Path(p) / ".claude" / name for p in reversed(_projects(root))
              for name in ("settings.json", "settings.local.json"))]


def serves(root: Path) -> bool:
    """Whether Claude Code's settings turn the iaso plugin on for this project, the last file to
    name it deciding."""
    on = False
    for file in settings_files(root):
        with contextlib.suppress(OSError, ValueError, AttributeError):
            on = json.loads(file.read_text("utf-8")).get("enabledPlugins", {}).get(PLUGIN, on)
    return on is True


def _update(claude: str, scope: str, plugin_root: str, cwd: str) -> None:
    """Start the update in the background, unless one of this installed plugin is running,
    whichever project's session started it. Never waits for another session."""
    from iaso import background, proclist

    key = hashlib.sha256(str(Path(plugin_root).resolve()).encode()).hexdigest()[:16]
    running = proclist.list_dir().parent / "plugin-updates" / key     # the update's pid
    running.parent.mkdir(parents=True, exist_ok=True)
    lock = running.with_name(key + ".lock")
    try:
        os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except FileExistsError:     # another session is starting it now
        if time.time() - lock.stat().st_mtime > LOCK_STALE_S:
            lock.unlink()       # the next session start checks
        return
    try:
        with contextlib.suppress(OSError, ValueError):
            if (time.time() - running.stat().st_mtime < HUNG_S
                    and background._alive(int(running.read_text("utf-8")))):
                return
        proc = subprocess.Popen([claude, "plugin", "update", PLUGIN, "-s", scope],
                                **background.popen_options(cwd))
        running.write_text(str(proc.pid), "utf-8")
    finally:
        lock.unlink(missing_ok=True)


def at_session_start(root: Path) -> str | None:
    """The owner line for this session start; without one, the update check is started."""
    plugin_root = os.environ.get("CLAUDE_PLUGIN_ROOT")
    if not plugin_root:
        return None
    state_file = state_dir(root) / "session" / "plugin-update.json"
    try:
        state = json.loads(state_file.read_text("utf-8"))
    except (OSError, ValueError):
        state = {}
    if not isinstance(state, dict):
        state = {}
    running = _version(Path(plugin_root))
    entries = _for_project(_entries(), root)
    line = None
    for entry in entries:  # an update from the last check: the same install slot, a new version
        if (entry.get("scope") == state.get("scope")
                and entry.get("projectPath") == state.get("projectPath")
                and running and entry.get("version") and entry["version"] != running
                and not _same(str(entry.get("installPath", "")), plugin_root)):
            line = (f"iaso: the plugin was updated to {entry['version']} on disk; this session "
                    f"runs {running}. Restart Claude Code to load it.")
            break
    if line is None:
        mine = next((e for e in entries
                     if _same(str(e.get("installPath", "")), plugin_root)), None)
        claude = shutil.which("claude")
        if mine and claude:
            try:
                state_file.parent.mkdir(parents=True, exist_ok=True)
                state_file.write_text(json.dumps(
                    {"scope": mine.get("scope"), "projectPath": mine.get("projectPath")}),
                    "utf-8")
                # a project's install is found from that project's folder
                _update(claude, str(mine["scope"]), plugin_root,
                        str(mine.get("projectPath") or os.getcwd()))
            except (OSError, KeyError):
                pass
    return line
