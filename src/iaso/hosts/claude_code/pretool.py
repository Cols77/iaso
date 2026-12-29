"""PreToolUse on Bash, the edit tools and the question tool (and Read, Grep, Glob, Agent and Task
for a waiting message): the guard, then the gate.

The guard (SP7 4.3, ``iaso.guard.denied``) refuses what only the owner does: the owner-only
commands in every launcher spelling, the iaso panel's own steps, anything naming the session
marker, and edits under ``.iaso/log/``. The plugin cannot add permission rules, so this hook is
where its guard lives; the legacy per-repository install keeps its deny rules (generated from
the same table) and registers ``gate.sh`` for the edit tools.

The gate (SHOW S4, SR-103): while the gate of the session is closed an edit is refused.

``templates/gate.sh`` is the fast route the installer registers (shell only, no Python, within
the hook's 50 ms); this module is the Python route of the same decision, for tests and for
launchers that cannot run the script (``iaso hook pre-tool``). The gate covers the edit tools
and a shell command that writes a file (SR-528 EX-1). Standard library
and ``iaso.understand.files`` only."""

from __future__ import annotations

import contextlib
import json
import re
import shlex
import sys
from functools import partial
from pathlib import Path
from typing import Any, TextIO

EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
REASON = ("iaso: edits are on hold until the owner has answered: {reason}. Run iaso clarify "
          "--wait, show the owner what it returns, and do not build until they have answered.")
INTENT_REASON = ("iaso: edits to this project's files are held ({reason}) because your message "
                 "\"{fragment}\" may change a confirmed record and no intent loop ran for it. "
                 "Reading, searching, tests and cloud runs still work; the owner's /iaso go "
                 "releases the hold.")
INTENT_CHANGE_PREFIX = "intent change:"   # gate.INTENT_CHANGE, kept here to avoid an import
FALLBACK_REASON = "your request is still being checked"


def _deny(reason: str) -> dict[str, Any]:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                   "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def _allow(root: Path | str, told: str = "") -> dict[str, Any]:
    """Nothing refuses the call: ``told`` and the hints of the checks that only warn here go
    with it."""
    from iaso import levels

    said = [*([told] if told else []), *levels.hints(root)]
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                   "additionalContext": "\n".join(said)}} if said else {}


NOT_YOURS = ("iaso: the answers and notes of a question are the owner's to write. Ask it "
             "again with the questions alone.")
SAME_WORDING = ("iaso: Claude returns answers by wording. Ask the identically worded "
                "questions in separate calls so each reply keeps its own question.")
REASON_WORDS = re.compile(r"\b(because|since|reason|why|so that|so it|so the)\b"
                          r"|\brecommended\s*:\s*\S", re.I)   # the judge's "Recommended: <reason>"


def incomplete_question(tool_input: dict[str, Any]) -> str:
    """SR-267 EX-5 (DEC-437): what a question-tool call lacks, or "" when it is complete. Each
    option needs a description (its consequence); the "(Recommended)" one also needs its reason."""
    if tool_input.get("answers") or tool_input.get("annotations"):
        return NOT_YOURS
    items = tool_input.get("questions") or []
    wording = [q["question"] for q in items
               if isinstance(q, dict) and isinstance(q.get("question"), str)]
    if len(set(wording)) != len(wording):
        return SAME_WORDING
    missing: list[str] = []
    for q in items:
        for o in (q.get("options") or []) if isinstance(q, dict) else []:
            if not isinstance(o, dict):
                continue
            label, desc = str(o.get("label") or ""), str(o.get("description") or "").strip()
            if not desc:
                missing.append(f'the option "{label}" has no description of what it does')
            elif "(recommended)" in label.lower() and not REASON_WORDS.search(desc):
                missing.append(f'the recommended option "{label}" gives no reason for being '
                               "recommended")
    if not missing:
        return ""
    return ("iaso: this question is incomplete: " + "; ".join(missing) + ". Ask it again with "
            "each option's consequence in its description and the reason for the recommended "
            "one.")


