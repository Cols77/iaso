"""Shared install helpers of the Codex and Hermes adapters (sp4 4, 3.2).

Every adapter is thin: it writes a few files from templates, idempotently, preserving every
foreign entry, and leaves the CLI-only fallback (an instruction block plus ``iaso turn
start`` and ``iaso turn end``) on every host. No adapter imports another adapter; they share
only this module and ``iaso.hosts.neutral``.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Any

from iaso.confirm import SELF_RECORDED

IS_WINDOWS = os.name == "nt"
MARKER_NAME = "IASO_AGENT_SESSION"
BLOCK_BEGIN = "<!-- iaso:begin -->"
BLOCK_END = "<!-- iaso:end -->"
HOSTS = ("codex", "hermes")

# sp4 3.2: said by `iaso hosts status` on a host whose adapter cannot set the marker
NO_MARKER_LINE = ("no session marker on this host: owner-only commands require an "
                  "interactive terminal")
TRUST_LINE = ("trust model: iaso's log is hash-chained and tamper-evident, not tamper-proof "
              "against a malicious agent; relayed approvals are listed at the merge boundary "
              "for your glance")
# R13 Q4: a chat "ok" confirms on a host without a prompt hook, labelled everywhere
FALLBACK_PROMPT_LINE = ("prompts: CLI-only fallback (the agent runs iaso turn start): a chat "
                        "\"ok\" still confirms, and every such confirmation is labelled "
                        f"\"{SELF_RECORDED}\"")


class InstallError(RuntimeError):
    """The installer refuses to touch a file it cannot read safely."""


@dataclass
class InstallReport:
    lines: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- launcher


def _venv_python(root: Path) -> Path | None:
    candidates = ((".venv/Scripts/python.exe", ".venv/bin/python") if IS_WINDOWS
                  else (".venv/bin/python", ".venv/Scripts/python.exe"))
    for rel in candidates:
        if (root / rel).exists():
            return root / rel
    return None


def _inside(path: str, directory: Path) -> bool:
    try:
        Path(path).resolve().relative_to(directory.resolve())
    except (OSError, ValueError):
        return False
    return True


def launcher_argv(root: Path, requested: str = "auto", *,
                  which: Callable[[str], str | None] = shutil.which) -> list[str]:
    """How the host runs iaso from the repository root: ``iaso`` when on PATH (and not
    only because this project's venv is active), else the project's venv interpreter
    (relative to the root, where every host starts its hooks), else ``uv run --no-sync
    iaso``."""
    root = Path(root)
    venv = _venv_python(root)
    if requested == "path":
        return ["iaso"]
    if requested == "uv":
        return ["uv", "run", "--no-sync", "iaso"]
    if requested == "venv":
        rel = (venv.relative_to(root).as_posix() if venv is not None else
               (".venv/Scripts/python.exe" if IS_WINDOWS else ".venv/bin/python"))
        return [rel, "-m", "iaso"]
    if requested != "auto":
        raise InstallError(f"unknown launcher '{requested}' (path, venv, uv or auto)")
    found = which("iaso")
    if found and not _inside(found, root / ".venv"):
        return ["iaso"]
    if venv is not None:
        return [venv.relative_to(root).as_posix(), "-m", "iaso"]
    return ["uv", "run", "--no-sync", "iaso"]


_BLOCK_LAUNCHER = re.compile(r"^- `(.+) brief` prints the current intent", re.MULTILINE)


def _machine_local(argv: Sequence[str]) -> bool:
    return any(part.startswith("/") or PureWindowsPath(part).is_absolute() for part in argv)


def shared_argv(root: Path, path: Path, argv: Sequence[str]) -> list[str]:
    """The launcher for the instruction block in ``path``, a file usually committed and
    shared, so never one machine's absolute path (a host's own configuration may hold one):
    ``argv`` when portable, else the portable one the block already names, else ``auto``."""
    if not _machine_local(argv):
        return list(argv)
    found = _BLOCK_LAUNCHER.search(read_text(path) or "")
    if found:
        try:
            current = shlex.split(found.group(1))
        except ValueError:
            current = []
        if current and not _machine_local(current):
            return current
    return launcher_argv(root, "auto")


def isolated(argv: Sequence[str]) -> list[str]:
    """``argv`` for what a host starts by itself: with ``-P`` Python loads no module from the
    folder it starts in, the project's."""
    out = list(argv)
    if "-m" in out and "-P" not in out:
        out.insert(out.index("-m"), "-P")
    return out


