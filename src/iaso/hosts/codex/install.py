"""``iaso hosts install|uninstall|status codex`` (sp4 4.1, SR-054).

Writes, idempotently and preserving every foreign entry:

- the ``AGENTS.md`` block (the CLI-only fallback, sp4 3.2);
- iaso's lifecycle, write-guard and synchronous question hooks in ``.codex/hooks.json``,
  each ``iaso hook <event> --host codex --format claude``;
- a marked block at the top of ``.codex/config.toml`` with the session marker
  ``shell_environment_policy.set.IASO_AGENT_SESSION = "codex"`` (skipped,
  and reported by ``status``, when the configuration already has its own
  ``shell_environment_policy``). No ``notify``: Codex ignores that key in a project's
  configuration and reports an error in every session; the Stop hook gives the summary.

The owner-terminal guard of ``approvals.require_owner`` holds whether or not the marker is
set; this adapter adds no owner-only path.
"""

from __future__ import annotations

import os
import shlex
import shutil
import tomllib
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from iaso.hosts.common import (
    MARKER_NAME,
    InstallError,
    InstallReport,
    adopt_git_hooks,
    context_file,
    has_block,
    instruction_block,
    is_iaso_command,
    isolated,
    json_text,
    launcher_argv,
    marker_lines,
    prompt_lines,
    read_json_object,
    read_text,
    remove_file,
    remove_shared_block,
    shared_argv,
    shell_command,
    upsert_block,
    write_file,
)
from iaso.hosts.neutral import STAND_IN_TOOL

HOST = "codex"
EVENTS = (("SessionStart", "session-start"), ("UserPromptSubmit", "prompt"),
          ("PreToolUse", "pre-tool"), ("PostToolUse", "question-answer"),
          ("Stop", "stop"))
MATCHERS = {"PreToolUse": "^(Bash|apply_patch)$", "PostToolUse": "^request_user_input$"}
STAND_IN_MATCHER = f"^{STAND_IN_TOOL}$"
TOML_BEGIN = "# >>> iaso (iaso hosts install codex) >>>"
TOML_END = "# <<< iaso <<<"
# SR-310: above the watchdog's hard limit (90 s) plus the stop grace, as the Claude plugin's hooks;
# a hook still running when Codex's timeout passes has its output dropped, so the agent sees no line
HOOK_TIMEOUT_S = 120


def host_argv(root: Path, argv: Sequence[str], *,
              which: Callable[[str], str | None] = shutil.which) -> list[str]:
    """``argv`` with its program as an absolute path, for what Codex itself runs (hooks): its
    app-server daemon starts hooks with the service's PATH (under systemd, no ~/.local/bin),
    so a bare ``uv`` that works from the owner's shell exits 127 there; a root-relative
    venv path would depend on the hook's working directory."""
    out = list(argv)
    if out and not (Path(out[0]).is_absolute() or out[0].startswith("/")):
        if "/" in out[0]:
            out[0] = (Path(root).resolve() / out[0]).as_posix()
        else:
            out[0] = which(out[0]) or out[0]
    return out


def hook_command(argv: Sequence[str], event: str) -> str:
    """A hook ``command`` of .codex/hooks.json: Codex runs it through the platform shell, so
    it is rendered by the one shell renderer (common.shell_command)."""
    return shell_command([*isolated(argv), "hook", event, "--host", HOST, "--format", "claude"])


def _paths(root: Path) -> tuple[Path, Path]:
    return root / ".codex" / "hooks.json", root / ".codex" / "config.toml"


# --------------------------------------------------------------------------- hooks.json


def _without_iaso(groups: Any, keep_stand_in: bool = False) -> list[Any]:
    """The event's matcher groups with iaso's handlers removed (empty groups dropped);
    ``keep_stand_in``: not ``hear_stand_in``'s, which ``refresh`` must leave in place."""
    out: list[Any] = []
    for group in groups if isinstance(groups, list) else []:
        if keep_stand_in and isinstance(group, dict) and group.get("matcher") == STAND_IN_MATCHER:
            out.append(group)
            continue
        if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
            out.append(group)
            continue
        kept = [h for h in group["hooks"]
                if not (isinstance(h, dict) and is_iaso_command(h.get("command")))]
        if kept:
            out.append({**group, "hooks": kept})
        elif not group["hooks"]:
            out.append(group)
    return out