_WRITE_ANY = frozenset({"rm", "truncate", "touch", "mkdir", "chmod", "ln", "tee", "shred",
                        "unlink", "rmdir", "ed"})
_WRITE_DEST = frozenset({"cp", "mv", "rsync", "install"})   # judged by the destination (last word)
_IN_PLACE = frozenset({"sed", "awk", "gawk", "perl"})
_GIT_WRITES = frozenset({"add", "commit", "apply", "restore", "clean", "merge", "rebase",
                         "cherry-pick", "rm", "mv", "am", "pull", "revert", "switch", "push"})
_STASH_WRITES = frozenset({"push", "pop", "drop", "apply", "clear", "save", "create", "store",
                          "branch"})
_WRAPPERS = frozenset({"env", "sudo", "nohup", "time", "command", "exec", "nice"})
_KEYWORDS = frozenset({"then", "do", "else", "elif", "!", "if", "while", "until"})
_WRAP_ARG = frozenset({"-u", "-g", "-n", "-C"})   # a wrapper option that takes a value
_QUOTED = r"\"[^\"]*\"|'[^']*'"
_REDIR = re.compile(r"^(?:[0-9]*|&)?(>>?)(.*)$|^.+?[0-9]*(>>?)([^>].*)$", re.S)
SHELL_REASON = ("iaso: a question to the owner is waiting, so changes to the work and commits "
                "wait for the answer (matched `{command}`; {reason}). Reading, searching and "
                "running tests still work. Run iaso clarify --wait, show the owner what it "
                "returns, and make this change only after they have answered. Do not look for "
                "another way or an unconventional one (python -c, a script) to change files "
                "while the question is pending.")


def _redirects(seg: str) -> list[str]:
    """The target of every unquoted ``>``, ``>>``, ``>|`` and ``>&file`` redirect in the simple
    command ``seg`` (``2>&1`` and ``>&2`` name no file)."""
    from iaso.guard import _words

    found: list[str] = []
    try:
        toks = shlex.split(seg, posix=False)
    except ValueError:
        toks = seg.split()
    for i, tok in enumerate(toks):
        m = _REDIR.match(re.sub(_QUOTED, "Q", tok))
        if m:
            target = (m.group(2) if m.group(1) else m.group(4)) or \
                (toks[i + 1] if i + 1 < len(toks) else "")
            found.append((_words(target) or [""])[0])
    return found


def _unwrap(words: list[str]) -> list[str]:
    """The command a wrapper (env, sudo, nohup, time, ...) or a shell keyword (then, do, ...)
    runs: its own words, without the wrapper's options and ``A=b`` assignments."""
    from iaso.guard import _base

    while words:
        w = _base(words[0]).lower()
        if w in _KEYWORDS or re.match(r"^[A-Za-z_]\w*=", words[0]):
            words = words[1:]
        elif w in _WRAPPERS and not (w == "command" and {"-v", "-V"} & set(words)):
            words, skip = words[1:], False
            while words and (skip or words[0].startswith("-") or re.match(r"^\w+=", words[0])):
                skip = not skip and words[0] in _WRAP_ARG
                words = words[1:]
        else:
            break
    return words


