"""SR-384: in an adopted repository's main checkout (the primary worktree, on the default
branch) the pre-tool hook refuses an agent's writes: the owner's way is a branch in a worktree,
landed by merge. Only what is listed is refused (shell parsing cannot catch everything; the merge
hold stays behind it), and a failure of the guard allows the call. The owner by hand never goes
through the hook, so nothing here touches them. ``merge.guard_main`` (default true) turns it off."""

from __future__ import annotations

import ast
import builtins
import os
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
# report-bc8932e2: the refusal is the one place the agent learns the flow, so it carries the
# duties too: say where the work went, one branch per request, commit, offer the merge.
REASON = ("iaso: edits in main's checkout are refused; do this work on a branch in a worktree "
          "(make it with iaso workcopy) and land it by merge. Use one branch per request: go on "
          "in the worktree you already made for this request, and make a new one only for a "
          "different request. Commit the work there. In your reply, tell the user that the change "
          "is not in main yet and name the worktree's folder and branch, and when the work is done "
          "offer to merge it into main. A loop opened here is taken over in the worktree with "
          "iaso intent adopt.")
HINT = ("this writes in main's checkout. In your reply, tell the user that the change is not in "
        "main yet and where it is. Work belongs on a branch in a worktree (iaso workcopy makes "
        "it), landed by merge.")
IASO_WRITES = frozenset({"capture", "decide", "link", "unlink", "relink", "repin", "replace",
                         "proof"})
PATH_COMMANDS = frozenset({"rm", "mv", "cp", "touch", "mkdir", "chmod", "ln"})
_BRANCH_MOVES = frozenset({"-b", "-B", "-c", "-C", "--create", "--force-create", "--orphan",
                           "--detach", "-d", "-t", "--track"})
# shortcut: words, not a reading of the code: where the guard only warns, a write none of them
# names goes without its hint; it is still refused where the guard blocks
_WRITES = re.compile(r"write|\bopen\b.*[\"'][rbt]*[wax+][rwbt+]*[\"']|subprocess|shutil|unlink|"
                     r"os\.(?:system|re(?:move|name|place)|mkdir|makedirs)|"
                     r"\.(?:rename|touch|mkdir|chmod)\(")
# what inline Python may take from a module and still only read and print
_PURE = {"json": {"load", "loads", "dumps"}, "sys": {"argv", "exit", "stdin", "stderr"},
         "re": {"I", "M", "S", "compile", "escape", "findall", "finditer", "fullmatch", "match",
                "search", "split", "sub"},
         "collections": {"Counter", "OrderedDict", "defaultdict"}}
# the built-ins and attributes that reach code or files the reading below cannot see
_REACHES = frozenset({"breakpoint", "compile", "delattr", "eval", "exec", "getattr", "globals",
                      "help", "locals", "setattr", "type", "vars"})
_INNER = re.compile(r"_|(?:ag|cr|f|gi|tb)_|write")
_HEREDOC_BODY = re.compile(r"<<-?\s*['\"]?(\w+)['\"]?[^\n]*\n(.*?)^\s*\1\s*$", re.S | re.M)
_REDIRECT = re.compile(r"^(?:[0-9]*|&)(>>?)(.*)$")


