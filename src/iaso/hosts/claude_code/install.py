"""``iaso hooks install|uninstall|status`` (alias ``iaso install claude-code``), spec 6.7.

Merges iaso's entries into ``.claude/settings.json`` idempotently, preserving every
non-iaso entry: the hooks whose modules exist in this build, the status line, the session
marker ``IASO_AGENT_SESSION`` and the ``permissions.deny`` rules of the self-approval guard
(spec 5.6). Writes the skills (with their reference files), the slash command and a marked
``CLAUDE.md`` block, and the git ``commit-msg`` hook through BRIDGE's
``install_commit_msg_hook``. The grounding skill is ``iaso-records`` (SR-120, DEC-036: a
skill named ``iaso`` took ``/iaso`` from the command); the copy an earlier install wrote
under ``.claude/skills/iaso`` is removed.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import os
import re
import shutil
import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from iaso.guard import legacy_forms

IS_WINDOWS = os.name == "nt"
MARKER_NAME = "IASO_AGENT_SESSION"
MARKER_VALUE = "claude-code"
POST_EDIT_MATCHER = "Edit|Write|MultiEdit|NotebookEdit"
BLOCK_BEGIN = "<!-- iaso:begin -->"
BLOCK_END = "<!-- iaso:end -->"
COMMIT_MSG_MARK = "iaso trailers check-msg"

# (hook name, Claude Code event, matcher, async)
HOOKS: tuple[tuple[str, str, str | None, bool], ...] = (
    ("session-start", "SessionStart", None, False),
    ("prompt", "UserPromptSubmit", None, False),
    ("post-edit", "PostToolUse", POST_EDIT_MATCHER, True),
    # SR-111: synchronous, after the async tracker, so what it prints reaches the agent
    ("edit-check", "PostToolUse", POST_EDIT_MATCHER, False),
    ("stop", "Stop", None, False),
    ("subagent-stop", "SubagentStop", None, False),
    ("session-end", "SessionEnd", None, False),
    # SHOW S4: refuses the edit tools while the gate of the session is closed (a shell script,
    # `templates/gate.sh`, copied to `.claude/iaso/gate.sh`; `iaso hook pre-tool` is the
    # Python route of the same decision)
    ("pre-tool", "PreToolUse", POST_EDIT_MATCHER, False),
)
# the tools the plugin's pre-tool hook sees, and its time limit (plugin/hooks/hooks.json)
PLUGIN_PRE_TOOL_MATCHER = (f"Bash|{POST_EDIT_MATCHER}|Read|Grep|Glob|Agent|Task|"
                           "AskUserQuestion|mcp__iaso_ask__ask_owner")
PLUGIN_PRE_TOOL_TIMEOUT_S = 10
GATE_SCRIPT = ".claude/iaso/gate.sh"
GATE_COMMAND = 'sh "$CLAUDE_PROJECT_DIR/' + GATE_SCRIPT + '"'
# hook names whose module is not named after them
HOOK_MODULE = {"pre-tool": "pretool"}
# The command forms the deny rules name come from the one guard table (``iaso.guard``,
# SP7 4.3): the plugin's pre-tool hook and the mod deny the same set. Among them: the agent
# never logs a prompt itself where the prompt hook runs (`turn start`, `hook prompt`), only the
# owner chooses a side of an intent conflict (`conflict choose`, sp6 8.4), and the panel's own
# steps (`mod hello|press|typed`) are never the agent's.
GUARDED = tuple(legacy_forms())
STANDARD_PREFIXES = ("iaso", "uv run iaso", "python -m iaso")
_IASO_COMMAND = re.compile(r"(?:^|[\s\"'/\\])iaso(?:\.exe)?[\"']?\s+(?:hook\s|statusline\b)"
                            r"|\.claude/iaso/gate\.sh")
_IASO_DENY = re.compile(r"iaso (?:" + "|".join(re.escape(f) for f in GUARDED) + r"):\*\)$"
                         r"|IASO_AGENT_SESSION|"
                         r"^(?:Edit|Write|MultiEdit)\(\.iaso/log/\*\*\)$")


class InstallError(RuntimeError):
    """The installer refuses to touch a file it cannot read safely."""


@dataclass(frozen=True)
class Launcher:
    kind: str           # path | venv | uv
    hook_prefix: str    # what settings.json runs (hooks, status line)
    agent_prefix: str   # what the agent types in its shell (skill, slash command)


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


def choose_launcher(root: Path, requested: str = "auto", *,
                    which: Callable[[str], str | None] = shutil.which) -> Launcher:
    """``iaso`` when on PATH (and not only because this project's venv is active), else
    the project's venv interpreter, else ``uv run --no-sync iaso``."""
    root = Path(root)
    path_launcher = Launcher("path", "iaso", "iaso")
    uv_launcher = Launcher("uv", "uv run --no-sync iaso", "uv run --no-sync iaso")
    venv = _venv_python(root)

    def venv_launcher(python: Path) -> Launcher:
        rel = python.relative_to(root).as_posix()
        return Launcher("venv", f'"$CLAUDE_PROJECT_DIR/{rel}" -P -m iaso',
                        f"{rel} -m iaso")

    if requested == "path":
        return path_launcher
    if requested == "uv":
        return uv_launcher
    if requested == "venv":
        if venv is None:
            default = ".venv/Scripts/python.exe" if IS_WINDOWS else ".venv/bin/python"
            return venv_launcher(root / default)
        return venv_launcher(venv)
    if requested != "auto":
        raise InstallError(f"unknown launcher '{requested}' (path, venv, uv or auto)")
    found = which("iaso")
    if found and not _inside(found, root / ".venv"):
        return path_launcher
    if venv is not None:
        return venv_launcher(venv)
    return uv_launcher


# --------------------------------------------------------------------------- settings


def available_hooks() -> list[str]:
    """The hooks whose modules exist in this build."""
    out = []
    for name, *_ in HOOKS:
        module = "iaso.hosts.claude_code." + HOOK_MODULE.get(name, name.replace("-", "_"))
        try:
            found = importlib.util.find_spec(module) is not None
        except (ImportError, ValueError):
            found = False
        if found:
            out.append(name)
    return out


def is_iaso_command(command: Any) -> bool:
    return isinstance(command, str) and _IASO_COMMAND.search(command) is not None


def deny_rules(launcher: Launcher) -> list[str]:
    prefixes = list(STANDARD_PREFIXES)
    if launcher.agent_prefix not in prefixes:
        prefixes.append(launcher.agent_prefix)
    rules = [f"Bash({prefix} {command}:*)" for command in GUARDED for prefix in prefixes]
    rules.append(f"Bash(*{MARKER_NAME}*)")
    rules += [f"{tool}({d}/log/**)" for tool in ("Edit", "Write", "MultiEdit") for d in (".iaso",)]
    return rules


def is_iaso_deny(rule: Any) -> bool:
    return isinstance(rule, str) and _IASO_DENY.search(rule) is not None


def _strip_iaso_hooks(settings: dict[str, Any]) -> None:
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        return
    for event in list(hooks):
        groups = hooks[event]
        if not isinstance(groups, list):
            continue
        kept_groups = []
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                kept_groups.append(group)
                continue
            kept = [h for h in group["hooks"]
                    if not (isinstance(h, dict) and is_iaso_command(h.get("command")))]
            if kept:
                kept_groups.append({**group, "hooks": kept})
        if kept_groups:
            hooks[event] = kept_groups
        else:
            del hooks[event]
    if not hooks:
        del settings["hooks"]


def merge_settings(settings: dict[str, Any], launcher: Launcher, hooks: Sequence[str],
                   report: InstallReport | None = None) -> dict[str, Any]:
    """``settings`` with iaso's entries (re)written; every other entry kept."""
    out = copy.deepcopy(settings)
    _strip_iaso_hooks(out)
    wanted = set(hooks)
    for name, event, matcher, is_async in HOOKS:
        if name not in wanted:
            continue
        command = GATE_COMMAND if name == "pre-tool" else f"{launcher.hook_prefix} hook {name}"
        hook: dict[str, Any] = {"type": "command", "command": command}
        if is_async:
            hook["async"] = True
        group: dict[str, Any] = {"matcher": matcher} if matcher else {}
        group["hooks"] = [hook]
        out.setdefault("hooks", {}).setdefault(event, []).append(group)
    status_line = out.get("statusLine")
    if status_line is None or (isinstance(status_line, dict)
                               and is_iaso_command(status_line.get("command"))):
        out["statusLine"] = {"type": "command", "command": f"{launcher.hook_prefix} statusline"}
    elif report is not None:
        report.lines.append("iaso: status line kept: a non-iaso statusLine is already set "
                            f"(run `{launcher.agent_prefix} statusline` from it to show iaso)")
    env = out.setdefault("env", {})
    env[MARKER_NAME] = MARKER_VALUE
    permissions = out.setdefault("permissions", {})
    deny = [r for r in permissions.get("deny", []) if not is_iaso_deny(r)]
    for rule in deny_rules(launcher):
        if rule not in deny:
            deny.append(rule)
    permissions["deny"] = deny
    return out


def unmerge_settings(settings: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(settings)
    _strip_iaso_hooks(out)
    status_line = out.get("statusLine")
    if isinstance(status_line, dict) and is_iaso_command(status_line.get("command")):
        del out["statusLine"]
    env = out.get("env")
    if isinstance(env, dict):
        env.pop(MARKER_NAME, None)
        if not env:
            del out["env"]
    permissions = out.get("permissions")
    if isinstance(permissions, dict) and isinstance(permissions.get("deny"), list):
        permissions["deny"] = [r for r in permissions["deny"] if not is_iaso_deny(r)]
        if not permissions["deny"]:
            del permissions["deny"]
        if not permissions:
            del out["permissions"]
    return out


def _settings_path(root: Path) -> Path:
    return root / ".claude" / "settings.json"


def read_settings(root: Path) -> dict[str, Any]:
    path = _settings_path(root)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8") or "{}")
    except (OSError, ValueError) as exc:
        raise InstallError(f"{path} is not valid JSON ({exc}); fix it, then run install "
                           "again. Nothing was written.") from exc
    if not isinstance(data, dict):
        raise InstallError(f"{path} is not a JSON object; nothing was written")
    return data


def _dump(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


# --------------------------------------------------------------------------- files


# The plugin's command reads the skills' reference files under its own root; this install
# copies them under the project's ``.claude/skills/``.
PLUGIN_SKILLS = "${CLAUDE_PLUGIN_ROOT}/skills/"
LOCAL_SKILLS = ".claude/skills/"
# Skills an earlier install wrote under another name: the folder, and how its description
# began (only a copy that still says so is iaso's to remove).
RETIRED_SKILLS = {"iaso": "description: Ground work in this repository's iaso records"}


def template(name: str, launcher: Launcher) -> str:
    text = (Path(__file__).parent / "templates" / name).read_text(encoding="utf-8")
    return text.replace("{iaso}", launcher.agent_prefix).replace(PLUGIN_SKILLS, LOCAL_SKILLS)


def skill_names() -> list[str]:
    """Every skill shipped under ``templates/skills/<name>/SKILL.md`` (sp2 9.1: the
    ``iaso-records`` skill and ``iaso-clarify`` beside it)."""
    base = Path(__file__).parent / "templates" / "skills"
    if not base.is_dir():
        return []
    return sorted(d.name for d in base.iterdir() if (d / "SKILL.md").is_file())


def skill_files() -> list[str]:
    """Every file of every skill, ``skills/<name>/<path>`` under ``templates/``: the
    ``SKILL.md`` and the reference files it links (``references/...``)."""
    base = Path(__file__).parent / "templates" / "skills"
    out = []
    for name in skill_names():
        for path in sorted((base / name).rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                out.append(path.relative_to(base.parent).as_posix())
    return out


def retired_skills(root: Path) -> list[Path]:
    """The folders under ``.claude/skills`` an earlier install wrote under a retired name
    and that are still iaso's (their ``SKILL.md`` begins as iaso wrote it)."""
    out = []
    for name, description in RETIRED_SKILLS.items():
        folder = Path(root) / ".claude" / "skills" / name
        try:
            head = (folder / "SKILL.md").read_text(encoding="utf-8").splitlines()[:3]
        except (OSError, UnicodeDecodeError):
            continue
        if head[:2] == ["---", f"name: {name}"] and any(
                line.startswith(description) for line in head):
            out.append(folder)
    return out


def _remove_tree(folder: Path, root: Path, report: InstallReport, dry_run: bool,
                 why: str = "") -> None:
    """Remove ``folder`` (iaso's own files only were found in it) and report it."""
    rel = folder.relative_to(root).as_posix()
    report.changed.append(rel)
    if not dry_run:
        shutil.rmtree(folder, ignore_errors=True)
    report.lines.append(f"iaso: {'would remove' if dry_run else 'removed'} {rel}{why}")


def _write(path: Path, content: str, report: InstallReport, root: Path, dry_run: bool) -> None:
    rel = path.relative_to(root).as_posix()
    try:
        current = path.read_text(encoding="utf-8")
    except OSError:
        current = None
    if current == content:
        report.lines.append(f"iaso: {rel} unchanged")
        return
    report.changed.append(rel)
    if dry_run:
        report.lines.append(f"iaso: would write {rel}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")
    report.lines.append(f"iaso: wrote {rel}")


_BLOCK_RE = re.compile(re.escape(BLOCK_BEGIN) + r".*?" + re.escape(BLOCK_END) + r"\n?",
                       re.DOTALL)


def with_block(text: str, block: str) -> str:
    block = block if block.endswith("\n") else block + "\n"
    if _BLOCK_RE.search(text):
        return _BLOCK_RE.sub(lambda _: block, text, count=1)
    if not text:
        return block
    return text + ("" if text.endswith("\n") else "\n") + "\n" + block


def without_block(text: str) -> str:
    stripped = _BLOCK_RE.sub("", text)
    if stripped != text:
        stripped = stripped.rstrip("\n") + "\n" if stripped.strip() else ""
    return stripped


def _commit_msg_hook(root: Path, interpreter: str, report: InstallReport,
                     dry_run: bool) -> None:
    try:
        from iaso.claims import install_commit_msg_hook
    except ImportError:
        report.lines.append("iaso: commit-msg hook skipped: the trailer check (iaso.claims) "
                            "is not available in this build")
        return
    if dry_run:
        report.lines.append("iaso: would install the git commit-msg hook")
        return
    try:
        path = install_commit_msg_hook(root, interpreter)
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        report.lines.append(f"iaso: commit-msg hook not installed: {exc}")
        return
    report.lines.append(f"iaso: commit-msg hook installed ({path})")


# --------------------------------------------------------------------------- commands


def install(root: Path, *, launcher: Launcher | str = "auto", dry_run: bool = False,
            hooks: Iterable[str] | None = None, interpreter: str | None = None,
            commit_hook: bool = True) -> InstallReport:
    root = Path(root)
    report = InstallReport()
    chosen = launcher if isinstance(launcher, Launcher) else choose_launcher(root, launcher)
    names = list(available_hooks() if hooks is None else hooks)
    settings = read_settings(root)
    merged = merge_settings(settings, chosen, names, report)
    settings_path = _settings_path(root)
    current = settings_path.read_text(encoding="utf-8") if settings_path.exists() else None
    new = _dump(merged)
    if current is not None and json.loads(current) == merged:
        new = current
    _write(settings_path, new, report, root, dry_run)
    report.lines.append(f"iaso: launcher {chosen.kind}: {chosen.hook_prefix}")
    report.lines.append("iaso: hooks " + (", ".join(names) if names else "none")
                        + f"; status line; {MARKER_NAME}; deny rules")
    claude = root / ".claude"
    for rel in skill_files():
        _write(claude / rel, template(rel, chosen), report, root, dry_run)
    for folder in retired_skills(root):
        _remove_tree(folder, root, report, dry_run, " (the skill is now iaso-records)")
    _write(claude / "commands" / "iaso.md", template("iaso-command.md", chosen), report,
           root, dry_run)
    if "pre-tool" in names:
        _write(root / GATE_SCRIPT, template("gate.sh", chosen), report, root, dry_run)
    claude_md = root / "CLAUDE.md"
    try:
        text = claude_md.read_text(encoding="utf-8")
    except OSError:
        text = ""
    _write(claude_md, with_block(text, template("claude-md-block.md", chosen)), report, root,
           dry_run)
    if commit_hook:
        _commit_msg_hook(root, interpreter or sys.executable, report, dry_run)
        git_adoption(root, interpreter or sys.executable, report.lines, dry_run)
    return report


def git_adoption(root: Path, interpreter: str, lines: list[str], dry_run: bool) -> None:
    """The git side of adopting a repository (sp6 7.1, 10; R15, R17): the record merge
    driver, the quick merge check (the pre-merge-commit and prepare-commit-msg hooks, no test
    run) and the push check
    (the pre-push hook, where the single full suite runs). R17 moves the full suite off the
    merge on the condition that it runs at push, so both hooks are installed together. They
    use the commit-msg hook's launcher; a hook iaso did not write is left untouched.
    Reported, never fatal."""
    try:
        from iaso.mergedriver import install as install_driver
        from iaso.mergedriver.gitconfig import launcher_for
    except ImportError:
        lines.append("iaso: record merge driver skipped: not available in this build")
    else:
        try:
            lines.extend(install_driver(root, launcher_for(interpreter), dry_run=dry_run))
        except Exception as exc:  # noqa: BLE001 - reported, never fatal
            lines.append(f"iaso: record merge driver not installed: {exc}")
    try:
        from iaso.boundary import premerge, prepush
        from iaso.present import owner_text
    except ImportError:
        return
    _adopt_hook(root, interpreter, lines, dry_run, "the quick merge check",
                premerge.hook_path, premerge.hook_text, premerge.install_hook,
                owner_text.PREMERGE_INSTALLED, owner_text.FOREIGN_HOOK)
    _adopt_hook(root, interpreter, lines, dry_run,
                "the quick check of merges finished by hand, rebases and cherry-picks",
                premerge.commit_hook_path, premerge.commit_hook_text,
                premerge.install_commit_hook, owner_text.COMMIT_HOLD_INSTALLED,
                owner_text.FOREIGN_COMMIT_HOOK)
    _adopt_hook(root, interpreter, lines, dry_run,
                "the quick check of fast-forwards into the main branch",
                premerge.post_hook_path, premerge.post_hook_text, premerge.install_post_hook,
                owner_text.POST_HOOK_INSTALLED, owner_text.FOREIGN_POST_HOOK)
    _adopt_hook(root, interpreter, lines, dry_run, "the landing job of merges finished by hand",
                premerge.land_hook_path, premerge.land_hook_text, premerge.install_land_hook,
                owner_text.LAND_HOOK_INSTALLED, owner_text.FOREIGN_LAND_HOOK)
    _adopt_hook(root, interpreter, lines, dry_run, "the check of owner entries at each commit",
                lambda r: premerge.hook_path(r, premerge.PRE_COMMIT),
                premerge.pre_commit_hook_text, premerge.install_pre_commit_hook,
                owner_text.PRE_COMMIT_INSTALLED, owner_text.FOREIGN_PRE_COMMIT_HOOK)
    try:  # every merge into the default branch records a merge commit (R17, ff_hold)
        if premerge.ff_hold(root, dry_run=dry_run):
            lines.append(owner_text.FF_HOLD_SET.format(branch=premerge.default_branch_of(root)))
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        lines.append(f"iaso: merges into the main branch may still fast-forward: {exc}")
    _adopt_hook(root, interpreter, lines, dry_run, "the push check",
                prepush.hook_path, prepush.hook_text, prepush.install_pre_push_hook,
                owner_text.PREPUSH_INSTALLED, owner_text.FOREIGN_PREPUSH_HOOK)


def commit_msg_adoption(root: Path, interpreter: str, lines: list[str],
                        dry_run: bool = False) -> None:
    """The commit check of ``/iaso init`` under the plugin (SP7 4.5): the ``commit-msg`` hook
    holds a commit whose SR trailer names no existing requirement; a hook the owner already
    has is kept and named."""
    try:
        from iaso import claims
        from iaso.present import owner_text
    except ImportError:
        return
    _adopt_hook(root, interpreter, lines, dry_run, "the commit check",
                lambda r: claims._git_path(r, "hooks/commit-msg"), claims.hook_text,
                claims.install_commit_msg_hook, owner_text.COMMIT_MSG_INSTALLED,
                owner_text.FOREIGN_COMMIT_MSG_HOOK)


def _adopt_hook(root: Path, interpreter: str, lines: list[str], dry_run: bool, what: str,
                path_of: Callable[[Path], Path], text_of: Callable[[str], str],
                install_hook: Callable[[Path, str], Path], installed: str,
                foreign: str) -> None:
    """Install one of iaso's git hooks (idempotent; a foreign hook kept and reported)."""
    from iaso.boundary.prepush import ForeignHookError

    if dry_run:
        lines.append(f"iaso: would install {what}")
        return
    try:
        path = path_of(root)
        current = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
        if current == text_of(interpreter):
            lines.append(f"iaso: {what} unchanged")
            return
        install_hook(root, interpreter)
    except ForeignHookError:
        lines.append(foreign)
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        lines.append(f"iaso: {what} was not installed: {exc}")
    else:
        lines.append(installed)


def uninstall(root: Path, *, dry_run: bool = False) -> InstallReport:
    root = Path(root)
    report = InstallReport()
    settings_path = _settings_path(root)
    if settings_path.exists():
        cleaned = unmerge_settings(read_settings(root))
        current = read_settings(root)
        if cleaned != current:
            _write(settings_path, _dump(cleaned), report, root, dry_run)
    claude = root / ".claude"
    skills = [claude / rel for rel in skill_files()]
    for path in (*skills, claude / "commands" / "iaso.md", root / GATE_SCRIPT):
        if path.exists():
            report.changed.append(path.relative_to(root).as_posix())
            if not dry_run:
                path.unlink()
                # the skill's folders (references/, then the skill's own), the gate's folder
                stop = claude / "skills" if path.name != "gate.sh" else claude
                for folder in path.parents:
                    if folder == stop or stop not in folder.parents:
                        break
                    try:
                        folder.rmdir()
                    except OSError:
                        break
            report.lines.append(f"iaso: {'would remove' if dry_run else 'removed'} "
                                f"{path.relative_to(root).as_posix()}")
    for folder in retired_skills(root):
        _remove_tree(folder, root, report, dry_run)
    claude_md = root / "CLAUDE.md"
    if claude_md.exists():
        text = claude_md.read_text(encoding="utf-8")
        stripped = without_block(text)
        if stripped != text:
            if stripped:
                _write(claude_md, stripped, report, root, dry_run)
            else:
                report.changed.append("CLAUDE.md")
                if not dry_run:
                    claude_md.unlink()
                report.lines.append("iaso: removed CLAUDE.md (it held only iaso's block)")
    hook = _commit_msg_path(root)
    if hook is not None and hook.exists():
        try:
            body = hook.read_text(encoding="utf-8", errors="replace")
        except OSError:
            body = ""
        if COMMIT_MSG_MARK in body:
            report.changed.append("commit-msg")
            if not dry_run:
                hook.unlink()
            report.lines.append(f"iaso: {'would remove' if dry_run else 'removed'} the "
                                "commit-msg hook")
    _git_unadoption(root, report, dry_run)
    if not report.changed:
        report.lines.append("iaso: nothing of iaso's is installed")
    return report


def _git_unadoption(root: Path, report: InstallReport, dry_run: bool) -> None:
    try:
        from iaso.boundary.premerge import ff_release, hook_state, uninstall_hook
        from iaso.mergedriver import uninstall as uninstall_driver
    except ImportError:
        return
    try:
        removed = uninstall_driver(root, dry_run=dry_run)
    except Exception:  # noqa: BLE001 - nothing to remove outside git
        removed = []
    report.lines.extend(removed)
    report.changed.extend("merge driver" for _ in removed[:1])
    try:
        released = ff_release(root, dry_run=dry_run)
    except Exception:  # noqa: BLE001 - nothing to remove outside git
        released = False
    if released:
        report.changed.append("merge option")
        report.lines.append(f"iaso: {'would let' if dry_run else 'lets'} merges into the "
                            "main branch fast-forward again")
    for hook in ("pre-merge-commit", "prepare-commit-msg", "post-merge", "post-commit"):
        if hook_state(root, hook) == "iaso":
            report.changed.append(hook)
            if not dry_run:
                uninstall_hook(root, hook)
            report.lines.append(f"iaso: {'would remove' if dry_run else 'removed'} the "
                                f"{hook} hook")
    from iaso.boundary import prepush

    if prepush.hook_state(root) == "iaso":
        report.changed.append("pre-push")
        if not dry_run:
            prepush.uninstall_pre_push_hook(root)
        report.lines.append(f"iaso: {'would remove' if dry_run else 'removed'} the "
                            "pre-push hook")


def _commit_msg_path(root: Path) -> Path | None:
    git = root / ".git"
    if git.is_dir():
        return git / "hooks" / "commit-msg"
    if git.is_file():
        try:
            import subprocess

            from iaso.launcher import repo_hooks_env

            out = subprocess.run(["git", "rev-parse", "--git-path", "hooks"], cwd=root,
                                 env=repo_hooks_env(), capture_output=True, text=True,
                                 check=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return None
        hooks_dir = Path(out.stdout.strip())
        return (hooks_dir if hooks_dir.is_absolute() else root / hooks_dir) / "commit-msg"
    return None


def status(root: Path) -> list[str]:
    root = Path(root)
    lines: list[str] = []
    try:
        settings = read_settings(root)
    except InstallError as exc:
        return [f"iaso: {exc}"]
    hooks = settings.get("hooks") if isinstance(settings.get("hooks"), dict) else {}
    installed = []
    for name, event, *_ in HOOKS:
        commands = [h.get("command") for g in hooks.get(event, []) if isinstance(g, dict)
                    for h in g.get("hooks", []) if isinstance(h, dict)]
        marker = "iaso/gate.sh" if name == "pre-tool" else f" hook {name}"
        if any(is_iaso_command(c) and marker in str(c) for c in commands):
            installed.append(name)
    missing = [name for name, *_ in HOOKS if name not in installed]
    lines.append("hooks: " + (", ".join(installed) or "none")
                 + (f" (not installed: {', '.join(missing)})" if missing else ""))
    status_line = settings.get("statusLine")
    iaso_line = isinstance(status_line, dict) and is_iaso_command(status_line.get("command"))
    lines.append("statusLine: " + ("iaso" if iaso_line else
                                   "not installed" if status_line is None else "non-iaso"))
    env = settings.get("env") if isinstance(settings.get("env"), dict) else {}
    lines.append(f"{MARKER_NAME}: " + (str(env[MARKER_NAME]) if MARKER_NAME in env
                                       else "not installed"))
    permissions = settings.get("permissions")
    deny = permissions.get("deny", []) if isinstance(permissions, dict) else []
    lines.append(f"deny rules: {sum(is_iaso_deny(r) for r in deny)} iaso rules")
    claude = root / ".claude"
    skill = claude / "skills" / "iaso-records" / "SKILL.md"
    lines.append("skill: " + (".claude/skills/iaso-records/SKILL.md" if skill.exists()
                              else "not installed"))
    others = [n for n in skill_names() if n != "iaso-records"
              and (claude / "skills" / n / "SKILL.md").exists()]
    if others:
        lines.append("other skills: " + ", ".join(others))
    command = claude / "commands" / "iaso.md"
    lines.append("slash command: " + ("/iaso" if command.exists() else "not installed"))
    try:
        has_block = BLOCK_BEGIN in (root / "CLAUDE.md").read_text(encoding="utf-8")
    except OSError:
        has_block = False
    lines.append("CLAUDE.md block: " + ("present" if has_block else "not installed"))
    hook = _commit_msg_path(root)
    if hook is None or not hook.exists():
        lines.append("commit-msg hook: not installed")
    else:
        body = hook.read_text(encoding="utf-8", errors="replace")
        lines.append("commit-msg hook: " + ("iaso" if COMMIT_MSG_MARK in body else "non-iaso"))
    try:
        from iaso.boundary.premerge import hook_state
        from iaso.mergedriver import status as driver_status
    except ImportError:
        return lines
    lines.append(driver_status(root))
    lines.append("pre-merge-commit hook (quick merge check): " + hook_state(root))
    lines.append("prepare-commit-msg hook (quick check of merges finished by hand, rebases "
                 "and cherry-picks): " + hook_state(root, "prepare-commit-msg"))
    from iaso.boundary.premerge import ff_hold_state

    lines.append("post-merge hook (quick check of fast-forwards into the main branch): "
                 + hook_state(root, "post-merge")
                 + ("; merges into it record a merge commit" if ff_hold_state(root) else ""))
    from iaso.boundary.prepush import hook_state as push_hook_state

    lines.append("pre-push hook (the full test run): " + push_hook_state(root))
    return lines


def run_cli(command: str, argv: list[str]) -> int:
    import argparse

    from iaso.cliutil import add_common, emit, resolve_root

    if command == "install":
        parser = argparse.ArgumentParser(prog="iaso install",
                                         description="Install iaso into a host's settings.")
        parser.add_argument("host", choices=["claude-code"])
        action = "install"
    else:
        parser = argparse.ArgumentParser(prog="iaso hooks",
                                         description="Claude Code hooks, status line, skill "
                                         "and guard settings.")
        parser.add_argument("action", choices=["install", "uninstall", "status"])
        action = None
    add_common(parser)
    parser.add_argument("--launcher", default="auto", choices=["auto", "path", "venv", "uv"],
                        help="how hooks start iaso (default: auto)")
    parser.add_argument("--dry-run", action="store_true", help="show what would change")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    action = action or args.action
    root = resolve_root(args.root)
    from iaso.hosts.claude_code import plugin_refresh

    try:
        if action == "status":
            emit({"status": status(root)} if args.as_json else status(root), args.as_json)
            return 0
        if action == "uninstall":
            report = uninstall(root, dry_run=args.dry_run)
        elif plugin_refresh.serves(root):   # report-e9ef9e44: its hooks would run beside these
            from iaso.present import owner_text

            report = InstallReport()
            commit_msg_adoption(root, sys.executable, report.lines, args.dry_run)
            git_adoption(root, sys.executable, report.lines, args.dry_run)
            report.lines.append(owner_text.HOOKS_FROM_PLUGIN)
        else:
            report = install(root, launcher=args.launcher, dry_run=args.dry_run)
    except InstallError as exc:
        print(f"iaso: {exc}", file=sys.stderr)
        return 1
    emit({"lines": report.lines, "changed": report.changed} if args.as_json else report.lines,
         args.as_json)
    return 0