# shortcut: a `>` inside a comment and an escaped quote inside quotes can still read as a redirect
# (rare false blocks); not chased, a wait costs little.
def shell_writes(command: str, root: Path | str = ".") -> str:
    """SR-553 (DEC-810): the command that changes the work, or "" for a harmless one. A blocklist,
    widened on a miss, not an allowlist: a redirect or tee target inside the repository or holding
    a ``$``, rm, mv, truncate, rsync, install, curl -o, wget -O, find -delete and -exec, xargs and
    wrappers (env, sudo, nohup, time) of those, in-place sed/awk/perl, git add/commit/apply/
    checkout/restore/reset --hard/clean/stash/merge/rebase/cherry-pick/rm/mv/am/pull/revert/
    switch/push and tag or branch with a name, patch, formatters in write mode. cp, mv, rsync and
    install are judged by their destination, and a ``cd`` in the chain moves the place relative
    paths resolve against.
    shortcut: a word scan; python -c and scripts stay unseen, the refusal tells the agent not to."""
    from iaso.guard import _base, _inner_scripts, _segments, _without_heredocs, _words

    top = Path(root).resolve()
    cwd = Path.cwd()

    def inside(arg: str) -> bool:
        if not arg or arg.startswith("&") or arg == "/dev/null":
            return False
        if "$" in arg:
            return True    # unknown target: held
        try:
            return (cwd / Path(arg).expanduser()).resolve().is_relative_to(top)
        except (OSError, RuntimeError):
            return True    # a path that cannot be resolved is held, not trusted

    def judge(words: list[str]) -> str:
        nonlocal cwd
        words = _unwrap(words)
        if not words:
            return ""
        name = _base(words[0]).lower()
        rest = words[1:]
        if name == "xargs":
            rest = [w for w in rest if not w.startswith("-")]
            return judge(rest) if rest else ""
        args = [w for w in rest if not w.startswith("-")]
        last = args[-1] if args else ""
        if name == "cd":
            cwd = (cwd / Path(args[0]).expanduser()).resolve() if args and "$" not in args[0] \
                else top
        elif name == "dd" and any(inside(w[3:]) for w in rest if w.startswith("of=")):
            return name
        elif name in _WRITE_ANY and (any(inside(a) for a in args) or not args and name == "rm"):
            return name
        elif name in _WRITE_DEST and inside(last):
            return name
        elif name == "find":
            start = args[0] if args else "."
            if "-delete" in rest and inside(start):
                return "find -delete"
            for j, w in enumerate(rest):
                if w in ("-exec", "-execdir", "-ok", "-okdir"):
                    sub = []
                    for x in rest[j + 1:]:
                        if x in (";", "+"):
                            break
                        sub.append(start if x == "{}" else x)
                    sub.append(start)   # the word-splitter drops a bare {}: name the start path
                    if judge(sub):
                        return f"find {w} {_base(sub[0])}"
        elif name in ("curl", "wget"):
            for j, w in enumerate(rest):
                if w in ("-o", "-O", "--output", "--output-document") and j + 1 < len(rest):
                    target = rest[j + 1]
                else:
                    target = re.sub(r"^(--output(-document)?=|-[oO])", "", w) \
                        if re.match(r"^(--output(-document)?=|-[oO].)", w) else ""
                if inside(target):
                    return f"{name} -o"
        elif name in _IN_PLACE and inside(last) and (
                (name == "sed" and any(re.fullmatch(r"-[A-Za-z]*i.*", w) for w in rest)
                 or "--in-place" in rest)
                or (name == "perl" and any(re.fullmatch(r"-[A-Za-z]*i.*", w) for w in rest))
                or (name != "sed" and name != "perl" and "inplace" in rest)):
            return f"{name} in place"
        elif name == "git":
            i = 0
            while i < len(rest) and rest[i].startswith("-"):
                i += 2 if rest[i] in ("-C", "-c") else 1
            sub = rest[i] if i < len(rest) else ""
            tail = rest[i + 1:]
            pos = [w for w in tail if not w.startswith("-")]
            # git stash writes except `stash list` and `stash show`; bare `git stash` is a push
            if sub in _GIT_WRITES or (sub == "checkout" and pos) \
                    or (sub == "stash" and (not pos or pos[0] in _STASH_WRITES)) \
                    or (sub == "reset" and "--hard" in rest) \
                    or (sub == "tag" and pos and not {"-l", "--list"} & set(tail)) \
                    or (sub == "branch" and pos and not {"-l", "--list", "-a", "--all", "-r",
                                                         "--remotes", "-v", "-vv"} & set(tail)):
                return f"git {sub}"
        elif name == "patch":
            return name
        elif (name == "ruff" and (("--fix" in rest and "--no-fix" not in rest)
                                  or (args[:1] == ["format"] and "--check" not in rest
                                      and "--diff" not in rest))) \
                or (name in ("black", "isort")
                    and not {"--check", "--diff", "--check-only"} & set(rest)) \
                or (name == "prettier" and ("--write" in rest or "-w" in rest)):
            return name
        return ""

    def walk(text: str, depth: int = 0) -> str:
        for seg in _segments(_without_heredocs(text)):
            if any(inside(t) for t in _redirects(seg)):
                return "redirect"
            words = _words(seg)
            hit = judge(words) if words else ""
            if hit:
                return hit
            for script in _inner_scripts(words) if depth < 3 else []:
                hit = walk(script, depth + 1)
                if hit:
                    return hit
        return ""

    # a ``>|`` or ``>&file`` would be cut at its ``|`` or ``&``: read it as a plain ``>``
    return walk(re.sub(_QUOTED + r"|>\||>&(?=\s*[^\s0-9&-])",
                       lambda m: m.group(0) if m.group(0)[0] in "\"'" else ">", command))