def _git(directory: Path, *args: str) -> str | None:
    from iaso import gitrun

    try:
        out = gitrun.run(["git", "-C", str(directory), *args], capture_output=True,
                         text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


def main_checkout(directory: Path | str, root: Path | str) -> Path | None:
    """The top of the main checkout ``directory`` is in, or None: not the primary worktree of
    ``root``'s repository, not on its default branch, or ``merge.guard_main`` is false."""
    from iaso.boundary.cli import detected_base, merge_settings
    from iaso.config import load_config

    config = load_config(Path(root))
    if not config.merge.guard_main:
        return None
    directory = Path(directory)
    lines = (_git(directory, "rev-parse", "--show-toplevel", "--git-dir", "--git-common-dir",
                  "--abbrev-ref", "HEAD") or "").splitlines()
    if len(lines) != 4:
        return None
    top = Path(lines[0]).resolve()
    if (directory / lines[1]).resolve() != (directory / lines[2]).resolve():
        return None                                  # a linked worktree
    common = (_git(Path(root), "rev-parse", "--git-common-dir") or "").strip()
    if not common or (Path(root) / common).resolve() != (directory / lines[2]).resolve():
        return None                                  # not the adopted repository
    base = merge_settings(SimpleNamespace(config=config, root=top))["default_base"]
    return top if lines[3] == (base or detected_base(top)) else None


def _counts(top: Path, base: Path, arg: str) -> bool:
    """``arg`` (a path as written, relative to ``base``) is inside the repository ``top`` and
    neither git-ignored nor in a linked worktree nested in it."""
    if not arg or "$" in arg or "`" in arg:
        return False
    path = (base / Path(arg).expanduser()).resolve()
    if not path.is_relative_to(top):
        return False
    near = path
    while not near.exists() and near != top:
        near = near.parent
    near = near if near.is_dir() else near.parent
    inner = (_git(near, "rev-parse", "--show-toplevel") or "").strip()
    if not inner or Path(inner).resolve() != top:
        return False
    return subprocess.run(["git", "-C", str(top), "check-ignore", "-q", str(path)],
                          capture_output=True, timeout=5, check=False).returncode != 0


def _records_untracked(top: Path) -> bool:
    """Nothing under .iaso/ is committed: a worktree would not hold the records, so iaso's
    record writes stay in main's checkout (report-17faa007)."""
    return not (_git(top, "ls-files", "--", ".iaso") or "").strip()


def _merging(top: Path) -> bool:
    out = (_git(top, "rev-parse", "--git-path", "MERGE_HEAD") or "").strip()
    return bool(out) and (top / out).exists()


def _options_and_args(words: list[str]) -> list[str]:
    return [w for w in words if not w.startswith("-")]


def _targets(name: str, words: list[str]) -> list[str]:
    """The path arguments of a file command that writes to them."""
    args = _options_and_args(words[1:])
    if name == "chmod":
        return args[1:]
    if name in ("cp", "ln"):
        return args[-1:]
    if name == "sed":
        if not any(re.fullmatch(r"-[A-Za-z]*i.*", w) or w == "--in-place" for w in words[1:]):
            return []
        scripted = any(w.startswith("-e") or w.startswith("-f") or w.startswith("--expression")
                       or w.startswith("--file") for w in words[1:])
        return args if scripted else args[1:]
    return args


def _only_reads(code: str) -> bool:
    """Inline Python that can only read and print, whatever it is given: every import, name and
    attribute in it is known to be harmless. Anything else counts as a write."""
    # nothing left of it, or a place where the shell puts other code
    if not code or "$" in code or "`" in code:
        return False
    try:
        nodes = list(ast.walk(ast.parse(code)))
    except Exception:  # noqa: BLE001 - what cannot be read is a write
        return False
    modules: dict[str, str] = {}
    for node in nodes:
        if isinstance(node, ast.Import):
            if any(a.name not in _PURE for a in node.names):
                return False
            modules.update({a.asname or a.name: a.name for a in node.names})
        elif isinstance(node, ast.ImportFrom) and (
                node.level or not {a.name for a in node.names} <= _PURE.get(node.module or "",
                                                                            set())):
            return False
    known = {*dir(builtins), *(getattr(n, field, None) for n in nodes
                               for field in ("arg", "name", "asname")),
             *(n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))}
    seen: set[int] = set()                           # the names whose use is settled
    for node in nodes:
        if isinstance(node, ast.Attribute):
            if _INNER.match(node.attr):
                return False
            if isinstance(node.value, ast.Name) and node.value.id in modules:
                if node.attr not in _PURE[modules[node.value.id]]:
                    return False
                seen.add(id(node.value))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id == "open":
            given = {k.arg: k.value for k in node.keywords}
            mode = node.args[1] if len(node.args) == 2 else given.get("mode", ast.Constant("r"))
            if len(node.args) > 2 or any(isinstance(a, ast.Starred) for a in node.args) \
                    or not set(given) <= {"encoding", "errors", "mode"} \
                    or not isinstance(mode, ast.Constant) or mode.value not in ("r", "rb", "rt"):
                return False
            seen.add(id(node.func))
    return not any(isinstance(n, ast.Name) and id(n) not in seen and (
        n.id in modules or n.id in _REACHES or n.id == "open" or n.id.startswith("__")
        or n.id not in known)
        for n in nodes)


def _inline_code(command: str) -> str:
    """The inline Python of ``command``: what ``-c`` and the here-documents hold."""
    from iaso.guard import _PY, _base, commands

    code = [w[n + 1] for w in commands(command) if any(_PY.match(_base(x)) for x in w)
            for n, x in enumerate(w[:-1]) if x == "-c"]
    return "\n".join([*code, *(m.group(2) for m in _HEREDOC_BODY.finditer(command))])


