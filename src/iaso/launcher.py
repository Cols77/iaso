"""How git reaches iaso: the only place that spells it (SP7 4.6, SR-083, DEC-023).

Under the Claude Code plugin (``IASO_PLUGIN_ROOT`` set by the plugin's ``scripts/iaso``) git's
hooks and the record merge driver call the user-level launcher ``IASO_HOME/bin/iaso``, so
they follow plugin updates without being rewritten, and each hook script starts with a guard:
on a machine without the plugin (a teammate, a build server) it prints one line and lets git
go on. Outside the plugin (the legacy CLI-only use) they keep today's interpreter path,
``"<python>" -m iaso``.

``IASO_HOME`` is ``$IASO_HOME``, else ``$CLAUDE_PLUGIN_DATA`` (set by Claude Code for a
plugin's hooks), else ``~/.iaso``. Standard library only."""

from __future__ import annotations

import os
from pathlib import Path

NOT_SET_UP = {
    "push": "iaso is not set up on this machine; this push was not checked",
    "merge": "iaso is not set up on this machine; this merge was not checked",
    "commit": "iaso is not set up on this machine; this commit was not checked",
}
_HOOK_KIND = {"pre-push": "push", "post-merge": "merge", "pre-merge-commit": "merge"}


def plugin_root() -> str | None:
    """The plugin's root when iaso runs from the plugin's environment, else ``None``."""
    return os.environ.get("IASO_PLUGIN_ROOT") or None


def iaso_home() -> Path:
    """The plugin's data directory (SP7 4.2)."""
    for name in ("IASO_HOME", "CLAUDE_PLUGIN_DATA"):
        value = os.environ.get(name)
        if value:
            return Path(value)
    return Path.home() / ".iaso"


def _slashes(path: str | Path) -> str:
    return str(path).replace("\\", "/")


def user_launcher() -> str:
    """``IASO_HOME/bin/iaso``, with forward slashes (git's hooks run in sh)."""
    return _slashes(iaso_home() / "bin" / "iaso")


_CLI: dict[tuple[str | None, str, str], str] = {}


def cli() -> str:
    """What a person types to run iaso, for a command a message names (report-bfc940e8): under
    the plugin the launcher is ``IASO_HOME/bin/iaso`` and is not on PATH, so a bare ``iaso ...``
    hint fails at a terminal; the full path is given then. ``iaso`` when it is on PATH, outside
    the plugin, or when no launcher is installed. Looked up once per process and environment."""
    key = (plugin_root(), str(iaso_home()), os.environ.get("PATH", ""))
    if key not in _CLI:
        import shutil

        name = "iaso"
        if plugin_root() and not shutil.which("iaso"):
            launcher = iaso_home() / "bin" / "iaso"
            if launcher.is_file():
                name = user_launcher()
                name = f'"{name}"' if " " in name else name
        _CLI[key] = name
    return _CLI[key]


def runnable(text: str) -> str:
    """``text`` with each ``iaso <command> ...`` hint spelled as ``cli()`` gives it; unchanged
    when ``iaso`` itself runs from a terminal."""
    name = cli()
    if name == "iaso" or "iaso " not in text:
        return text
    import re

    return re.sub(r"(?<![\w/.\"-])iaso (?=(?:merge-check|tests|judge|fidelity|show|spec|context)"
                  r"(?:[ )]|$))", lambda _m: name + " ", text)


def prefix(interpreter: str) -> str:
    """What a git hook or the merge driver runs to call iaso: the user-level launcher under
    the plugin, else ``"<interpreter>" -m iaso``."""
    if plugin_root():
        return f'"{user_launcher()}"'
    return f'"{_slashes(interpreter)}" -m iaso'


def hook_guard(hook: str) -> str:
    """The guard line a git hook starts with under the plugin (empty outside it): no launcher
    on this machine, one plain line and exit 0."""
    if not plugin_root():
        return ""
    line = NOT_SET_UP[_HOOK_KIND.get(hook, "commit")]
    return f'[ -f "{user_launcher()}" ] || {{ echo "{line}"; exit 0; }}\n'


def git_hook_line(interpreter: str, hook: str, args: str) -> str:
    """The guard and the ``exec`` line of one of iaso's git hooks. Outside the plugin the iaso on
    PATH runs when the interpreter written here is gone (report-cfaa991c)."""
    gone = "" if plugin_root() else (
        f'command -v "{_slashes(interpreter)}" >/dev/null 2>&1 || exec iaso {args}\n')
    return f"{hook_guard(hook)}{gone}exec {prefix(interpreter)} {args}\n"


def driver_command(interpreter: str) -> str:
    """The launcher the record merge driver's command starts with."""
    return prefix(interpreter)