def _in_place_files(rest: list[str]) -> list[str]:
    """The files a ``sed -i`` (awk, perl) edits: its words without options and the script,
    which is the first plain word unless ``-e``/``-f`` gave it."""
    kept: list[str] = []
    script_given = False
    words = iter(rest)
    for word in words:
        if word in ("-e", "-f", "--expression", "--file"):
            next(words, None)
            script_given = True
        elif word.startswith(("--expression=", "--file=")):
            script_given = True
        elif not word.startswith("-"):
            kept.append(word)
    return kept if script_given else kept[1:]


def _copy_dest(rest: list[str]) -> list[str]:
    """The ``-t DIR`` (``--target-directory``) of a cp or install, the one path it writes."""
    for i, word in enumerate(rest):
        if word in ("-t", "--target-directory") and i + 1 < len(rest):
            return [rest[i + 1]]
        if word.startswith("--target-directory="):
            return [word.split("=", 1)[1]]
        if word.startswith("-t") and not word.startswith("--") and len(word) > 2:
            return [word[2:]]
    return []


def shell_targets(root: Path | str, command: str) -> list[str]:
    """SR-591: the checkout paths a command writes: redirect targets, and the path words of a
    writing command (sed -i, tee, cp, mv, rm, touch ...). Relative paths resolve against the
    folder a plain ``cd`` earlier in the chain moved to; when where a ``cd`` lands is unclear
    (a subshell anywhere in the command, ``cd -``, a ``$`` word), they resolve against the
    checkout, so an unclear scope never lets a frozen file through."""
    from iaso.guard import _base, _segments, _without_heredocs, _words

    found: list[str] = []
    here = Path(root)
    trust_cd = "(" not in command     # the segments lose a subshell's bounds
    for seg in _segments(_without_heredocs(command)):
        words = _unwrap(_words(seg))
        name = _base(words[0]).lower() if words else ""
        rest = words[1:]
        if name == "cd":
            target = next((w for w in rest if w != "--" and not w.startswith("-")),
                          "-" if "-" in rest else "~")
            clear = trust_cd and target != "-" and "$" not in target
            here = here / Path(target).expanduser() if clear else Path(root)
            continue
        writes = name in _WRITE_ANY or name in _WRITE_DEST or name in ("patch", "dd") or (
            name in _IN_PLACE and any(re.fullmatch(r"-[A-Za-z]*i.*|--in-place", w) for w in rest))
        paths = [w.removeprefix("of=") for w in rest if not w.startswith("-")] if writes else []
        if writes and name in _IN_PLACE:
            paths = _in_place_files(rest)
        elif paths and name in ("cp", "rsync", "install"):   # they only read their sources
            paths = (name != "rsync" and _copy_dest(rest)) or paths[-1:]   # rsync -t keeps times
        found += [str(here / Path(w).expanduser()) for w in _redirects(seg) + paths
                  if w and "$" not in w]
    return [_rel(root, w) for w in found]