def command_line(argv: Sequence[str]) -> str:
    """One command line for an agent to type (POSIX quoting; Windows paths use forward
    slashes, which bash and PowerShell both run)."""
    return " ".join(shlex.quote(part) for part in argv)


def shell_command(argv: Sequence[str], *, windows: bool = IS_WINDOWS) -> str:
    """The command line a host runs through the platform shell (a hook ``command``).

    The one renderer of every command iaso writes into a host's configuration for its shell
    to run: on POSIX, ``sh`` quoting; on Windows the line must run in both cmd and PowerShell
    (Codex uses either), so the program path takes backslashes and no token is quoted. A
    POSIX single quote, or a quoted program path, runs in neither; a token that would need
    quoting is refused (choose ``--launcher path`` or ``uv``)."""
    if not windows:
        return " ".join(shlex.quote(part) for part in argv)
    parts = list(argv)
    if parts:
        parts[0] = parts[0].replace("/", "\\")
    unsafe = set(" \t\"'&|<>^%()`$;,@{}")
    for part in parts:
        if not part or unsafe.intersection(part):
            raise InstallError(f"cannot write a hook command that cmd and PowerShell both run "
                               f"for the argument {part!r}; choose another launcher "
                               "(--launcher path or uv)")
    return " ".join(parts)


def is_iaso_command(command: Any) -> bool:
    """A command string this installer wrote (``... iaso hook <event> --host ...``)."""
    return isinstance(command, str) and " hook " in f" {command} " and "iaso" in command \
        and "--host" in command


# --------------------------------------------------------------------------- files