def _bash_refuses(top: Path, base: Path, words: list[str], inline: bool = True) -> bool:
    """``inline``: inline Python counts as a write."""
    from iaso.guard import _ASSIGN, _PREFIX_WORDS, _PY, _base, iaso_args

    words = list(words)
    for i, word in enumerate(words):                 # a redirect, wherever it stands
        match = _REDIRECT.match(word)
        if match:
            target = match.group(2) or (words[i + 1] if i + 1 < len(words) else "")
            if target and not target.startswith("&") and target != "/dev/null" \
                    and _counts(top, base, target):
                return True
    while words[:1] == ["rtk"] or (words and (_ASSIGN.match(words[0])
                                              or words[0] in _PREFIX_WORDS)):
        words = words[2:] if words[:2] == ["rtk", "bypass"] else words[1:]
    if not words:
        return False
    args = iaso_args(words)
    if args is not None:
        if args[1:2] in (["-h"], ["--help"]) or "--dry-run" in args or _records_untracked(top):
            # direct subcommand help exits during argument parsing; neither writes anything
            return False
        sub = next((a for a in args if not a.startswith("-")), "")
        return sub in IASO_WRITES or (
            sub == "intent" and any(a == "--quote" or a.startswith("--quote=") for a in args))
    name = _base(words[0]).lower()
    if _PY.match(name):                              # SR-538: inline code (-c, a heredoc) can write
        return inline and any(w in ("-", "-c") for w in words[1:]) and not (
            words[1] == "-c" and _only_reads("".join(words[2:3])))
    if name in PATH_COMMANDS or name in ("sed", "tee"):
        return any(_counts(top, base, t) for t in _targets(name, words))
    if name != "git":
        return False
    rest = words[1:]
    while rest and rest[0].startswith("-"):          # git -C dir / -c k=v ahead of the verb
        if rest[0] == "-C" and len(rest) > 1:
            base = (base / rest[1]).resolve()
        rest = rest[2:] if rest[0] in ("-C", "-c") else rest[1:]
    if not rest or not _counts_dir(base, top):
        return False
    sub, flags = rest[0], rest[1:]
    if sub == "commit":
        return not _merging(top)
    if sub == "reset":
        return "--hard" in flags
    if sub == "restore":
        return True
    if sub in ("add", "rm", "mv", "apply"):          # resolving a merge stages files
        return not (sub != "apply" and _merging(top))
    if sub in ("cherry-pick", "revert", "rebase"):
        return not {"--abort", "--quit"} & set(flags)
    if sub in ("checkout", "switch"):   # report-592b94e3: never leave the default branch here
        if "-" in flags or any(f in _BRANCH_MOVES or f.startswith("--track=") for f in flags):
            return True                                # a new branch, a detach, the last branch
        if "--" in flags:
            return False                               # git checkout [<tree-ish>] -- <paths>
        names = _options_and_args(flags)
        if len(names) != 1 or names[0] in ("HEAD", "@"):
            return False                               # a file restore, or staying put
        here = (_git(top, "rev-parse", "--abbrev-ref", "HEAD") or "").strip()
        # any other branch, tag or commit leaves the default branch (a detached HEAD too)
        return names[0] != here and bool(
            _git(top, "rev-parse", "--verify", "-q", f"{names[0]}^{{commit}}"))
    if sub == "stash":
        return not (flags[:1] and flags[0] in ("list", "show"))
    return False


def _counts_dir(directory: Path, top: Path) -> bool:
    inner = (_git(directory, "rev-parse", "--show-toplevel") or "").strip()
    return bool(inner) and Path(inner).resolve() == top


def _bash(root: Path, command: str, cwd: Path) -> bool:
    from iaso import levels
    from iaso.guard import commands

    code = _inline_code(command)     # where it only warns, the code is read, not what is beside it
    inline = levels.level("guard.main", root) == levels.BLOCK or (
        bool(_WRITES.search(code or command)) and not _only_reads(code))
    top: Path | None = None
    known: dict[Path, Path | None] = {}
    base = cwd
    for words in commands(command):
        if words[0] in ("cd", "pushd") and len(words) > 1 and not words[1].startswith("-"):
            base = (base / Path(words[1]).expanduser()).resolve()
            continue
        if base not in known:
            known[base] = main_checkout(base, root)
        top = known[base]
        if top is not None and _bash_refuses(top, base, words, inline):
            return True
    return False


def refusal(root: Path | str, tool: str, tool_input: dict[str, Any],
            data: dict[str, Any] | None = None) -> str:
    """The refusal text for an agent's call in main's checkout, else "". Never raises."""
    if os.environ.get("IASO_JOB"):      # iaso's own job session: hooks leave it alone
        return ""
    try:
        root = Path(root).resolve()
        cwd = root / str((data or {}).get("cwd") or ".")
        if tool == "Bash":
            return REASON if _bash(root, str(tool_input.get("command") or ""), cwd) else ""
        if tool in EDIT_TOOLS:
            raw = str(tool_input.get("file_path") or tool_input.get("notebook_path") or "")
            near = (cwd / Path(raw).expanduser()).resolve().parent   # the file's checkout decides,
            while not near.exists() and near != near.parent:        # not where the session sits
                near = near.parent
            top = main_checkout(near, root)
            if top is None or not _counts(top, cwd, raw):
                return ""
            records = (cwd / Path(raw).expanduser()).resolve().is_relative_to(top / ".iaso")
            return "" if records and _records_untracked(top) else REASON
    except Exception:  # noqa: BLE001 - a hook never blocks on its own failure
        pass
    return ""
