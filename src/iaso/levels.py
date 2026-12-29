"""How hard each of iaso's checks and questions bites: ``block``, ``warn``, ``silent`` or ``off``.

``CHECKS`` names them all. A step that would be refused passes its reason to ``stop``: at
``block`` the reason comes back and refuses, as ever; at ``warn`` the step goes on, the reason
becomes a short hint for the agent (``hints``) and one line in ``journal``; ``silent`` writes the
line and tells the agent nothing (to measure what a hint changes); at ``off`` the caller skips
the work (``off``). Without a settings file everything blocks.

A lower level removes a stop, never the truth: nothing here approves a record, passes a test or
writes the owner's word. Four things have no level, because iaso breaks without them: this
machine's settings file (an agent that writes it switches off the rest), record files that are
unreadable, in conflict or share an ID, a damaged log, and two questions with one wording in one
call. Standard library only: the tool-call hook imports it on every call."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from collections.abc import Iterable
from pathlib import Path

BLOCK, WARN, SILENT, OFF = LEVELS = ("block", "warn", "silent", "off")
CHECKS = {
    "guard.owner-words": "commands and files that only the owner writes",
    "guard.records": "a record changed by hand instead of through iaso",
    "guard.main": "work done in the main checkout",
    "guard.stage": "files locked at this stage of the loop",
    "guard.request-check": "edits while iaso still checks the owner's typed request",
    "guard.edit-conflict": "an edit of a record another branch holds in another version",
    "guard.message": "a step held once so a message from another session is read",
    "guard.question-form": "a question to the owner with an option left unexplained",
    "turn.regression": "a test that passed before fails at the end of the turn",
    "turn.tests": "the covering tests of the turn's changes not run",
    "turn.links": "links this turn's changes made out of date",
    "gate.findings": "the agent's own findings above low",
    "gate.questions": "open questions on the loop's records",
    "gate.disagreement": "two models that judge a record differently",
    "gate.contradiction": "a record that contradicts a live one (a model reads them)",
    "gate.coverage": "what the records leave out of the owner's words (a model reads them)",
    "gate.examples": "an example the plan gives no test",
    "gate.scope": "plan items beyond the records (a model reads them)",
    "gate.critic": "what a second model would do differently",
    "gate.verification-plan": "a plan of the checks the owner has not agreed to",
    "gate.real-environment": "an assumption not marked as needing a real terminal, host or system",
    "gate.probe": "an assumption about a real environment that was not tried in it",
    "gate.sketch": "a design sketch the owner has not seen or has not agreed to",
    "gate.form": "a title too long, or a design page with parts missing or cut",
    "gate.live-proof": "a proof put off until after the merge, or never shown working",
    "gate.assumptions": "an assumption with no result when the loop ends",
    "gate.proof": "a requirement with no proof shown and checked",
    "gate.untraced": "changed source no requirement owns",
    "gate.fix-scope": "code of iaso's own fix that its requirement does not mention",
    "merge.owner-words": "an entry in the owner's name that they never wrote",
    "merge.conflict": "two versions of a record left open by the merge",
    "merge.links": "links out of date, or to files no test covers",
    "merge.records": "errors in the records",
    "merge.uncommitted": "record files changed in main's checkout and left out of the merge",
    "merge.untraced": "source no requirement owns",
    "merge.tests": "failing or missing tests, or no full run",
    "merge.proof": "a delivered requirement not shown working",
    "merge.questions": "open questions on the merged records",
    "merge.approval": "requirements the judge has not approved",
    "merge.contradiction": "a requirement that contradicts a live one (a model reads them)",
    "merge.base": "a push whose range iaso cannot read",
    "ask.judge": "what iaso's judge asks the owner about a record",
    "ask.request": "what is unclear in the request the owner typed",
    "ask.version": "which branch's version of a record to keep",
    "ask.change": "a request that may change a confirmed record (a model reads each request)",
    "ask.model": "which larger model fixes a fault iaso's fixer could not",
    "ask.study": "whether a step of the loop deserves a study",
    "ask.problem": "the opening questions about the problem to solve",
    "ask.one-at-a-time": "several opening questions put in one call",
    "ask.defects": "what to do with a fault: is it fixed on screen, meant that way, or from GitHub",
}
PRESETS: dict[str, dict[str, str]] = {
    "full": {},
    # off: a model answers while the agent waits, so a warning would cost what a stop costs
    "trial": {"*": WARN, **dict.fromkeys((
        "gate.contradiction", "gate.coverage", "gate.scope", "gate.critic", "merge.contradiction",
        "ask.request", "ask.change", "ask.study"), OFF)},
    "off": {"*": OFF},
}
# what one loop's levels never change: a merge concerns every session, and the owner's word is
# the owner's; the machine's own file can
MACHINE_ONLY = ("merge.*", "guard.owner-words")
# a question nobody asks holds nothing: the check on the left is never harder than the one right
FOLLOWS = {"gate.questions": "ask.judge", "merge.questions": "ask.judge"}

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
    takes a preset's name, ``models`` says what the loop runs on, and ``snapshot: on`` keeps the
    exact files of each stop (``_files``)."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        key, colon, value = (part.strip() for part in line.split("#")[0].partition(":"))
        if not (key or colon):
            continue
        if not (key == "models" or (key == "preset" and value in PRESETS)
                or (key == "snapshot" and value in ("on", "off"))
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
    machines = any(_covers(p, name) for p in MACHINE_ONLY)
    loop, machine = {} if machines else _safe(loop_file(root)), _safe(machine_file())
    names = [n for n in (name, FOLLOWS.get(name)) if n]
    return max((_of(loop, n) or _of(machine, n) or BLOCK for n in names), key=LEVELS.index)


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
        _note(name, at, reason, root, about)
    if at == WARN:
        _HINTS.append((f"{name}:{about or _same(reason)}", "iaso: only a hint, nothing was "
                       f"stopped ({name}): {_short(hint or reason)}"))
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
        out = list(dict.fromkeys(line.text for line in lines))[:HINTS_A_CALL]
        _told(root, out)
        return out
    emitter = Emitter(seen_path(state_dir(Path(root)) / "session", SESSION), "hints", None,
                      HINTS_A_CALL)
    out = emitter.add(lines)
    emitter.close()
    _told(root, out)
    return out


def forget() -> None:
    """A new call starts: hints an earlier one in this process left unsaid are not its own."""
    _HINTS.clear()


def _short(text: str) -> str:
    """``text`` on one line, cut after the last sentence that fits, never inside one."""
    text = " ".join(text.removeprefix("iaso: ").split())
    if len(text) <= HINT_WIDTH:
        return text
    ends = [m.end() for m in re.finditer(r"[.;:](?= )", text)]
    return text[:max((e for e in ends if e <= HINT_WIDTH), default=(ends or [len(text)])[0])]


def _same(reason: str) -> str:
    return hashlib.sha256(reason.encode("utf-8")).hexdigest()[:12]


def _note(name: str, at: str, reason: str, root: Path | str, about: str = "") -> None:
    """One line in the journal all work copies share, never in git: what each check is worth is
    counted from it. A note that cannot be written stops nothing.
    shortcut: the file only grows, one short line a stop; cut it when a machine's passes 50 MB."""
    row = {"check": name, "level": at, "models": _safe(loop_file(root)).get("models", ""),
           "copy": Path(root).name, "about": about, "why": reason[:2000], "same": _same(reason)}
    if _safe(machine_file()).get("snapshot") == "on":
        row["files"] = _files(root)
    _write(root, row)


