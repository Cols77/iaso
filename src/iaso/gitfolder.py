"""The few writes an iaso command makes in git's folder, where a sandbox keeps that folder
read-only, as Codex does for every command of its agent.

The command itself stays in the sandbox. It leaves a request in its own cache folder: the name of
one of ``WRITES`` and plain data. The session's worker, started outside the sandbox by a hook the
owner trusted, makes that one write and leaves the answer in git's folder, which a sandboxed
command can read and not write.

Any program in the sandbox can leave a request, so each write is harmless whoever asks for it.
None takes a command, a path outside iaso's own or a variable; git's arguments are built here, and
git runs in the main checkout alone, whose ``.git`` the sandbox protects, never in the copy that
asks. Nothing a request names is opened or written in the project."""

from __future__ import annotations

import contextlib
import json
import os
import re
import stat
import subprocess
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

ANSWERS = "iaso-answers"        # in git's folder; a Codex hook makes it, and so turns this on
ASKS = "git-writes"             # in a checkout's cache folder
ALIVE = "alive"                 # touched in ANSWERS while a worker serves
LARGEST = 4_000_000             # bytes of one request
START_S, QUIET_S, WAIT_S = 8.0, 10.0, 60.0
LOOK_S, IDLE_LOOK_S = 0.05, 0.5
KEPT_S = 600.0                  # an answer, and a request nobody took
_ID = re.compile(r"[0-9a-f]{32}")
_PIN = re.compile(r"sha256:[0-9a-f]{64}")
_INTENT = re.compile(r"INT-\d{1,6}")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,80}")


_gone = False       # no helper answered this process: the next write does not wait for it again


class Closed(RuntimeError):
    """git's folder can't be written here and the write was not made."""

    exit_code = 2


class Refused(ValueError):
    """A request that is not exactly one of the writes this module makes."""


def _common(root: Path | str) -> Path | None:
    from iaso.awareness.gitfiles import common_dir

    return common_dir(Path(root))


def closed(root: Path | str) -> bool:
    """A sandbox keeps git's folder read-only for this process."""
    common = _common(root)
    return common is not None and common.is_dir() and not os.access(common, os.W_OK)


# ---- the command's side ---------------------------------------------------------------------

def ask(root: Path | str, what: str, **data: Any) -> Any:
    """Have the session's worker make the write ``what``; its result. ``Closed`` when it refuses
    or when none answers."""
    from iaso.paths import IasoPaths

    global _gone
    common = _common(root)
    if common is None:
        raise Closed("no git folder here")
    answers, name = common / ANSWERS, uuid.uuid4().hex
    end = time.monotonic() + (0 if _gone else START_S)     # a hook has just started the worker
    while _age(answers / ALIVE) > QUIET_S:
        if time.monotonic() >= end:
            _gone = True
            raise Closed(f"git's folder is read-only here ({common}) and iaso's helper outside "
                         "the sandbox does not answer")
        time.sleep(LOOK_S)
    folder = IasoPaths(Path(root)).cache / ASKS
    folder.mkdir(parents=True, exist_ok=True)
    request = folder / f"{name}.json"
    tmp = folder / f".{name}.tmp"
    tmp.write_text(json.dumps({"what": what, "data": data}), encoding="utf-8")
    os.replace(tmp, request)
    try:
        end = time.monotonic() + WAIT_S
        while time.monotonic() < end:
            with contextlib.suppress(OSError, ValueError):
                said = json.loads((answers / f"{name}.json").read_text(encoding="utf-8"))
                if "no" in said:
                    raise Closed(str(said["no"]))
                return said["yes"]
            time.sleep(LOOK_S)
    finally:
        request.unlink(missing_ok=True)
    raise Closed("iaso's helper outside the sandbox took too long")


def _age(path: Path) -> float:
    try:
        return time.time() - path.stat().st_mtime
    except OSError:
        return float("inf")


# ---- the writes ------------------------------------------------------------------------------

def _git(main: Path, *args: str, data: bytes | None = None, cwd: Path | None = None) -> str:
    # no variable of another git command, no hook or file watcher, and nothing fetched: a
    # repository can name a program for each of these
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none", "GIT_TERMINAL_PROMPT": "0"}
    done = subprocess.run(["git", "-c", f"core.hooksPath={os.devnull}", "-c",
                           "core.fsmonitor=false", *args], cwd=cwd or main, env=env, input=data,
                          capture_output=True, timeout=60)
    if done.returncode:
        raise Closed(f"git {args[0]}: {done.stderr.decode('utf-8', 'replace').strip()[:200]}")
    return done.stdout.decode("utf-8", "replace").strip()


