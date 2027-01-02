"""The Claude Code adapter: hooks, status line, skill, slash command and installer (spec 6)."""

import os
import shutil
from pathlib import Path

# where claude's installers put the command: the native installer, npm with a user prefix, bun
INSTALL_DIRS = (".claude/local", ".local/bin", ".npm-global/bin", ".bun/bin")


def claude_binary(path: str | None = None) -> str | None:
    """The installed claude command: on ``path`` (default: this process's PATH) first, then in
    the folders its installers use, so a process started with a PATH that lost it (a desktop
    terminal, a background job: report-f5491971) still finds it. None when it is not installed."""
    found = shutil.which("claude", path=path)
    if found:
        return found
    return shutil.which("claude", path=os.pathsep.join(_install_folders()))


def _install_folders() -> list[str]:
    folders = [str(Path.home() / d) for d in INSTALL_DIRS]
    if os.environ.get("APPDATA"):   # npm's global folder on Windows
        folders.append(str(Path(os.environ["APPDATA"]) / "npm"))
    return folders


# the variables claude logs in with; it keeps them out of its own shell's environment
LOGIN_VARS = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY")


def login_args(env: dict[str, str]) -> list[str]:
    """report-31313dfd: claude leaves its login variable out of the shell it gives its agent,
    so a claude started from that shell (an evaluator's case run, the judge inside it) is "Not
    logged in" where that variable was the only login. When ``env`` has none and the user's env
    file (``judge.json``'s ``env_file``) holds a CLAUDE_CODE_OAUTH_TOKEN, the child reads it there
    through an apiKeyHelper: never copied, printed or written. Else nothing: claude's own
    login stands."""
    import json
    import shlex
    import subprocess
    import sys

    from iaso.judgment.decider import _env_file_key

    name = "CLAUDE_CODE_OAUTH_TOKEN"
    # only that token: an API key kept in the file for another tool would outrank a stored
    # subscription login and switch the child's account
    if any(env.get(n) for n in LOGIN_VARS) or not _env_file_key(None, name):
        return []
    package = str(Path(__file__).resolve().parents[3])   # the folder holding iaso
    code = (f"import sys; sys.path.insert(0, {package!r}); from iaso.judgment.decider import "
            f"_env_file_key; sys.stdout.write(_env_file_key(None, {name!r}) or '')")
    join = subprocess.list2cmdline if sys.platform == "win32" else shlex.join
    return ["--settings", json.dumps({"apiKeyHelper": join([sys.executable, "-P", "-c", code])})]


def claude_missing(path: str | None = None) -> str:
    """Why ``claude_binary(path)`` found nothing, in plain words: an update caught halfway (the
    installer's ``.claude-*`` temporary file where the command should be) says so, so it is not
    read as "not installed"."""
    folders = [*(path if path is not None else os.environ.get("PATH", "")).split(os.pathsep),
               *_install_folders()]
    for folder in filter(None, folders):
        try:
            if any(f.name.startswith(".claude-") for f in Path(folder).iterdir()):
                return "the claude command is being updated: try again in a minute"
        except OSError:
            continue
    return "the claude command was not found on this machine"
