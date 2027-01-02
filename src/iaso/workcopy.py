"""SR-532: the one place a work copy is made. Every copy sits under the main checkout's
``.iaso/wt/<kind>-<slug>`` on a named branch, sparse (no tracked log entries), and has an
entry in a ledger in git's shared folder naming who it serves."""

from __future__ import annotations

import argparse
import contextlib
import functools
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from iaso.paths import state_dir


class Refused(RuntimeError):
    """No copy is given (low disk, or another session has it); the message says why."""


def _git(cwd: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8")
    if check and done.returncode:
        raise RuntimeError(f"git {args[0]} failed: {(done.stderr or done.stdout).strip()}")
    return done.stdout


def _mb(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) // 10**6


def main_root(root: Path) -> Path:
    """The main checkout, whichever copy ``root`` is in."""
    common = _git(Path(root), "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    return Path(common).parent


def _ledger_file(root: Path) -> Path:
    return Path(_git(Path(root), "rev-parse", "--path-format=absolute",
                     "--git-common-dir").strip()) / "iaso-copies"


def _copies(common: Path) -> list[tuple[Path, float]]:
    """Every work copy git knows, and when it was made (git writes ``commondir`` only then)."""
    found = []
    for file in (common / "worktrees").glob("*/gitdir"):
        with contextlib.suppress(OSError):      # another session may remove one meanwhile
            made = (file.parent / "commondir").stat().st_mtime
            found.append(((file.parent / file.read_text("utf-8").strip()).resolve().parent, made))
    return found


def _session_open(main: Path, sid: str) -> bool | None:
    """Whether the session goes on, or None when no copy has its folder. Main's word counts; a
    session started in another copy has its folder there."""
    common = _ledger_file(main).parent
    for trees in ([main], [path for path, _ in _copies(common)]):
        if found := [d for t in trees if (d := state_dir(t) / "session" / sid).is_dir()]:
            return any(not (d / "ended.json").exists() for d in found)
    return None


NAMED_LATE_S = 120      # how long after its command a copy with a computed path may appear


def ledger(root: Path) -> list[dict[str, Any]]:
    """Every copy made, newest entry per path: ``{"path", "serves"}``. An entry with a time in
    place of a path (``note_agents``) stands for the copies made right after it.
    shortcut: one the owner makes by hand in those two minutes counts as the agent's; the sweep
    still saves its work. A hook after the command would tell them apart, at a cost per call."""
    file = _ledger_file(root)
    rows = [json.loads(x) for x in file.read_text("utf-8").splitlines() if x] \
        if file.exists() else []
    named = {r["path"]: r for r in rows if r["path"]}
    for row in (r for r in rows if not r["path"]):
        for path, made in _copies(file.parent):
            if -1 <= made - row["at"] <= NAMED_LATE_S:
                named.setdefault(str(path), {"path": str(path), "serves": row["serves"]})
    return [r for r in named.values() if r["serves"] is not None]


def _worktree_call(words: list[str]) -> tuple[str, str, list[str]] | None:
    """``(verb, -C folder, its paths and names)`` when ``words`` is git's ``worktree add`` or
    ``worktree move``."""
    from iaso.guard import _ASSIGN, _PREFIX_WORDS, _base

    rest = list(words)
    while rest and (_ASSIGN.match(rest[0]) or rest[0] in _PREFIX_WORDS):
        rest.pop(0)
    if not rest or _base(rest.pop(0)).lower() != "git":
        return None
    at = ""
    while rest and rest[0].startswith("-"):
        at = rest[1] if rest[0] == "-C" and rest[1:] else at
        rest = rest[2:] if rest[0] in ("-C", "-c") else rest[1:]
    if rest[:1] != ["worktree"] or rest[1:2] not in (["add"], ["move"]):
        return None
    names, args = [], iter(rest[2:])
    for arg in args:
        if arg in ("-b", "-B", "--reason"):
            next(args, "")
        elif not arg.startswith("-"):
            names.append(arg)
    return rest[1], at, names


def _filled(word: str, known: dict[str, str]) -> str:
    """``word`` with the ``known`` variables put in; any other stays as written."""
    for _ in range(4):      # one variable may be set from another
        word = re.sub(r"\$(?:(\w+)|\{(\w+)\})", lambda m: known.get(m[1] or m[2], m[0]), word)
    return word


def _plain_variables(command: str) -> dict[str, str]:
    """HOME, and the variables ``command`` sets exactly once, to a value it spells out (never a
    computed one, a loop's or one it reads in)."""
    found = re.findall(r"(?:^|[;&\n]|\bexport\s)\s*([A-Za-z_]\w*)=(\"[^\"`]*\"|'[^'$]*'|"
                       r"[^\s;&|\"'`()]+)(?=\s*(?:[;&\n]|$))", command)
    return {"HOME": str(Path.home()), **{
        name: value.strip("\"'") for name, value in found if "$(" not in value
        and len(re.findall(rf"(?<![${{\w]){name}\b", command)) == 1}}


def note_agents(command: str, cwd: Path, session: str) -> None:
    """SR-533: the copies an agent's ``command`` makes or moves with git itself, put in the
    ledger for its session, so the sweep treats them as the one command's. The hook calls it
    before the command runs. A variable the command itself sets is read; for a path known only
    once the command runs, the time is noted (``ledger``). Left out: a folder already there (git
    refuses it), a session no copy knows."""
    from iaso.guard import commands
    from iaso.stale import _safe_session

    here, sid = Path(cwd), _safe_session(session)
    known = _plain_variables(command)
    for raw in commands(command):
        words = [_filled(w, known) for w in raw]
        if words[0] in ("cd", "pushd") and len(words) > 1 and not words[1].startswith("-"):
            here = (here / Path(words[1]).expanduser()).resolve()
            continue
        verb, at, names = _worktree_call(words) or ("", "", [])
        need = 2 if verb == "move" else 1
        if not verb or any(c in x for x in (str(here), at, *names[:need]) for c in "$`*?"):
            main = main_root(Path(cwd))
            if verb == "add" and sid and _session_open(main, sid) is not None:
                _write(main, [{"path": "", "at": time.time(), "serves": {"session": sid}}])
            continue
        if len(names) < need:
            continue
        base = here / Path(at).expanduser()
        main = main_root(base)
        first = (base / Path(names[0]).expanduser()).resolve()
        rows = []
        if verb == "move":
            serves = {r["path"]: r["serves"] for r in ledger(main)}.get(str(first))
            to = (base / Path(names[1]).expanduser()).resolve()
            if serves is not None:
                rows = [{"path": str(first), "serves": None},      # no copy there any more
                        {"path": str(to / first.name if to.is_dir() else to), "serves": serves}]
        elif sid and not first.exists() and _session_open(main, sid) is not None:
            rows = [{"path": str(first), "serves": {"session": sid}}]
        _write(main, rows)


def _write(main: Path, rows: list[dict[str, Any]]) -> None:
    with _ledger_file(main).open("a", encoding="utf-8") as out:
        out.writelines(json.dumps(row) + "\n" for row in rows)


def make(root: Path, kind: str, slug: str, serves: dict[str, Any], *,
         free_gb: float | None = None, branch: str | None = None) -> Path:
    """``<main>/.iaso/wt/<kind>-<slug>``, made when missing, always under the main checkout
    (never inside another copy). ``branch`` defaults to ``<kind>/<slug>``; an existing
    branch is checked out, else created. A copy that another open session has is refused, but
    for a case's: SR-708 lets a session take it."""
    from iaso import selfdebug  # the disk floor of SR-402, one number (DEC-495)

    main = main_root(root)
    path = state_dir(main) / "wt" / f"{kind}-{slug}"
    if kind != "debug" and path.exists():
        has = next((r["serves"].get("session") for r in ledger(main)
                    if r["path"] == str(path)), None)
        if has and has != serves.get("session") and _session_open(main, str(has)):
            on = _git(path, "branch", "--show-current", check=False).strip() or "no branch"
            raise Refused(f"{path.name} is the work copy of another open session ({has}), on "
                          f"{on}: choose another name")
    from iaso import gitfolder

    closed = gitfolder.closed(main)
    if not path.exists():
        free = shutil.disk_usage(main).free / 1e9 if free_gb is None else free_gb
        if free < selfdebug.FLOOR_GB:
            gone = sweep(main, apply=False)["removed"]    # SR-402: the copies a sweep would take
            sizes = ", ".join(f"{n} ({_mb(state_dir(main) / 'wt' / n)} MB)" for n in gone)
            raise Refused(f"only {free:.1f} GB free (the floor is {selfdebug.FLOOR_GB} GB): "
                          f"no work copy made for {kind}-{slug}, the case stays open; "
                          + (f"these unused copies could go: {sizes}; remove them with "
                             "iaso debug prune" if gone
                             else "no unused copy could be removed automatically"))
        branch = branch or f"{kind}/{slug}"
        if closed:
            entry = gitfolder.ask(root, "copy", kind=kind, slug=slug, branch=branch, serves=serves)
            path.mkdir(parents=True)
            (path / ".git").write_text(f"gitdir: {entry}\n", encoding="utf-8")
            _git(path, "checkout-index", "-a")
            return path
        known = subprocess.run(["git", "rev-parse", "--verify", "-q", branch], cwd=main,
                               capture_output=True).returncode == 0
        add(functools.partial(_git, main), path, branch, known)
        # SR-400: the log's tracked entry files stay out (git still counts them present)
        subprocess.run(["git", "sparse-checkout", "set", "--no-cone", "--stdin"], cwd=path,
                       input=f"/*\n!/{state_dir(main).name}/log/\n", text=True, check=True,
                       capture_output=True)
        _git(path, "checkout", "-q")
    if not closed:      # a copy that is there keeps the entry it has
        note(main, path, serves)
    return path


def add(git: Callable[..., Any], path: Path, branch: str, known: bool) -> None:
    """Enter a copy at ``path`` in git, its files not written yet; ``known``: the branch exists.
    ``git`` runs a command in the main checkout."""
    git("worktree", "add", "-q", "--no-checkout",
        *([str(path), branch] if known else ["-b", branch, str(path)]))


def note(main: Path, path: Path, serves: dict[str, Any]) -> None:
    """Enter in the ledger who the copy serves."""
    _write(main, [{"path": str(path), "serves": serves}])


def run(command: str, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="iaso workcopy",
                                     description="Make a work copy under .iaso/wt (SR-532).")
    parser.add_argument("kind", nargs="?", default="", help="or: migrate [--apply]")
    parser.add_argument("slug", nargs="?", default="")
    parser.add_argument("--apply", action="store_true", help="migrate: do it (default: dry run)")
    parser.add_argument("--done-job", metavar="NAME", help="mark the job's copies finished")
    parser.add_argument("--serves", action="append", default=[], metavar="KEY=VALUE",
                        help="who the copy serves: session, loop, case, job (repeatable)")
    parser.add_argument("--branch", default=None)
    args = parser.parse_args(argv)
    if args.kind == "migrate":      # the owner's clean-up of copies this command did not make
        return _migrate(args.apply)
    if args.done_job:   # the job a copy serves has ended: the sweep may take the copy
        return done_job(Path.cwd(), args.done_job)
    if not args.kind or not args.slug:
        parser.error("kind and slug are required")
    serves = dict(s.split("=", 1) for s in args.serves)
    if "pid" in serves:     # the sweep tests liveness of an int pid
        if not serves["pid"].isdigit():
            parser.error(f"pid must be a number, not {serves['pid']!r}")
        serves["pid"] = int(serves["pid"])
    if "session" not in serves:     # the sweep keeps a copy whose session is still open
        from iaso.stale import SESSION_ENV, _safe_session
        for name in SESSION_ENV:
            if named := (os.environ.get(name) or "").strip():
                serves["session"] = _safe_session(named)
                break
    from iaso import gitfolder

    try:
        print(make(Path.cwd(), args.kind, args.slug, serves, branch=args.branch))
    except (Refused, gitfolder.Closed) as exc:
        print(f"iaso: workcopy: {exc}", file=sys.stderr)
        return 1
    return 0


def done_job(root: Path, name: str) -> int:
    """Mark ``name``'s job finished: its copies stop being in use. Later ledger rows win."""
    for row in ledger(root):
        if row["serves"].get("job") == name:
            with _ledger_file(root).open("a", encoding="utf-8") as out:
                out.write(json.dumps({"path": row["path"],
                                      "serves": {**row["serves"], "done": True}}) + "\n")
    return 0


def _migrate(apply: bool) -> int:
    found = sweep(Path.cwd(), migrate=True, apply=apply)
    for line in found["kept"]:
        print(f"iaso: workcopy: {line}")
    verb = "removed" if apply else "would save and remove"
    print(f"iaso: workcopy: {verb} {len(found['removed'])} copies"
          + (": " + ", ".join(found["removed"]) if found["removed"] else "")
          + ("" if apply else " (dry run; --apply does it)"))
    return 0


def _in_progress(tree: Path) -> str:
    """A merge, rebase, cherry-pick or revert under way in this copy."""
    for name in ("MERGE_HEAD", "rebase-merge", "rebase-apply", "CHERRY_PICK_HEAD", "REVERT_HEAD"):
        if (tree / _git(tree, "rev-parse", "--git-path", name).strip()).exists():
            return name
    return ""


def _dirty(tree: Path) -> list[str]:
    """The files with unsaved work; iaso's own log files are carried, not work."""
    from iaso import log

    return [x[3:].strip('"') for x in _git(
        tree, "status", "--porcelain", "--untracked-files=all").splitlines()
        if not log.untracked_own(tree, x)]


def _landed_a_day(main: Path, tree: Path) -> bool:
    """SR-535 EX-7: the copy's own commits have all been in main for a day, and in that day it
    was not made nor moved to another commit; nothing in it is unsaved. A tip on main's own
    line is no landed work: a copy just made, or one with no commit yet."""
    from iaso.boundary.premerge import default_branch_of

    day_ago = int(time.time()) - 86400
    moved = Path(_git(tree, "rev-parse", "--path-format=absolute", "--git-path", "logs/HEAD"
                      ).strip()).read_text("utf-8").splitlines()[-1:]
    if not moved or int(moved[0].partition("\t")[0].split()[-2]) > day_ago:    # git may empty it
        return False
    tip = _git(tree, "rev-parse", "HEAD").strip()
    line = [x.split() for x in _git(
        main, "rev-list", "--first-parent", "--timestamp",
        f"refs/heads/{default_branch_of(main)}", check=False).splitlines()]
    then = next((sha for at, sha in line if int(at) <= day_ago), "")
    return bool(then) and tip not in {sha for _, sha in line} \
        and subprocess.run(["git", "merge-base", "--is-ancestor", tip, then], cwd=main,
                           capture_output=True).returncode == 0 \
        and not _dirty(tree)


def _archive(main: Path, tree: Path) -> None:
    """SR-535 EX-10: iaso's own log entries and session files that git does not track in the
    copy, put in ``<git common dir>/iaso-removed`` before it goes; an error keeps the copy.
    shortcut: nothing deletes these archives (about 1 MB each); give them an age limit when
    they take real room."""
    own = state_dir(tree).name
    names = [n for n in _git(tree, "ls-files", "-o", "-z", "--", f"{own}/log",
                             f"{own}/session").split("\0") if n]
    if not names:
        return
    folder = _ledger_file(main).with_name("iaso-removed")
    folder.mkdir(exist_ok=True)
    target = folder / f"{tree.name}-{time.strftime('%Y%m%dT%H%M%S', time.gmtime())}.tar.gz"
    partial = target.with_suffix(".part")
    with tarfile.open(partial, "w:gz") as out:
        for name in names:
            out.add(tree / name, name)
    partial.replace(target)


def _open_cases(main: Path, trees: list[Path]) -> dict[str, str]:
    """The unsettled debug cases of main and of every work copy (a fixer started from a copy
    files its case there), each id with the name of its copy; where main has the case, main's
    word counts."""
    from iaso import casestate, debug, selfdebug

    known = {str(c["id"]): c for c in debug.all_cases(main)}
    copies = [(str(c["id"]), c) for t in trees if t != main
              for c in debug.all_cases(t) if str(c["id"]) not in known]
    return {i: selfdebug._copy_slug(c) for i, c in (*known.items(), *copies)
            if debug.state(c) not in casestate.DONE}


def _busy(tree: Path, serves: dict[str, Any], cases: dict[str, str]) -> str:
    """Why a copy is in use: a live session (its folder has no ``ended.json``), until the copy's
    work has been in main for a day, or process, a job not marked finished, an open debug case or
    loop, or any process working inside it."""
    from iaso import progress
    from iaso.boundary.landing import _loop_reason, works_in

    main = main_root(tree)
    if progress._alive(serves.get("pid")):
        return "its session is running"
    if serves.get("job") and not serves.get("done"):
        return "its job has not finished"
    if (sid := serves.get("session")) and _session_open(main, str(sid)) \
            and not _landed_a_day(main, tree):
        return "its session has not ended"
    if why := _in_progress(tree):
        return f"a {why} is in progress"
    if works_in(tree):
        return "a process works in it"
    if any(c == serves.get("case") or tree.name == f"debug-{slug}" for c, slug in cases.items()):
        return "an open debug case needs it"
    branch = _git(tree, "branch", "--show-current").strip()
    return _loop_reason(main, tree, branch) if branch else ""


def sweep(root: Path, *, migrate: bool = False, apply: bool = True) -> dict[str, list[str]]:
    """SR-535: remove every unused work copy the one command made (deepest first): its
    uncommitted work is committed on its branch (a detached or branchless copy gets one named
    after the copy), then it goes. Other copies are only listed, unless ``migrate`` (the owner's
    clean-up) takes those instead; without ``apply`` that changes nothing. A branch is never
    deleted; a copy holding ignored work-like files, or one that a nested or case-holding copy
    keeps, is kept and listed. ``{"removed": [names], "kept": [lines]}``."""
    from iaso.boundary import landing
    from iaso.boundary.premerge import default_branch_of
    from iaso.understand.recover import forget_sessions_under

    main = main_root(root)
    serving = {str(Path(r["path"]).resolve()): r["serves"] for r in ledger(main)}
    listing = _git(main, "worktree", "list", "--porcelain").split("\n\n")
    trees = [Path(b.splitlines()[0][len("worktree "):]).resolve() for b in listing if b.strip()]
    cases = _open_cases(main, trees)
    removed: list[str] = []
    kept: list[str] = []
    for tree in sorted((t for t in trees if t != main), key=lambda t: -len(t.parts)):
        if (str(tree) in serving) == migrate:
            if not migrate:
                kept.append(f"work copy {tree.name} kept: not made by iaso workcopy "
                            "(the owner's `iaso workcopy migrate` moves it in)")
            continue
        try:
            if why := _busy(tree, serving.get(str(tree), {}), cases) or landing._held(main, tree):
                kept.append(f"work copy {tree.name} kept: {why}")
                continue
            if work := landing.ignored_work(tree):
                kept.append(f"work copy {tree.name} kept: ignored files that may be work "
                            f"({', '.join(work[:3])})")
                continue
            branch = _git(tree, "branch", "--show-current").strip()
            dirty = _dirty(tree)
            if dirty and branch == default_branch_of(main):    # its commit would skip the checks
                kept.append(f"work copy {tree.name} kept: unsaved work on main itself")
                continue
            if apply:
                saved = _git(tree, "for-each-ref", "--contains", "HEAD", "refs/heads").strip()
                if not branch and (dirty or not saved):
                    branch = tree.name
                    if subprocess.run(["git", "rev-parse", "-q", "--verify",
                                       f"refs/heads/{branch}"], cwd=main,
                                      capture_output=True).returncode == 0:
                        branch += "-" + _git(tree, "rev-parse", "--short", "HEAD").strip()
                    _git(tree, "switch", "-q", "-c", branch)
                if dirty:
                    _git(tree, "add", "-A", "--", *dirty)
                    _git(tree, "commit", "-q", "--no-verify", "-m",
                         f"iaso sweep: work left in {tree.name}")
                ahead = int(_git(main, "rev-list", "--count", f"HEAD..refs/heads/{branch}").strip())
                landing.carry_local_entries(main, tree)   # DEC-116: the owner's words stay here
                _archive(main, tree)
                _git(main, "worktree", "remove", "--force", str(tree))
                forget_sessions_under(tree)
                if ahead:    # SR-517: nothing is merged; the coordinator lands the saved work
                    kept.append(f"work copy {tree.name} saved on branch {branch}, waiting for "
                                "the landing coordinator")
            else:
                kept.append(f"work copy {tree.name}: would commit {len(dirty)} changed files on "
                            f"{branch or 'a new branch'} and remove it")
            removed.append(tree.name)
        except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
            kept.append(f"work copy {tree.name} kept: {str(exc).strip().splitlines()[-1][:120]}")
    return {"removed": removed, "kept": kept}