def _hooks_data(path: Path, argv: Sequence[str] | None) -> dict[str, Any]:
    data = read_json_object(path)
    hooks = data.get("hooks", {})
    if not isinstance(hooks, dict):
        raise InstallError(f"{path}: 'hooks' is not an object; fix it first")
    hooks = dict(hooks)
    for event, name in EVENTS:
        groups = _without_iaso(hooks.get(event, []), keep_stand_in=argv is not None)
        if argv is not None:
            group = {"hooks": [{"type": "command", "command": hook_command(argv, name),
                                "timeout": HOOK_TIMEOUT_S}]}
            if event in MATCHERS:
                group["matcher"] = MATCHERS[event]
            groups.append(group)
        if groups:
            hooks[event] = groups
        else:
            hooks.pop(event, None)
    if hooks:
        data["hooks"] = hooks
    else:
        data.pop("hooks", None)
    return data


def hear_stand_in(root: Path) -> None:
    """DEC-407: a headless run's repository also logs the stand-in question tool's answers.
    Never part of ``install``: a changed hook would ask every owner to trust the hooks again."""
    hooks_path, _ = _paths(root)
    data = read_json_object(hooks_path)
    argv = _installed_argv(root) or host_argv(root, launcher_argv(root, "auto"))
    groups = data["hooks"]["PostToolUse"]
    if not any(g.get("matcher") == STAND_IN_MATCHER for g in groups if isinstance(g, dict)):
        groups.insert(0, {"matcher": STAND_IN_MATCHER, "hooks": [   # first: refresh appends its own
            {"type": "command", "command": hook_command(argv, "question-answer"),
             "timeout": HOOK_TIMEOUT_S}]})
        hooks_path.write_text(json_text(data), encoding="utf-8")


def installed_events(root: Path) -> list[str]:
    hooks_path, _ = _paths(root)
    try:
        data = read_json_object(hooks_path)
    except InstallError:
        return []
    hooks = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
    out = []
    for event, _name in EVENTS:
        for group in hooks.get(event) or []:
            if isinstance(group, dict) and any(
                    isinstance(h, dict) and is_iaso_command(h.get("command"))
                    for h in group.get("hooks") or []):
                out.append(event)
                break
    return out


# --------------------------------------------------------------------------- config.toml


def _strip_toml_block(text: str) -> str:
    start = text.find(TOML_BEGIN)
    end = text.find(TOML_END, start + 1) if start >= 0 else -1
    if start < 0 or end < 0:
        return text
    end += len(TOML_END)
    if text[end:end + 1] == "\n":
        end += 1
    return text[:start] + text[end:]


def _config_text(current: str) -> tuple[str, list[str]]:
    """``config.toml`` with iaso's block at the top, and the report lines."""
    foreign = _strip_toml_block(current)
    try:
        parsed = tomllib.loads(foreign)
    except ValueError as exc:
        raise InstallError(f".codex/config.toml is not valid TOML; fix it first ({exc})") from exc
    lines: list[str] = []
    body: list[str] = []
    if "shell_environment_policy" in parsed:
        lines.append(f"session marker not set: your shell_environment_policy is kept; add "
                     f"set.{MARKER_NAME} = \"codex\" to it to set it")
    else:
        body.append(f'shell_environment_policy.set.{MARKER_NAME} = "{HOST}"')
    if not body:
        return foreign, lines
    block = "\n".join([TOML_BEGIN, *body, TOML_END]) + "\n"
    text = block + ("\n" + foreign.lstrip("\n") if foreign.strip() else "")
    try:
        tomllib.loads(text)
    except ValueError as exc:  # never write a configuration Codex cannot read
        raise InstallError(f"iaso's block would make .codex/config.toml invalid ({exc})") from exc
    return text, lines