def rel(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:      # a file outside the project (Hermes's profile): its full path
        return path.as_posix()


def read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise InstallError(f"cannot read {path}: {exc}") from exc


def write_file(root: Path, path: Path, content: str, report: InstallReport,
               dry_run: bool) -> None:
    """Write ``content`` when it differs, keeping the file's own line endings (CRLF stays
    CRLF; new files get LF)."""
    if read_text(path) == content:
        return
    report.changed.append(rel(root, path))
    if dry_run:
        return
    try:
        crlf = b"\r\n" in path.read_bytes()
    except OSError:
        crlf = False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\r\n" if crlf else "\n")


def remove_file(root: Path, path: Path, report: InstallReport, dry_run: bool,
                stop: Path | None = None) -> None:
    if not path.exists():
        return
    report.changed.append(rel(root, path))
    if dry_run:
        return
    path.unlink()
    parent = path.parent
    while parent not in (root, stop) and parent.is_dir() and not any(parent.iterdir()):
        parent.rmdir()
        parent = parent.parent


def _strip_block(text: str) -> tuple[str, bool]:
    start = text.find(BLOCK_BEGIN)
    end = text.find(BLOCK_END, start + 1) if start >= 0 else -1
    if start < 0 or end < 0:
        return text, False
    end += len(BLOCK_END)
    if text[end:end + 1] == "\n":
        end += 1
    return text[:start] + text[end:], True


def upsert_block(root: Path, path: Path, body: str, report: InstallReport,
                 dry_run: bool) -> None:
    """Exactly one marked iaso block in ``path``, the owner's own text untouched."""
    current = read_text(path) or ""
    block = f"{BLOCK_BEGIN}\n{body.rstrip()}\n{BLOCK_END}\n"
    stripped, found = _strip_block(current)
    if found:
        start = current.find(BLOCK_BEGIN)
        new = stripped[:start] + block + stripped[start:]
    else:
        sep = "" if not current or current.endswith("\n\n") else (
            "\n" if current.endswith("\n") else "\n\n")
        new = current + sep + block
    write_file(root, path, new, report, dry_run)


def remove_block(root: Path, path: Path, report: InstallReport, dry_run: bool) -> None:
    current = read_text(path)
    if current is None:
        return
    stripped, found = _strip_block(current)
    if not found:
        return
    if stripped.strip():
        write_file(root, path, stripped.rstrip("\n") + "\n", report, dry_run)
    else:
        remove_file(root, path, report, dry_run)


def has_block(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    return BLOCK_BEGIN in text and BLOCK_END in text


def read_json_object(path: Path) -> dict[str, Any]:
    text = read_text(path)
    if text is None or not text.strip():
        return {}
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise InstallError(f"{path} is not valid JSON; fix it first ({exc})") from exc
    if not isinstance(data, dict):
        raise InstallError(f"{path} is not a JSON object; fix it first")
    return data


def json_text(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


# --------------------------------------------------------------------------- instructions


def instruction_block(argv: Sequence[str], host: str, *, hooks: bool) -> str:
    """The always-loaded instruction block (sp4 3.2): the same content as the Claude Code
    ``CLAUDE.md`` block, plus the CLI-only fallback."""
    iaso = command_line(argv)
    when = ("When no iaso lines reach your context at the start of a task (the host's hooks "
            "are not active), run" if hooks else "At the start of every task run")
    return "\n".join([
        "## iaso",
        "",
        "- Records of the owner's intent live in `.iaso/` (an old records folder is kept) "
        "(INT, SR,",
        "  DEC, FEAT, NC); the test map is `.iaso/test_map.txt`.",
        "- Write a request down as proposed records only when the owner asks you to, never "
        "unprompted;",
        "  new behaviour reaches the owner as a question or an intent. Record it, for the "
        "judge to",
        "  validate, with `" + iaso + " capture`; ask the owner to read nothing back; it "
        "never blocks the work.",
        f"- `{iaso} brief` prints the current intent; `{iaso} show <ID>` prints a record's",
        f"  examples and tests; `{iaso} explain <words>` says why something exists.",
        f"- {when} `{iaso} turn start --session <id>` with the owner's message on stdin",
        f"  (or `--prompt-file F`), and before your final reply `{iaso} turn end --session "
        "<id>`;",
        "  read their output and follow any instruction they print. Put the summary "
        "`turn end`",
        "  prints in your final reply as printed: a bare \"ok\" confirms only what the "
        "owner saw.",
        "- A message `/iaso <words>` is the owner asking about the project in plain words:",
        f"  resolve them to records (`{iaso} explain`, `{iaso} status`, `{iaso} show`) "
        "and",
        "  answer in the owner's terms, not code terms.",
        f"- `/iaso idea <words>` was saved by iaso as the owner's idea. `{iaso} ideas` lists "
        "the ideas,",
        f"  `{iaso} ideas next` prints the question that proposes one (`{iaso} ideas start "
        "<id>` only on",
        f"  their yes), and `{iaso} overview` says where the project stands.",
        f"- `/iaso models` (SR-481): run `{iaso} models menu --json`, ask the owner one "
        "question per part",
        "  with your question tool (current model named, recommended one first with its "
        "reason), then",
        f"  save each answered part with `{iaso} models set <part> <provider>:<model>`; a "
        "skipped part stays.",
        "- iaso's judge approves on the owner's behalf; no approval command exists",
        "  (approve, revoke, relay are refused); never run",
        f"  config auto-approve (adapter: {host}).",
    ])


# --------------------------------------------------------------------------- status


def marker_lines(marker: bool, how: str) -> list[str]:
    """The guard's status: the marker when the adapter sets it, else the 3.2 line."""
    if marker:
        return [f"session marker: {MARKER_NAME} set {how}; owner-only commands also require "
                "an interactive terminal", TRUST_LINE]
    return [NO_MARKER_LINE, TRUST_LINE]


def self_recorded_count(root: Path) -> int:
    """Valid confirmations standing on a message the agent recorded itself (R13 Q4): the
    approvals ``iaso relay`` marked ``self_recorded`` (confirm.is_self_recorded)."""
    try:
        from iaso.api import open_core
        from iaso.confirm import self_recorded_approvals

        core = open_core(root)
        return self_recorded_approvals(core.events(), core.config.approve.affirmations)
    except Exception:  # noqa: BLE001 - status never fails on a broken log
        return 0


def prompt_lines(root: Path, prompt_hook: bool, how: str) -> list[str]:
    """Where the owner's prompts come from, and the Q4 label when the agent records them."""
    count = self_recorded_count(root)
    lines = [f"prompts: recorded by the host's prompt hook ({how})" if prompt_hook
             else FALLBACK_PROMPT_LINE]
    if count or not prompt_hook:
        lines.append(f"confirmations resting on a {SELF_RECORDED}: {count}")
    return lines


# --------------------------------------------------------------------------- shared block

# What each adapter leaves in the repository, by path only (no adapter imports another).
ADAPTER_FILES = {
    "codex": (".codex/hooks.json", ".codex/config.toml"),
    "hermes": (".hermes/plugins/iaso/plugin.yaml",),
}


def adapter_installed(root: Path, host: str) -> bool:
    """Whether ``host``'s adapter files carry iaso's entries."""
    if host == "hermes":
        from iaso.hosts.hermes import install as hermes_install
        if hermes_install.bound_root(hermes_install.plugin_dir()) == root.resolve():
            return True
    for name in ADAPTER_FILES.get(host, ()):
        path = root / name
        text = read_text(path) if path.exists() else None
        if text is None:
            continue
        if host != "codex" or "iaso hook" in text or "# >>> iaso" in text:
            return True
    return False


def context_file(root: Path, host: str) -> Path:
    """Select a nonempty root-local context without shadowing another host's rules."""
    if host == "hermes":
        # Hermes first selects the first regular Hermes-named file, then falls
        # through to the AGENTS context type if that file is empty/unreadable.
        for name in (".hermes.md", "HERMES.md"):
            candidate = root / name
            if not candidate.is_file():
                continue
            try:
                if candidate.read_text(encoding="utf-8").strip():
                    return candidate
            except (OSError, UnicodeDecodeError):
                pass
            break
        for name in ("AGENTS.override.md", "AGENTS.md", "agents.md"):
            candidate = root / name
            if not candidate.is_file():
                continue
            try:
                if candidate.read_text(encoding="utf-8").strip():
                    return candidate
            except (OSError, UnicodeDecodeError):
                continue
        for name in ("CLAUDE.md", "claude.md"):
            candidate = root / name
            if not candidate.is_file():
                continue
            try:
                if candidate.read_text(encoding="utf-8").strip():
                    return candidate
            except (OSError, UnicodeDecodeError):
                continue
    return root / "AGENTS.md"


def remove_shared_block(root: Path, host: str, report: InstallReport, dry_run: bool) -> None:
    """Remove the instruction block unless another installed adapter still reads it."""
    path = context_file(root, host)
    others = [h for h in HOSTS if h != host and adapter_installed(root, h)
              and context_file(root, h) == path]
    if others:
        report.lines.append(f"{rel(root, path)} block kept: still used by "
                            + ", ".join(others))
        return
    remove_block(root, path, report, dry_run)


def missing_git_hooks(root: Path) -> list[str] | None:
    """SR-552: the iaso git hooks not installed in the repository (None: no git repository)."""
    import subprocess

    from iaso.boundary import premerge as pm
    from iaso.boundary import prepush
    from iaso.launcher import repo_hooks_env

    try:
        path = subprocess.run(["git", "rev-parse", "--git-path", "hooks"], cwd=root, text=True,
                              capture_output=True, check=True,
                              env=repo_hooks_env()).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    hooks = Path(path) if Path(path).is_absolute() else Path(root) / path
    wanted = {**pm.MARKERS, "pre-push": prepush.HOOK_MARKER}
    return [n for n, m in wanted.items()
            if not (hooks / n).is_file() or m not in (hooks / n).read_text("utf-8", "replace")]


def adopt_git_hooks(root: Path, report: InstallReport, dry_run: bool) -> None:
    """SR-552: the one git-hook step of every host install: install iaso's hooks (a foreign
    hook is kept and reported), then say plainly which are still missing."""
    import sys

    from iaso.hosts.claude_code.install import git_adoption

    git_adoption(root, sys.executable, report.lines, dry_run)
    missing = None if dry_run else missing_git_hooks(root)
    if missing:
        report.lines.append("git hooks missing or not iaso's: " + ", ".join(missing))
    elif missing is None and not dry_run:
        report.lines.append("git hooks missing: no git repository here")