def _text(value: Any) -> str:
    if not isinstance(value, str):
        raise Refused("not a text")
    return value


def _like(pattern: re.Pattern[str], value: Any) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise Refused(f"not a name iaso uses: {value!r:.80}")
    return value


def _ids(main: Path, tree: Any, counts: Any, high: Any) -> dict[str, list[str]]:
    """Reserve record numbers. At worst numbers are skipped."""
    from iaso.ids import reservation

    return reservation.reserve_for(main, tree, _numbers(counts, reservation.PREFIX, 1, 50),
                                   _numbers(high, reservation.PREFIX.values(), 0, 999_999))


def _numbers(value: Any, names: Any, least: int, most: int) -> dict[str, int]:
    if not isinstance(value, dict) or not set(value) <= set(names) \
            or not all(type(n) is int and least <= n <= most for n in value.values()):
        raise Refused("not iaso's kinds of record with a number each")
    return value


def _pin(main: Path, _tree: Any, pin: Any, text: Any) -> None:
    """Keep the version of a file a link was made on. At worst a text is kept that no link
    names: whoever reads one compares it with the link, and one already kept stays."""
    from iaso import links

    _like(_PIN, pin)
    if not links.kept(main, pin):
        links.keep(main, pin, _git(main, "hash-object", "-w", "--stdin",
                                   data=_text(text).encode()))


def _ideas(main: Path, _tree: Any, ideas: Any) -> list[str]:
    """Add ideas, always as the agent's. At worst the list gets some nobody wants."""
    from iaso import ideas as ledger

    fields = {"text", "why", "loop", "priority", "reason"}
    if not isinstance(ideas, list) or not all(
            isinstance(i, dict) and set(i) == fields
            and all(isinstance(v, str) for v in i.values()) for i in ideas):
        raise Refused("not ideas with their words")
    for idea in ideas:
        ledger._rated(idea["priority"], idea["reason"])
    return ledger.agents_ideas(main, ideas)


def _put_off(main: Path, _tree: Any, items: Any, loop: Any, replaces: Any) -> list[str]:
    """Note the parts a loop puts off as ideas. At worst the list gets some nobody wants, or an
    agent's open idea of a loop gets new words beside its earlier ones."""
    from iaso import ideas

    if not isinstance(replaces, list):
        raise Refused("not loops")
    loops = [_like(_INTENT, one) for one in (loop, *replaces)]
    found = ideas.later_items(items)
    mine = [r for r in ideas.load(main) if r["loop"] in loops and r["by"] != "agent"]
    if any(i.get("same_as") in {r["id"] for r in mine}
           or any(ideas._same(r["text"], i["idea"]) for r in mine) for i in found):
        raise Refused("one of these is an idea of the owner's")
    return ideas.put_off(main, found, loop, replaces)


def _copy(main: Path, _tree: Any, kind: Any, slug: Any, branch: Any, serves: Any) -> str:
    """git's own part of a work copy, its folder in ``worktrees/``; the command writes the files.
    At worst there is one more entry there, or a new branch at main's commit. The entry is made
    in git's folder and then points at the copy's place, so nothing is written in the project."""
    from iaso import workcopy
    from iaso.awareness.gitfiles import worktrees
    from iaso.paths import state_dir

    name = f"{_like(_NAME, kind)}-{_like(_NAME, slug)}"
    if _text(branch).startswith("-") \
            or _git(main, "check-ref-format", "--branch", branch) != branch:
        raise Refused(f"not a branch name: {branch!r:.80}")
    if not isinstance(serves, dict) or len(json.dumps(serves)) > 1000 or not all(
            isinstance(v, str) or type(v) is int for v in serves.values()):
        raise Refused("not who a work copy serves")
    place = state_dir(main) / "wt" / name
    if any(tree.path == place for tree in worktrees(main)):
        raise Refused(f"{name} is there already")
    made = main / ".git" / ANSWERS / "copies" / name
    made.parent.mkdir(exist_ok=True)
    try:
        known = bool(_git(main, "for-each-ref", "--format=x", f"refs/heads/{branch}"))
        _git(main, "worktree", "add", "-q", "--no-checkout",
             *([str(made), branch] if known else ["-b", branch, str(made), "HEAD"]))
        entry = Path(_git(main, "rev-parse", "--absolute-git-dir", cwd=made))
        _git(main, "sparse-checkout", "set", "--no-cone", "--stdin", cwd=made,
             data=f"/*\n!/{state_dir(main).name}/log/\n".encode())
        _git(main, "read-tree", "-m", "HEAD", cwd=made)
        (entry / "gitdir").write_text(f"{place / '.git'}\n", encoding="utf-8")
        workcopy.note(main, place, serves)
    finally:
        import shutil

        shutil.rmtree(made, ignore_errors=True)
    return str(entry)