def config_state(root: Path) -> dict[str, bool]:
    _, config_path = _paths(root)
    text = read_text(config_path) or ""
    start = text.find(TOML_BEGIN)
    block = text[start:text.find(TOML_END, start + 1)] if start >= 0 else ""
    return {"marker": MARKER_NAME in block}


# --------------------------------------------------------------------------- commands


def install(root: Path, *, launcher: str = "auto", dry_run: bool = False,
            argv: Sequence[str] | None = None) -> InstallReport:
    root = Path(root)
    report = InstallReport()
    argv = list(argv) if argv else launcher_argv(root, launcher)
    hooks_path, config_path = _paths(root)
    hooks_data = _hooks_data(hooks_path, host_argv(root, argv))
    config_text, lines = _config_text(read_text(config_path) or "")
    context = context_file(root, HOST)
    block = instruction_block(shared_argv(root, context, argv), HOST, hooks=True)
    upsert_block(root, context, block, report, dry_run)
    write_file(root, hooks_path, json_text(hooks_data), report, dry_run)
    if config_text.strip():
        write_file(root, config_path, config_text, report, dry_run)
    report.lines.extend(lines)
    adopt_git_hooks(root, report, dry_run)
    report.lines.append("trust iaso's hooks once in Codex (it keeps a hash per hook) so "
                        "they run; until then the AGENTS.md fallback applies")
    return report


def _installed_argv(root: Path) -> list[str] | None:
    """The launcher the installed SessionStart hook already runs (its command up to ``hook``)."""
    try:
        groups = read_json_object(_paths(root)[0]).get("hooks", {}).get("SessionStart") or []
        for group in groups:
            for h in group.get("hooks") or []:
                if isinstance(h, dict) and is_iaso_command(h.get("command")):
                    tokens = shlex.split(h["command"], posix=os.name != "nt")
                    return tokens[:tokens.index("hook")] or None
    except (InstallError, AttributeError, ValueError):
        pass
    return None


def refresh(root: Path) -> bool:
    """At Codex's session start: when this iaso (the checkout's own code, so main's once landed)
    would write a different .codex/hooks.json than the installed one, reinstall. No version
    stamp: a stamp would change on every release and ask the owner to trust the hooks again
    each time; comparing content asks only when the hooks really changed."""
    hooks_path, _ = _paths(root)
    if not installed_events(root):
        return False
    try:
        argv = _installed_argv(root)    # keep it: `auto` depends on the caller PATH
        want = _hooks_data(hooks_path, argv or host_argv(root, launcher_argv(root, "auto")))
        have = read_json_object(hooks_path)
    except InstallError:
        return False
    if want == have:
        return False
    install(root, argv=argv)
    return True


def uninstall(root: Path, *, dry_run: bool = False) -> InstallReport:
    root = Path(root)
    report = InstallReport()
    hooks_path, config_path = _paths(root)
    if hooks_path.exists():
        data = _hooks_data(hooks_path, None)
        if data:
            write_file(root, hooks_path, json_text(data), report, dry_run)
        else:
            remove_file(root, hooks_path, report, dry_run)
    current = read_text(config_path)
    if current is not None and TOML_BEGIN in current:
        rest = _strip_toml_block(current).lstrip("\n")
        if rest.strip():
            write_file(root, config_path, rest, report, dry_run)
        else:
            remove_file(root, config_path, report, dry_run)
    remove_shared_block(root, HOST, report, dry_run)
    return report


def status(root: Path) -> list[str]:
    root = Path(root)
    events = installed_events(root)
    state = config_state(root)
    lines = ["hooks: " + (", ".join(events) if events else "not installed")
             + " (.codex/hooks.json; Codex asks you to trust them once)",
             "instruction block: " + ("present" if has_block(context_file(root, HOST))
                                      else "missing") + " (AGENTS.md, iaso turn start/end)"]
    lines += marker_lines(state["marker"], "through shell_environment_policy in "
                          ".codex/config.toml")
    if "PostToolUse" in events:
        lines.append("proof answers: synchronous request_user_input where Codex offers it; "
                     "async question replies leave the proof open")
    lines += prompt_lines(root, "UserPromptSubmit" in events, "UserPromptSubmit")
    return lines
