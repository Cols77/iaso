"""How hard each of iaso's checks and questions bites: ``block``, ``warn`` or ``off``.

``CHECKS`` names them all. A step that would be refused passes its reason to ``stop``: at
``block`` the reason comes back and refuses, as ever; at ``warn`` the step goes on, the reason
becomes a short hint for the agent (``hints``) and one line in ``journal``; at ``off`` nothing
is said, and the caller skips the work (``off``). Without a settings file everything blocks.

A lower level removes a stop, never the truth: nothing here approves a record, passes a test or
writes the owner's word. Four things have no level, because iaso breaks without them: this
machine's settings file (an agent that writes it switches off the rest), record files that are
unreadable, in conflict or share an ID, a damaged log, and two questions with one wording in one
call. Standard library only: the tool-call hook imports it on every call."""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections.abc import Iterable
from pathlib import Path

BLOCK, WARN, OFF = LEVELS = ("block", "warn", "off")
CHECKS = {
    "guard.owner-words": "commands and files that only the owner writes",
    "guard.records": "a record changed by hand instead of through iaso",
    "guard.main": "work done in the main checkout",
    "guard.stage": "files locked at this stage of the loop",
    "guard.request-check": "edits while iaso still checks the owner's typed request",
    "guard.edit-conflict": "an edit of a record another branch holds in another version",
    "guard.message": "a step held once so a message from another session is read",
    "guard.timeout": "a change let through or not when iaso's check ran out of time (Hermes)",
    "guard.question-form": "a question to the owner with an option left unexplained",
}
PRESETS: dict[str, dict[str, str]] = {
    "full": {},
    "trial": {"*": WARN},
    "off": {"*": OFF},
}
# what one loop's levels never change: a merge concerns every session, and the owner's word is
# the owner's; the machine's own file can
MACHINE_ONLY = ("merge.*", "guard.owner-words")

HOST = ""       # who runs iaso now, for the journal; the hook runner sets both
SESSION = ""
HINT_WIDTH = 300
HINTS_A_CALL = 3
_HINTS: list[tuple[str, str]] = []      # (what it is about, the hint)


class Unreadable(ValueError):
    """A settings file with a line iaso cannot read: it relaxes nothing."""


def machine_file() -> Path | None:
    try:
        return Path.home() / ".config" / "iaso" / "levels"
    except RuntimeError:        # no home folder: nothing is relaxed
        return None


def _git_dir(root: Path | str, common: bool = False) -> Path | None:
    """The checkout's own git folder (``common``: the one all its work copies share)."""
    git = Path(root) / ".git"
    try:
        if git.is_file():
            git = Path(root) / git.read_text(encoding="utf-8").split(":", 1)[1].strip()
        if common and (git / "commondir").is_file():
            git = git / (git / "commondir").read_text(encoding="utf-8").strip()
    except (OSError, IndexError, UnicodeError):
        return None
    return git if git.is_dir() else None


def loop_file(root: Path | str) -> Path | None:
    git = _git_dir(root)
    return git / "iaso-levels" if git else None


def journal(root: Path | str) -> Path | None:
    git = _git_dir(root, common=True)
    return git / "iaso-levels.jsonl" if git else None


def _known(name: str) -> bool:
    return name in CHECKS or name == "*" or (
        name.endswith(".*") and any(c.startswith(name[:-1]) for c in CHECKS))


def _covers(pattern: str, name: str) -> bool:
    return pattern in ("*", name) or (pattern.endswith(".*") and name.startswith(pattern[:-1]))


