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
call. A merge that iaso itself completes at the commit (a settled conflict, a record file left out)
holds once at every level, and the same commit then passes: git had already written its tree.
Standard library only: the tool-call hook imports it on every call."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager, suppress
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
    "guard.timeout": "a change let through or not when iaso's check ran out of time (Hermes)",
    "guard.question-form": "a question to the owner with an option left unexplained",
    "guard.trailer": "a commit message whose SR: line is missing or names no record",
    "turn.regression": "a test that passed before fails at the end of the turn",
    "turn.tests": "the covering tests of the turn's changes not run",
    "turn.links": "links this turn's changes made out of date",
    "gate.findings": "the agent's own findings above low",
    "gate.questions": "open questions on the loop's records",
    "gate.disagreement": "two models that judge a record differently",
    "gate.contradiction": "a record that contradicts a live one, or the owner's words (by a model)",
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
    "merge.approval": "requirements of a large request the judge has not approved",
    "merge.contradiction": "a requirement that contradicts a live one (a model reads them)",
    "merge.base": "a push whose range or commit iaso cannot read",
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
# off: a model answers while the agent waits, so a warning would cost what a stop costs
_HINTS_ONLY = {"*": WARN, **dict.fromkeys((
    "gate.contradiction", "gate.coverage", "gate.scope", "gate.critic", "ask.request",
    "ask.change", "ask.study"), OFF)}
PRESETS: dict[str, dict[str, str]] = {
    "full": {},
    "landing": {**_HINTS_ONLY, "merge.*": BLOCK, "guard.owner-words": BLOCK},
    "trial": {**_HINTS_ONLY, "merge.contradiction": OFF},
    "off": {"*": OFF},
}
PRESETS["clarify"] = {**PRESETS["landing"], "ask.problem": BLOCK}
# the names of a settings text that are no check: how it is made, not how one bites
SETTINGS = ("preset", "models", "snapshot", "recipe")
# what one loop's levels never relax: a merge concerns every session, and the owner's word is
# the owner's; the machine's own file can, and so can a profile the owner picked for the loop
# (``understand.profile``), save for the entries in their name
MACHINE_ONLY = ("merge.*", "guard.owner-words")
# in main's checkout, which every session uses, a loop's levels never relax the edit guards either
MAIN_TOO = (*MACHINE_ONLY, "guard.*")
FIXED = ("guard.owner-words", "merge.owner-words")  # the entries in the owner's name
# a question nobody asks holds nothing: the check on the left is never harder than the one right
FOLLOWS = {"gate.questions": "ask.judge", "merge.questions": "ask.judge"}

HOST = ""       # who runs iaso now, for the journal; the hook runner sets both
SESSION = ""
LOOP_SESSION = ""   # the session a loop command names with --session: that loop's levels count
MERGING = ""        # the branch whose merge is checked
_PICKED: dict[tuple[str, str], list[dict[str, str]]] = {}  # a branch's loops' picks
OPENING: dict[str, str] = {}    # the levels of the loop this very command opens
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


def _open_loop(root: Path | str) -> tuple[Path, dict] | None:
    """This session's newest open loop in this checkout, as its state file and what it holds:
    the levels live in it, so they go when it is done, dropped or handed over, and no other
    session reads them. A caller that knows no session (git's hooks, iaso's worker) gets the
    loop of the work copy it runs in; in main's checkout, none."""
    from iaso.paths import state_dir

    session = _session()
    if not session and not _work_copy(root):
        return None
    found = []
    for path in (state_dir(Path(root)) / "session").glob(f"{session or '*'}/intent/*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not data.get("handed_to") and data["stages"].get("build", {}).get(
                    "state") != "passed":
                found.append((str(data.get("opened_at") or ""), path, data))
        except (OSError, ValueError, KeyError, AttributeError, TypeError):
            continue        # no loop state: nothing is relaxed by it
    return max(found, key=lambda f: f[:2])[1:] if found else None


_SESSION_ENV = ("IASO_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID",
                "CODEX_THREAD_ID")      # ``stale.SESSION_ENV``, without its imports


def _session() -> str:
    session = LOOP_SESSION or SESSION or next(
        filter(None, (os.environ.get(n, "").strip() for n in _SESSION_ENV)), "")
    return re.sub(r"[^A-Za-z0-9_-]+", "-", session).strip("-")[:80]


def _ended(root: Path | str, session: str) -> Path:
    from iaso.paths import state_dir

    return state_dir(Path(root)) / "session" / session / "ended-levels.json"