WRITES: dict[str, Callable[..., Any]] = {"ids": _ids, "pin": _pin, "ideas": _ideas,
    "put_off": _put_off, "copy": _copy}


# ---- the worker's side -----------------------------------------------------------------------

def _request(path: Path) -> tuple[str, dict[str, Any]]:
    """What ``path`` asks for; an agent can make anything of it: a link, a pipe, a huge file."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as fh:
        seen = os.fstat(fh.fileno())
        if not stat.S_ISREG(seen.st_mode) or seen.st_size > LARGEST:
            raise Refused("not a request")
        raw = json.loads(fh.read(LARGEST + 1))
    if not isinstance(raw, dict) or set(raw) != {"what", "data"} or raw["what"] not in WRITES \
            or not isinstance(raw["data"], dict):
        raise Refused("not one of the writes iaso makes for a command")
    return raw["what"], raw["data"]


def _project_config(main: Path, trees: list[Path]) -> str:
    """A file the agent can write that git's configuration includes, or ""."""
    said = _git(main, "config", "--list", "--show-origin", "-z").split("\0")
    for origin, entry in zip(said[::2], said[1::2], strict=False):
        key, _, value = entry.partition("\n")
        if key == "include.path" or (key.startswith("includeif.") and key.endswith(".path")):
            base = (main / origin.removeprefix("file:")).parent
            named = Path(os.path.normpath(base / os.path.expanduser(value)))
            if any(named.is_relative_to(t) or named.resolve().is_relative_to(t.resolve())
                   for t in trees) and not named.is_relative_to(main / ".git"):
                return str(named)
    return ""


def serve(main: Path, common: Path) -> int:
    """Make the writes the repository's checkouts ask for now; how many requests there were."""
    from iaso.awareness.gitfiles import worktrees
    from iaso.paths import IasoPaths

    answers, trees, count = common / ANSWERS, worktrees(main), 0
    for tree in trees:
        try:
            names = os.listdir(IasoPaths(tree.path).cache / ASKS)
        except OSError:
            continue
        for name in names:
            path = IasoPaths(tree.path).cache / ASKS / name
            if not _ID.fullmatch(name.removesuffix(".json")) or _age(path) > KEPT_S:
                continue
            answer = answers / name
            try:    # of two sessions' workers one takes it, and it is made once
                answer.touch(exist_ok=False)
            except OSError:
                continue
            count += 1
            try:
                what, data = _request(path)
                if named := _project_config(main, [t.path for t in trees]):
                    raise Refused(f"git's configuration includes a file of the project: {named}")
                said = {"yes": WRITES[what](main, tree, **data)}
            except Exception as exc:  # noqa: BLE001 - the command that asked says it
                said = {"no": f"{type(exc).__name__}: {exc}"[:500]}
            tmp = answers / f".{name}.tmp"
            tmp.write_text(json.dumps(said), encoding="utf-8")
            os.replace(tmp, answer)
    return count


def _home(root: Path) -> tuple[Path, Path] | None:
    """The main checkout and its git folder; None where there is no such pair (a bare one)."""
    common = _common(root)
    return (common.parent, common) if common and common.name == ".git" else None


def turn_on(root: Path | str) -> None:
    """A hook of a host with a sandbox says that its session's worker is to serve."""
    if home := _home(Path(root)):
        (home[1] / ANSWERS).mkdir(exist_ok=True)


@contextlib.contextmanager
def serving(root: Path | str) -> Iterator[None]:
    """While the block runs, a thread makes the writes sandboxed commands ask for."""
    home, over = _home(Path(root)), threading.Event()

    def look() -> None:
        assert home is not None
        main, answers, last = home[0], home[1] / ANSWERS, 0.0
        while not over.wait(LOOK_S if time.monotonic() - last < QUIET_S else IDLE_LOOK_S):
            if not answers.is_dir():
                continue
            try:
                if _age(answers / ALIVE) > QUIET_S / 4:
                    (answers / ALIVE).touch()
                    for old in answers.glob("*.json"):
                        if _age(old) > KEPT_S:
                            old.unlink(missing_ok=True)
                if serve(main, home[1]):
                    last = time.monotonic()
            except Exception:  # noqa: BLE001 - the next look tries again
                continue

    thread = threading.Thread(target=look, daemon=True)
    if home is not None:
        thread.start()
    try:
        yield
    finally:
        over.set()
        if home is not None:
            thread.join(5)