def parse(text: str) -> dict[str, str]:
    """``{name, family or *: level}`` of a settings text, one ``name: level`` a line; ``preset``
    takes a preset's name and ``models`` says what the loop runs on."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        key, colon, value = (part.strip() for part in line.split("#")[0].partition(":"))
        if not (key or colon):
            continue
        if not (key == "models" or (key == "preset" and value in PRESETS)
                or (_known(key) and value in LEVELS)):
            raise Unreadable(f"iaso can't read this line, so nothing is relaxed: {line.strip()}")
        out[key] = value
    return out


def settings(path: Path | None) -> dict[str, str]:
    """What a file sets; ``{}`` without one. ``Unreadable`` when a line makes no sense."""
    try:
        return parse(path.read_text(encoding="utf-8")) if path else {}
    except (OSError, UnicodeError):
        return {}


def _safe(path: Path | None) -> dict[str, str]:
    try:
        return settings(path)
    except Unreadable:
        return {}


def _of(held: dict[str, str], name: str) -> str:
    """The name's own line, else its family's, else the preset's, else the ``*`` line's."""
    preset = PRESETS[held.get("preset", "full")]
    for got in (held, preset):
        for key in (name, name.split(".")[0] + ".*", "*"):
            if key in got:
                return got[key]
    return BLOCK if "preset" in held else ""


def level(name: str, root: Path | str) -> str:
    """How hard ``name`` bites here: the loop's levels, else the machine's, else ``block``."""
    if name not in CHECKS:
        raise KeyError(name)
    loop = "" if any(_covers(p, name) for p in MACHINE_ONLY) else _of(_safe(loop_file(root)), name)
    return loop or _of(_safe(machine_file()), name) or BLOCK


def off(name: str, root: Path | str) -> bool:
    return level(name, root) == OFF


def stop(name: str, reason: str | None, root: Path | str, about: str = "",
         hint: str = "") -> str:
    """``reason`` when it refuses the step, else ``""``: what every refusal passes through.
    ``about``: what makes the hint new to the session (the reason's own words when not named);
    ``hint``: what the hint says when the reason tells the agent to wait."""
    if not reason:
        return ""
    at = level(name, root)
    if at != OFF:
        _note(name, at, reason, root)
    if at == WARN:
        short = " ".join((hint or reason).removeprefix("iaso: ").split())
        short = short if len(short) <= HINT_WIDTH else short[:HINT_WIDTH - 3].rstrip() + "..."
        _HINTS.append((f"{name}:{about or _same(reason)}",
                       f"iaso: only a hint, nothing was stopped ({name}): {short}"))
    return reason if at == BLOCK else ""


def hints(root: Path | str) -> list[str]:
    """The hints of this run the session has not had yet, each once and a few at most; the
    journal counts them all."""
    if not _HINTS:
        return []
    from iaso.paths import state_dir
    from iaso.present.delta import Emitter, Line, seen_path

    lines = [Line(text, subject=f"hint:{about}") for about, text in _HINTS]
    _HINTS.clear()
    if not SESSION:
        return list(dict.fromkeys(line.text for line in lines))[:HINTS_A_CALL]
    emitter = Emitter(seen_path(state_dir(Path(root)) / "session", SESSION), "hints", None,
                      HINTS_A_CALL)
    out = emitter.add(lines)
    emitter.close()
    return out


def forget() -> None:
    """A new call starts: hints an earlier one in this process left unsaid are not its own."""
    _HINTS.clear()


def _same(reason: str) -> str:
    return hashlib.sha256(reason.encode("utf-8")).hexdigest()[:12]


def _note(name: str, at: str, reason: str, root: Path | str) -> None:
    """One line in the journal all work copies share, never in git: what each check is worth is
    counted from it. A note that cannot be written stops nothing.
    shortcut: the file only grows, one short line a stop; cut it when a machine's passes 50 MB."""
    path = journal(root)
    row = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "check": name, "level": at,
           "host": HOST, "session": SESSION, "models": _safe(loop_file(root)).get("models", ""),
           "copy": Path(root).name, "why": reason.splitlines()[0][:200],
           "same": _same(reason)}
    try:
        if path:
            with path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def set_loop(root: Path | str, lines: Iterable[str], models: str = "") -> dict[str, str]:
    """The levels of this checkout's loop, ``name=level`` or a preset's name each; no line
    clears them. The new ones replace the old."""
    path = loop_file(root)
    if path is None:
        raise ValueError("no git checkout here: a loop's levels have no place")
    rows = [f"preset: {line}" if line in PRESETS else line.replace("=", ": ", 1)
            for line in lines]
    held = parse("\n".join([*rows, *([f"models: {models}"] if models else [])]))
    fixed = [k for k in held if k in CHECKS and any(_covers(p, k) for p in MACHINE_ONLY)
             or k in MACHINE_ONLY]
    if fixed:
        raise ValueError(f"a loop can't set {', '.join(fixed)}: only this machine's file "
                         f"({machine_file()}) does")
    if not held:
        path.unlink(missing_ok=True)
        return {}
    tmp = path.with_suffix(".tmp")
    tmp.write_text("".join(f"{k}: {v}\n" for k, v in held.items()), encoding="utf-8")
    os.replace(tmp, path)
    return held