def decide(root: Path | str, session: str, tool: str,
           tool_input: dict[str, Any] | None = None,
           data: dict[str, Any] | None = None) -> dict[str, Any]:
    """The hook answer for ``tool`` in ``session``: a ``deny`` when the guard refuses the call
    or, for an edit tool, while the gate is closed; else an empty mapping (allow). The judge's
    open questions never refuse a call (SR-378), and nothing here reads them: that took longer
    than the host's 10 s, and a call whose guard is cut runs unchecked. Questions with identical
    wording are kept apart by ``incomplete_question``, which has them asked in separate calls
    (SR-611). ``data``: the hook's input. A check that only warns here (``levels``) is noted and
    the next one still looks; the call then goes on with their hints."""
    from iaso import levels

    levels.SESSION = session or levels.SESSION
    levels.forget()
    stop = partial(levels.stop, root=root)
    if tool_input is not None:
        from iaso.guard import LEVELS_REASON, RECORD_REASON, denied

        reason = denied(tool, tool_input)
        if reason:
            name = "guard.records" if reason == RECORD_REASON else "guard.owner-words"
            said = _guard_row(reason, tool, tool_input)
            if reason == LEVELS_REASON or stop(name, said):
                return _deny(said)
    if tool_input is not None and (tool == "Bash" or tool in EDIT_TOOLS):
        from iaso import main_guard

        reason = main_guard.refusal(root, tool, tool_input, data)  # SR-384
        if stop("guard.main", reason, about="main"):
            return _deny(reason)
    if tool == "Bash" and tool_input is not None:   # SR-538: inline or script code, judged
        from iaso import scriptjudge

        command = str(tool_input.get("command") or "")
        reason = scriptjudge.ask(root, command) if scriptjudge.runs_code(command) else None
        if reason:
            return _deny(reason)
    if tool in EDIT_TOOLS and tool_input is not None:   # SR-589: the stage and the path only
        from iaso import stages

        try:
            rel = _rel(root, _edit_path(tool_input))
            reason = _locked(root, stages.frozen(root, rel), rel)
        except Exception:  # noqa: BLE001 - a hook never blocks on its own failure
            reason = ""
        if reason:
            return _deny(reason)
    if tool == "Bash" and tool_input is not None:   # SR-591: the same freeze for a shell command
        from iaso import stages
        from iaso.guard import RECORD_REASON, is_record_file

        try:
            targets = shell_targets(root, str(tool_input.get("command") or ""))
            # SR-593, DEC-876: a record is written through iaso capture alone, at any stage
            record = next((rel for rel in targets if is_record_file(rel)), None)
            held = [rel for rel in targets if stages.frozen(root, rel)]
            reason = stop("guard.records", _row_named(RECORD_REASON, record)) \
                if record is not None else ""
            if held and not reason:
                reason = _locked(root, stages.frozen(root, held[0]), held[0])
        except Exception:  # noqa: BLE001 - a hook never blocks on its own failure
            reason = ""
        if reason:
            return _deny(reason)
    command = str((tool_input or {}).get("command") or "") if tool == "Bash" else ""
    if "worktree" in command:       # SR-533: a copy the agent makes with git itself
        with contextlib.suppress(Exception):    # a hook never blocks on its own failure
            from iaso import workcopy

            cwd = Path(root).resolve() / str((data or {}).get("cwd") or ".")
            workcopy.note_agents(command, cwd, session)
    if tool == "AskUserQuestion" and tool_input:
        reason = incomplete_question(tool_input)
        if reason == SAME_WORDING or stop(
                "guard.owner-words" if reason == NOT_YOURS else "guard.question-form", reason):
            return _deny(reason)
    if len((tool_input or {}).get("questions") or []) > 1 and session:
        from iaso.hosts.claude_code import ask_gate

        try:
            alone = tool in ask_gate.QUESTION_TOOLS and _exploring(root, session)
        except Exception:  # noqa: BLE001 - a hook never blocks on its own failure
            alone = False
        if alone and stop("ask.one-at-a-time", ONE_AT_A_TIME, hint=(
                "while a loop still explores, questions build on each other better one at a time")):
            return _deny(ONE_AT_A_TIME)
    told = ""
    if session and not (data or {}).get("agent_id"):   # SR-395: the main agent only
        from iaso.understand import loops

        got = loops.take_inbox(Path(root), session)
        if got:
            told = loops.message_label(got)     # the owner's words reach the agent at any level
            if levels.level("guard.message", root) == levels.BLOCK:
                return _deny(told + " This step was held once so you read it first; run it "
                             "again if it still stands.")
    shell = tool == "Bash" and shell_writes(str((tool_input or {}).get("command") or ""), root)
    if not (tool in EDIT_TOOLS or shell) or not session:
        return _allow(root, told)
    path = str((tool_input or {}).get("file_path") or "").replace("\\", "/")
    if ".." not in path and re.search(r"\.iaso/session/[^/]+/diagrams/", path):
        # a card's diagram is drawn while the card is open (SR-146), as gate.sh lets it
        return _allow(root, told)
    from iaso.understand import files

    state = files.gate_from_json(files.read_json(files.gate_path(Path(root), session)))
    if state.state != "closed":
        from iaso.awareness.edit_conflict import refusal

        conflict = refusal(Path(root).resolve(), session, tool, tool_input or {}) \
            if tool in EDIT_TOOLS and not levels.off("guard.edit-conflict", root) else ""
        return _deny(conflict) if stop("guard.edit-conflict", conflict, about=path, hint=(
            "this record has another version on another branch; the two are settled when they "
            "merge. Go on, and say in your reply what you chose")) else _allow(root, told)
    if _unrelated_to_hold(root, session, state, path):
        return _allow(root, told)   # SR-378: only an edit that touches the held record waits
    reason = state.reason if state.reason and "\\" not in state.reason else FALLBACK_REASON
    if not shell and reason.startswith(INTENT_CHANGE_PREFIX):
        from iaso.understand.cmd_clarify import prompt_fragment

        said = INTENT_REASON.format(reason=reason, fragment=prompt_fragment(
            root, session, state.message_digest))
    else:
        said = SHELL_REASON.format(command=shell, reason=reason) if shell \
            else REASON.format(reason=reason)
    return _deny(said) if stop("guard.request-check", said, about=state.message_digest, hint=(
        "iaso still reads the owner's request; what it finds comes with iaso clarify --wait. "
        "Go on meanwhile")) else _allow(root, told)