def loop_ended(root: Path | str, session: str, held: Mapping[str, str]) -> None:
    """The loop is done in the middle of a turn: its ``turn.*`` levels hold until that turn is
    over, else a loop done in one turn never had them. The owner's next message ends it."""
    if held:
        path = _ended(root, session)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(held)), encoding="utf-8")


def new_turn(root: Path | str, session: str) -> None:
    if session:
        _ended(root, session).unlink(missing_ok=True)


def _last_turn(root: Path | str) -> dict[str, str]:
    if not (session := _session()):
        return {}
    try:
        return trusted(json.loads(_ended(root, session).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def _work_copy(root: Path | str) -> bool:
    return (Path(root) / ".git").is_file()


def _loop(root: Path | str) -> dict[str, str]:
    """What this checkout's loop sets. A setting iaso cannot read relaxes nothing: all blocks."""
    return trusted(OPENING or ((got := _open_loop(root)) and got[1].get("levels")) or {})


def trusted(held: Mapping[str, str]) -> dict[str, str]:
    """Kept levels read again; what iaso cannot read any more relaxes nothing: all blocks."""
    try:
        return parse(_text(held))
    except (ValueError, AttributeError):
        return {"preset": "full"}


def loop_recipe(root: Path | str) -> dict:
    """What the recipe the owner picked for this checkout's loop sets beside its levels:
    ``models`` by part and the steps to ``skip`` (``iaso.recipes``)."""
    got = _open_loop(root)
    held = got[1].get("recipe") if got else None
    return held if isinstance(held, dict) else {}


def _text(held: Mapping[str, str]) -> str:
    return "".join(f"{k}: {v}\n" for k, v in held.items())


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
    takes a preset's name, ``models`` says what the loop runs on, ``recipe`` names the one the owner
    picked for it (``iaso.recipes``), and ``snapshot: on`` keeps the
    exact files of each stop (``_files``)."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        key, colon, value = (part.strip() for part in line.split("#")[0].partition(":"))
        if not (key or colon):
            continue
        if not (key in ("models", "recipe") or (key == "preset" and value in PRESETS)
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
    machines = any(_covers(p, name) for p in (MACHINE_ONLY if _work_copy(root) else MAIN_TOO))
    loop, machine = _loop(root), _safe(machine_file())
    if not loop and name.startswith("turn."):
        loop, machines = _last_turn(root), True
    # where the machine decides, a loop's own level still counts when it is the harder one
    loops = [{}, loop] if machines else [loop]
    if name.startswith("merge.") and name != "merge.owner-words":
        # each loop's work keeps the owner's pick for it; one without a pick, the machine's
        # a named branch no loop is known of is not this session's loop's work either
        loops = _picks(root) or ([{}] if MERGING else loops)
        # in the loop's own checkout what it set itself counts too, where that is the harder one
        return _hardest(name, loops, machine, {} if MERGING else loop)
    return _hardest(name, loops, machine)


def _hardest(name: str, loops: Iterable[Mapping[str, str]], machine: Mapping[str, str],
             own: Mapping[str, str] | None = None) -> str:
    """``own``: levels that count only for the names they cover; the machine fills no gap there."""
    loops = list(loops)
    return max((min((_of(held, n) or _of(machine, n) or BLOCK
                     for held in [*loops, *([own] if own and _of(own, n) else [])]),
                    key=LEVELS.index) for n in (name, FOLLOWS.get(name)) if n), key=LEVELS.index)


def under(held: Mapping[str, str], root: Path | str | None = None) -> dict[str, str]:
    """Every check's level for a loop set to ``held`` on this machine; with ``root``, for one that
    works in that checkout: in main's, a loop never relaxes the edit guards (``MAIN_TOO``). A
    merge is given as it holds for the loop's own branch."""
    machine = _safe(machine_file())
    main = root is not None and not _work_copy(root)
    return {n: _hardest(n, [{}, held] if n in FIXED or main and n.startswith("guard.") else [held],
                        machine) for n in CHECKS}


@contextmanager
def merging(branch: str) -> Iterator[None]:
    """The merge or push of ``branch`` is checked: the picks for its loops count, not those for
    the branch checked out here."""
    global MERGING
    before, MERGING = MERGING, branch
    try:
        yield
    finally:
        MERGING = before


def _picks(root: Path | str) -> list[dict[str, str]]:
    key = (str(root), MERGING)
    if key not in _PICKED:
        from iaso.understand import profile

        _PICKED[key] = profile.picks(root, MERGING)
    return _PICKED[key]


def machine_preset() -> str:
    """The preset this machine is set to; "" when its file sets checks one by one."""
    held = _safe(machine_file())
    return held.get("preset", "" if held else "full")


def machine() -> tuple[str, int]:
    """The preset that sets this machine's checks, "" when a ``*`` line does, and how many checks
    or families have a level of their own. ``Unreadable`` when a line makes no sense."""
    held = settings(machine_file())
    return ("" if "*" in held else held.get("preset", "full"),
            len(held.keys() - {"*", *SETTINGS}))


def set_machine(preset: str) -> None:
    """The owner's pick for this machine, from the settings pane (``settingspane``): it replaces
    the lines that set every check and keeps the others as written."""
    path = machine_file()
    if path is None:
        raise ValueError("no home folder to keep this machine's levels in")
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    parse(text)     # a line iaso cannot read is the owner's to mend: nothing is written over it
    kept = [line for line in text.splitlines()
            if line.split("#")[0].partition(":")[0].strip() not in ("preset", "*")]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([f"preset: {preset}", *kept]) + "\n", encoding="utf-8")


def off(name: str, root: Path | str) -> bool:
    return level(name, root) == OFF


def held(name: str, reason: str, root: Path | str, about: str = "") -> bool:
    """Whether ``name`` stops the step here, counted either way: for a caller that words the
    refusal, or what it says instead, itself."""
    at = level(name, root)
    if at != OFF:
        _note(name, at, reason, root, about)
    return at == BLOCK


def stop(name: str, reason: str | None, root: Path | str, about: str = "",
         hint: str = "", points: Iterable[str] = ()) -> str:
    """``reason`` when it refuses the step, else ``""``: what every refusal passes through.
    ``about``: what makes the hint new to the session (the reason's own words when not named);
    ``hint``: what the hint says when the reason tells the agent to wait; ``points``: what it
    leaves to settle, never cut: one goes on the hint's line, several on a line each. A caller
    joins no points into ``hint`` itself, where the width would cut them."""
    if not reason:
        return ""
    at = level(name, root)
    if at != OFF:
        _note(name, at, reason, root, about)
    if at == WARN:
        _HINTS.append((f"{name}:{about or _same(reason)}", "iaso: only a hint, nothing was "
                       f"stopped ({name}): {_short(hint or reason)}{_listed(points)}"))
    if at != BLOCK:
        return ""
    try:
        settings(machine_file())
    except Unreadable as exc:   # it may block for that alone
        return f"{reason}\n{exc} ({machine_file()})"
    return reason


def hints(root: Path | str) -> list[str]:
    """The hints of this run the session has not had yet, each once and a few at most, then how
    many more there are and from which checks; the journal counts them all."""
    if not _HINTS:
        return []
    from iaso.paths import state_dir
    from iaso.present.delta import Emitter, Line, seen_path

    lines = [Line(text, subject=f"hint:{about}") for about, text in _HINTS]
    _HINTS.clear()
    emitter = SESSION and Emitter(seen_path(state_dir(Path(root)) / "session", SESSION), "hints",
                                  None, HINTS_A_CALL)
    new: dict[str, Line] = {}
    for line in emitter.fresh(lines) if emitter else lines:
        new.setdefault(line.subject if emitter else line.text, line)
    out = [line.text for line in new.values()][:HINTS_A_CALL]
    if emitter:
        emitter.add(list(new.values()))
        emitter.close()
    if left := [line.subject.split(":")[1] for line in new.values()][HINTS_A_CALL:]:
        out.append(f"iaso: {len(left)} more hint(s) not shown, from: "
                   + ", ".join(dict.fromkeys(left)))
    _told(root, out)
    return out


def forget() -> None:
    """A new call starts: hints an earlier one in this process left unsaid are not its own."""
    global LOOP_SESSION, OPENING, MERGING
    _HINTS.clear()
    _PICKED.clear()
    LOOP_SESSION, OPENING, MERGING = "", {}, ""


def _listed(points: Iterable[str]) -> str:
    flat = [" ".join(p.split()) for p in points]
    return f" {flat[0]}" if len(flat) == 1 else "".join(
        f"\n  {n}. {p}" for n, p in enumerate(flat, 1))


def by_record(ids: Iterable[str]) -> list[str]:
    """Example and assumption ids as points, one a record: ``SR-011: EX-1, EX-2``."""
    held: dict[str, list[str]] = {}
    for rid in ids:
        record, _, part = rid.partition("/")
        held.setdefault(record, []).append(part)
    return [f"{r}: {', '.join(parts)}" if all(parts) else r for r, parts in held.items()]


def _short(text: str) -> str:
    """``text`` on one line, cut after the last sentence that fits, never inside one. Of a text
    of several lines it says how many the cut left out."""
    text = text.removeprefix("iaso: ").removeprefix("refused: ")
    parts = [" ".join(p.split()) for p in text.splitlines() if p.strip()]
    text = " ".join(parts)
    if len(text) <= HINT_WIDTH:
        return text
    ends = [m.end() for m in re.finditer(r"[.;:](?= )", text)]
    kept = text[:max((e for e in ends if e <= HINT_WIDTH), default=(ends or [len(text)])[0])]
    left = sum(len(" ".join(parts[:n])) > len(kept) for n in range(1, len(parts) + 1))
    return kept + (f" ({left} more lines not shown)" if left and len(parts) > 1 else "")


def _same(reason: str) -> str:
    return hashlib.sha256(reason.encode("utf-8")).hexdigest()[:12]


def _note(name: str, at: str, reason: str, root: Path | str, about: str = "") -> None:
    """One line in the journal all work copies share, never in git: what each check is worth is
    counted from it. A note that cannot be written stops nothing.
    shortcut: the file only grows, one short line a stop; cut it when a machine's passes 50 MB."""
    loop = _loop(root)
    row = {"check": name, "level": at, "models": loop.get("models", ""),
           "profile": loop.get("recipe") or loop.get("preset") or machine_preset(),
           "copy": Path(root).name, "about": about, "why": reason[:2000], "same": _same(reason)}
    if _safe(machine_file()).get("snapshot") == "on":
        row["files"] = _files(root)
    _write(root, row)


def count_once(name: str, reason: str, root: Path | str, about: str) -> None:
    """Count what ``name`` stops or lets through here, once for the same ``about`` and level: git
    runs a merge's check again at each try and in more than one hook."""
    at = level(name, root)
    if at != OFF and not any((r.get("check"), r.get("level"), r.get("about")) == (name, at, about)
                             for r in _rows(root)):
        _note(name, at, reason, root, about)


def _told(root: Path | str, said: list[str]) -> None:
    """Which hints iaso handed to the agent, in the journal beside the stops."""
    if said:
        _write(root, {"told": said})


def _files(root: Path | str) -> str:
    """``<commit> <tree>``: the checkout's files as they are now, untracked ones too, as git
    objects: ``git archive <tree>`` unpacks them. Short-lived: git clears a tree no commit holds
    after about two weeks, so copy the ``.git`` folder to keep them longer. "" when git takes
    over 4 s in all: a tool-call hook cut at its own limit would refuse nothing."""
    import shutil
    import subprocess
    import tempfile

    from iaso import gitrun

    end = time.monotonic() + 4
    with tempfile.TemporaryDirectory() as folder:
        index = Path(folder) / "index"
        env = {**os.environ, "GIT_INDEX_FILE": str(index)}
        out = []
        try:
            shutil.copyfile(_git_dir(root) / "index", index)    # git then reads only what changed
            for args in (("rev-parse", "HEAD"), ("add", "-A"), ("write-tree",)):
                out.append(gitrun.run(
                    ["git", *args], cwd=root, env=env, check=True, text=True, capture_output=True,
                    timeout=max(0.1, end - time.monotonic())).stdout.strip())
        except (OSError, TypeError, subprocess.SubprocessError):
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
    """The one line that tells the agent to decide by itself, where the owner is not asked, and
    the one case where it asks them all the same (SR-706)."""
    if level("ask.judge", root) == BLOCK:
        return ""
    return ("iaso: checks only warn here (iaso levels lists them): when the request and something "
            "the owner decided earlier can't both hold as they are written, and the request "
            "doesn't say which counts, ask the owner one question before you build; don't choose "
            "or make the exception yourself. "
            + ("Beside the opening questions about the problem, ask"
               if level("ask.problem", root) == BLOCK else "Otherwise ask")
            + " nothing iaso does not print as a question: decide yourself and note the choice in "
            "one line of your reply")


def asked(lines: Iterable[str], models: str = "") -> dict[str, str]:
    """What a loop is to be given: ``name=level`` or a preset's name each. ``ValueError`` when
    a line makes no sense or sets a check no loop may relax softer than this machine has it."""
    rows = [f"preset: {line}" if line in PRESETS else line.replace("=", ": ", 1)
            for line in lines]
    held = parse("\n".join([*rows, *([f"models: {models}"] if models else [])]))
    if "recipe" in held:
        raise ValueError("a recipe is the owner's pick for a loop: recommend it with "
                         "iaso intent open --profile <its name>")
    machine = _safe(machine_file())
    fixed = [k for k in held if (k in MACHINE_ONLY or k in CHECKS
                                 and any(_covers(p, k) for p in MACHINE_ONLY))
             and any(LEVELS.index(held[k]) > LEVELS.index(_of(machine, n) or BLOCK)
                     for n in CHECKS if _covers(k, n))]
    if fixed:
        raise ValueError(f"a loop can't set {', '.join(fixed)} softer: only this machine's file "
                         f"({machine_file()}) does")
    return held


def set_loop(root: Path | str, lines: Iterable[str], models: str = "") -> dict[str, str]:
    """Give this session's open loop its levels, replacing the old; no line clears them, save
    when only the models are named. Not where the owner picked them: only they change that."""
    from iaso.understand.files import write_json_atomic

    lines = list(lines)
    held = asked(lines, models)
    got = _open_loop(root)
    if got is None:
        raise ValueError("no intent loop of this session is open here, and only a loop has "
                         "levels of its own")
    path, data = got
    if (picked := (data.get("profile") or {}).get("picked")) and (lines or not models):
        raise ValueError(f"the owner picked how strictly this loop is checked ({picked}); to "
                         "change it, ask them again: iaso intent open --wait --ask-again")
    if models and not lines:
        held = {**(data.get("levels") or {}), **held}
    write_json_atomic(path, {**data, "levels": held})
    free_stage(root)
    return held


def free_stage(root: Path | str) -> None:
    """The files the loop's stage locked open again where that lock only warns."""
    if level("guard.stage", root) != BLOCK:
        from iaso import stages

        stages.let_through(root)


def clear_loop(root: Path | str) -> None:
    """The branch of this work copy landed, whichever session landed it: no loop left in the
    copy keeps its levels, and what is added to the branch later has no pick."""
    from iaso.paths import state_dir
    from iaso.understand import profile
    from iaso.understand.files import write_json_atomic

    if not _work_copy(root):
        return
    profile.unbind(root)
    for path in (state_dir(Path(root)) / "session").glob("*/intent/*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.pop("levels", None):
                write_json_atomic(path, data)
        except (OSError, ValueError, AttributeError):
            continue


def happened(root: Path | str, session: str, since: str) -> list[dict]:
    """What the checks did in ``session`` from ``since`` on, oldest first.
    shortcut: the last 4 MB of the journal; a loop with more shows its latest only."""
    path, rows = journal(root), []
    try:
        with path.open("rb") as handle:
            handle.seek(max(0, path.stat().st_size - 4_000_000))
            lines = handle.read().decode("utf-8", "replace").splitlines()
    except (OSError, AttributeError):
        return []
    for line in lines:
        if f'"{session}"' not in line or '"check"' not in line:
            continue
        with suppress(ValueError):      # a line cut by the 4 MB, or by a killed process
            row = json.loads(line)
            if row.get("session") == session and str(row.get("at")) >= since \
                    and row.get("check") in CHECKS:
                rows.append(row)
    return rows


def _rows(root: Path | str) -> Iterator[dict]:
    """The journal's rows, oldest first."""
    path = journal(root)
    try:
        lines = path.read_text(encoding="utf-8").splitlines() if path else []
    except (OSError, UnicodeError):
        lines = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue        # a line cut by a killed process
        if isinstance(row, dict):
            yield row


def counts(root: Path | str) -> dict[str, dict[str, int]]:
    """``{check: {level: times, "different": distinct reasons}}`` from the journal."""
    out: dict[str, dict[str, int]] = {}
    seen: set[tuple[str, str]] = set()
    for row in _rows(root):
        try:
            name, at, same = str(row["check"]), str(row["level"]), str(row["same"])
        except KeyError:
            continue        # what the agent was told, not a stop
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
        "a line, or 'preset: trial'; in Claude Code the owner picks it in the settings pane, "
        "tab Checks."))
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
        settings(machine_file())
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