def _told(root: Path | str, said: list[str]) -> None:
    """Which hints iaso handed to the agent, in the journal beside the stops."""
    if said:
        _write(root, {"told": said})


def _files(root: Path | str) -> str:
    """``<commit> <tree>``: the checkout's files as they are now, untracked ones too, as git
    objects: ``git archive <tree>`` unpacks them. Short-lived: git clears a tree no commit holds
    after about two weeks, so copy the ``.git`` folder to keep them longer."""
    import subprocess
    import tempfile

    with tempfile.TemporaryDirectory() as folder:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(folder) / "index")}
        out = []
        for args in (("rev-parse", "HEAD"), ("read-tree", "HEAD"), ("add", "-A"),
                     ("write-tree",)):
            try:
                out.append(subprocess.run(["git", *args], cwd=root, env=env, check=True, text=True,
                                          capture_output=True, timeout=30).stdout.strip())
            except (OSError, subprocess.SubprocessError):
                return ""
    return f"{out[0]} {out[-1]}"


def _write(root: Path | str, row: dict[str, object]) -> None:
    path = journal(root)
    row = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "host": HOST,
           "session": SESSION or os.environ.get("CLAUDE_CODE_SESSION_ID", ""), **row}
    try:
        if path:
            with path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def notice(root: Path | str) -> str:
    """The one line that tells the agent to decide by itself, where the owner is not asked."""
    if level("ask.judge", root) == BLOCK:
        return ""
    return ("iaso: checks only warn here (iaso levels lists them): ask the owner nothing iaso "
            "does not print as a question; decide yourself and note the choice in one line of "
            "your reply")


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


def carry_loop(source: Path | str, root: Path | str) -> None:
    """A loop that goes on in another checkout keeps its levels."""
    old, new = loop_file(source), loop_file(root)
    if old and new and old != new and old.is_file():
        new.write_text(old.read_text(encoding="utf-8"), encoding="utf-8")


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