def clear_loop(root: Path | str) -> None:
    path = loop_file(root)
    if path:
        path.unlink(missing_ok=True)


def counts(root: Path | str) -> dict[str, dict[str, int]]:
    """``{check: {level: times, "different": distinct reasons}}`` from the journal."""
    path = journal(root)
    out: dict[str, dict[str, int]] = {}
    seen: set[tuple[str, str]] = set()
    try:
        lines = path.read_text(encoding="utf-8").splitlines() if path else []
    except OSError:
        lines = []
    for line in lines:
        try:
            row = json.loads(line)
            name, at, same = str(row["check"]), str(row["level"]), str(row["same"])
        except (ValueError, KeyError, TypeError):
            continue        # a line cut by a killed process
        got = out.setdefault(name, {})
        got[at] = got.get(at, 0) + 1
        if (name, same) not in seen:
            seen.add((name, same))
            got["different"] = got.get("different", 0) + 1
    return out


def run(command: str, argv: list[str]) -> int:
    """``iaso levels``: every check with its level here and what it caught; ``set`` gives this
    checkout's loop its own."""
    import argparse
    import sys

    from iaso.cliutil import resolve_root

    parser = argparse.ArgumentParser(prog="iaso levels", description=(
        "How hard each check and question bites here: block, warn (a hint, nothing "
        "stops) or off. This machine's levels are in ~/.config/iaso/levels, one 'name: level' "
        "a line, or 'preset: trial'."))
    verbs = parser.add_subparsers(dest="verb")
    setter = verbs.add_parser("set", help="the levels of this checkout's loop, replacing its "
                                          "old ones; none clears them")
    setter.add_argument("levels", nargs="*", metavar="NAME=LEVEL|PRESET",
                        help=f"a check, a family (gate.*) or a preset ({', '.join(PRESETS)})")
    setter.add_argument("--models", default="", help="the models the loop runs on")
    for sub in (parser, setter):
        sub.add_argument("--root", default=None)
        sub.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    root = resolve_root(args.root)
    try:
        if args.verb == "set":
            set_loop(root, args.levels, args.models)
            if level("guard.stage", root) != BLOCK:
                from iaso import stages

                stages.let_through(root)
        for path in (loop_file(root), machine_file()):
            settings(path)
    except ValueError as exc:
        print(f"iaso: {exc}", file=sys.stderr)
        return 2
    caught = counts(root)
    rows = [{"check": n, "level": level(n, root), "what": what, "caught": caught.get(n, {})}
            for n, what in CHECKS.items()]
    if args.json:
        print(json.dumps(rows, ensure_ascii=False))
        return 0
    for row in rows:
        got = row["caught"]
        times = sum(n for k, n in got.items() if k != "different")
        print(f"{row['level']:<6} {row['check']:<24} {row['what']}"
              + (f" ({times} times, {got['different']} different)" if times else ""))
    return 0