def _locked(root: Path | str, reason: str, rel: str) -> str:
    """The stage's refusal of ``rel``, or "" when its lock refuses nothing here: the files it
    made read-only are then writable again."""
    from iaso import levels, stages

    if not reason:
        return ""
    got = stages.active(root)
    refused = levels.stop("guard.stage", _row_named(reason, rel), root,
                          about=":".join(got or ()), hint=f"{rel} is locked at this stage. "
                          + stages.describe(root).removeprefix("iaso: "))
    if not refused:
        stages.let_through(root)
    return refused


ONE_AT_A_TIME = ("iaso: the intent loop is still exploring, so its questions come one per call: "
                 "ask the first one alone, then build the next one on the owner's answer.")


def _exploring(root: str | Path, session: str) -> bool:
    """SR-567 EX-2: this session's newest loop has no intent yet (no gate has claimed one) and
    the judge has no question waiting: its questions come all at once."""
    from iaso.understand import cmd_intent, judge

    live = [d for _, d in cmd_intent.loops(Path(root), session) if not d.get("handed_to")]
    if not live or live[-1].get("intent") or live[-1].get("stopped"):
        return False
    return not judge._logged_questions(root, session)


def _row_named(reason: str, rel: str) -> str:
    """SR-593: ``reason`` with the access row and owner of ``rel`` that refused it ("" stays "")."""
    from iaso import access

    row = access.row_for(re.sub(r"^\.iaso/wt/[^/]+/", "", rel)) if reason else None
    if row is None or "access row:" in reason:
        return reason
    return f"{reason} (access row: {row.name}, owner: {row.owner})"


