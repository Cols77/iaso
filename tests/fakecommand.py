"""One shared helper for the fake claude/codex/hermes commands of the tests (SR-555)."""

from __future__ import annotations

import os
import shutil
import stat
import sys
from pathlib import Path


def write_command(directory: Path, name: str, source: str) -> Path:
    """A fake command ``name`` in ``directory`` running the Python ``source``: a shebang script
    where POSIX runs one, a ``.cmd`` calling the interpreter on a ``.py`` on Windows (which finds
    only ``<name>.cmd`` through PATHEXT). Returns the file a lookup of ``name`` finds."""
    directory.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        script = directory / f"{name}.py"
        script.write_text(source, encoding="utf-8")
        launcher = directory / f"{name}.cmd"
        launcher.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
        return launcher
    path = directory / name
    path.write_text(f"#!{sys.executable}\n{source}", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


_GIT = shutil.which("git")


def system_path() -> str:
    """A PATH with the system commands and git but no claude, codex or hermes: the system
    folders on POSIX; on Windows the folder of git (the shell is found through %ComSpec%)."""
    if sys.platform == "win32":     # git as found at import, before a test narrows the PATH
        return str(Path(_GIT).parent) if _GIT else ""
    return os.pathsep.join(["/usr/bin", "/bin"])