def _guard_row(reason: str, tool: str, tool_input: dict[str, Any]) -> str:
    """SR-593: the guard's refusal as the access table words it, row and owner named; the
    guard's own text stays first, word for word (RECORD_REASON, INT-168 SR-595)."""
    from iaso import access
    from iaso.guard import _paths

    if tool in ("Bash", "PowerShell"):
        got = access.decide_command(str(tool_input.get("command") or ""))
        return got.message if got.message.startswith(reason) else reason
    return next((d.message for d in map(access.decide, _paths(tool_input))
                 if not d.allowed and d.message.startswith(reason)), reason)


def _rel(root: Path | str, path: str) -> str:
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return "" if Path(path).is_absolute() else path   # outside the checkout: not frozen


def _edit_path(tool_input: dict[str, Any]) -> str:
    return str(tool_input.get("file_path") or tool_input.get("notebook_path") or "")


def _unrelated_to_hold(root: Path | str, session: str, held: Any, path: str) -> bool:
    """An intent-change hold ("intent change: SR-1 EX-1") that a later owner message has
    passed over waits only for files linked to its record. Any doubt keeps the hold."""
    from iaso.understand.gate import INTENT_CHANGE

    reason = held.reason
    if not reason.startswith(INTENT_CHANGE) or not path:
        return False
    base = str(Path(root).resolve()).replace("\\", "/") + "/"
    # resolved and slashed alike, so a Windows "C:\..." path outside the repo is seen too
    edited = str(Path(path).resolve()).replace("\\", "/")
    if Path(path).is_absolute() and not edited.startswith(base):
        return True   # not work in this repository (e.g. the owner's memory folder)
    try:
        from iaso.api import open_core
        from iaso.understand.cmd_clarify import latest_prompt

        core = open_core(Path(root))
        latest = latest_prompt(core, session)
        if latest is None or str(latest.get("digest")) == held.message_digest:
            return False   # the held message is still the newest: it holds every edit

        rel = path.removeprefix(base)
        held = reason.removeprefix(INTENT_CHANGE).split()[:1]
        return not set(held) & set(core.records_for_paths([rel])[rel])
    except Exception:  # noqa: BLE001 - the guard never blocks on its own failure
        return False


def main(*, root: Path | str | None = None, watchdog: bool = True, start: float | None = None,
         stdin: TextIO | None = None, stdout: TextIO | None = None) -> int:
    """Read the host's JSON, answer on stdout, always exit 0 (a failing guard never blocks)."""
    del watchdog, start
    stdin = sys.stdin if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    try:
        data = json.loads(stdin.read() or "{}")
        if not isinstance(data, dict):
            return 0
        if root:
            base = Path(root)
        else:  # the .iaso/ found by walking up, as gate.sh and the other hooks read it (SR-121)
            from iaso.hosts.claude_code.hookio import find_hook_root

            base = find_hook_root(data) or Path(".")
        from iaso import levels

        levels.HOST = levels.HOST or "claude-code"
        tool_input = data.get("tool_input")
        answer = decide(base, str(data.get("session_id") or ""), str(data.get("tool_name") or ""),
                        tool_input if isinstance(tool_input, dict) else {}, data)
        if answer:
            stdout.write(json.dumps(answer, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001 - the guard never blocks on its own failure
        return 0
    return 0
