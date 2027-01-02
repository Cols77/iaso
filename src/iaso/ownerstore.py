"""SR-537: the owner's word is the entries the prompt and question-answer hooks wrote.

Their digests are kept one file each in ``<git common dir>/iaso-owner``, outside every work
copy and untracked. A reader that decides an entry is the owner's asks ``holds``; the entry's
own ``by`` and ``marker`` prove nothing, since a shell command can write both. An entry the
remote's default branch holds with the same words counts too (SR-537): the push check (SR-539)
held it there unless a store had it, and another clone or developer has no store of this
machine's. The local default branch proves nothing: iaso saves its log there itself.

shortcut: ``refs/remotes/origin`` is git's to move, so a command moving it by hand passes an
entry off as pushed, on this computer only: the push check asks the remote itself."""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import os
import subprocess
import time
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any

from iaso.log import SCHEMA, entry_digest
from iaso.normalize import canonical_json
from iaso.paths import IasoPaths

# git shows a replaced object (``git replace``) in place of the one it pushes: no check of the
# owner's word, in this process or one it starts, may read that
os.environ["GIT_NO_REPLACE_OBJECTS"] = "1"


def _file(root: Path | str, entry: Any) -> Path | None:
    store = IasoPaths(Path(root)).owner_store()
    if store is None:
        return None
    digest = entry.digest if hasattr(entry, "digest") else (
        entry.get("digest") if isinstance(entry, Mapping) and entry.get("digest")
        else entry_digest(entry))
    return store / str(digest).replace(":", "-")


def record(root: Path | str, entry: Any, name: str = "") -> None:
    """The hooks' write: a LogEntry, a log entry's dict, or any dict (keyed by its digest). One of
    iaso's own verdicts is signed too, for the owner's other computers; ``name``: its file."""
    target = _file(root, entry)
    if target is not None:
        from iaso import hostrecord

        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch()
        if event := hostrecord.keep(root):      # SR-745: what the host's record should hold
            target.write_text(event, encoding="utf-8")
    if name := name or getattr(entry, "name", ""):
        from iaso import signing

        signing.sign(root, name, entry)


KEPT = "kept"    # the answers an owner hook has not logged yet, in the store the guard protects


def keep_answer(root: Path | str, answer: Mapping[str, Any]) -> Path | None:
    """Case hook-question-answer-e98405d1: put what the owner answered on disk before anything
    slow, so a cut loses nothing. The name is ``<time>.<pid>.<earlier tries>.json``: the
    process working on it. None outside a git checkout, which has no store."""
    from iaso.understand.files import write_json_atomic

    store = IasoPaths(Path(root)).owner_store()
    if store is None:
        return None
    path = store / KEPT / f"{time.time_ns()}.{os.getpid()}.0.json"
    write_json_atomic(path, dict(answer))
    return path


def kept_answers(root: Path | str) -> list[Path]:
    """The kept answers of every session and work copy, oldest first."""
    store = IasoPaths(Path(root)).owner_store()
    return [] if store is None else sorted((store / KEPT).glob("*.json"))


def given_at(path: Path) -> float:
    """When the owner gave the kept answer, in seconds."""
    return int(path.name.split(".")[0]) / 1e9


TAKEN_S = 300.0     # no hook lives that long: past it the process id is another program's


def _running(pid: int) -> bool:
    from iaso.background import _alive

    return _alive(pid)


def take_answer(path: Path) -> tuple[Path, int] | None:
    """Take over a kept answer whose process is gone: ``(its new path, tries before this)``.
    None when that process still runs or another hook took it first (one rename wins). The
    file's mtime is the time of its last takeover."""
    stamp, pid, tries, _ = path.name.split(".")
    try:
        if _running(int(pid)) and time.time() - path.stat().st_mtime < TAKEN_S:
            return None
        os.utime(path)      # before the rename: no other hook sees it under its new name, old
    except OSError:
        return None
    mine = path.with_name(f"{stamp}.{os.getpid()}.{int(tries) + 1}.json")
    try:
        path.rename(mine)
    except OSError:
        return None
    return mine, int(tries)


def set_aside(path: Path) -> None:
    """A kept file nothing can read: no hook tries it again, and it is not deleted."""
    with contextlib.suppress(OSError):
        path.replace(path.with_name(path.name + ".unreadable"))


@functools.lru_cache(maxsize=8)
def _landed(root: str, tip: str) -> Mapping[str, str]:
    """The log entry files tracked at ``tip``: name -> git's hash of the file."""
    out = subprocess.run(["git", "-C", root, "ls-tree", "-r", tip, ".iaso/log/"],
                         capture_output=True, text=True, check=False)
    rows = (line.partition("\t") for line in out.stdout.splitlines())
    return {path.removeprefix(".iaso/log/"): meta.split()[2] for meta, _, path in rows}


def _said(entry: Any) -> Mapping[str, Any]:
    """What a log entry says, as its file holds it; a dict is taken as it is."""
    if isinstance(entry, Mapping):
        return entry
    payload = entry.payload if entry.stored_payload is None else entry.stored_payload
    return {"v": SCHEMA, "kind": entry.kind, "at": entry.at, "marker": entry.marker,
            "payload": payload, "prev": entry.prev}


def own_digest(entry: Any) -> str:
    """The digest of what a log entry says, whatever digest it names as its own; "" for text no
    digest can be taken of."""
    try:
        return entry_digest(_said(entry))
    except UnicodeError:
        return ""


def _same_words(root: str, blob: str, entry: Any) -> bool:
    """The file git calls ``blob`` says what ``entry`` says."""
    mine = own_digest(entry)
    if not mine:
        return False
    raw = canonical_json({**_said(entry), "digest": mine}) + b"\n"    # as ``log`` writes it
    algorithm = "sha1" if len(blob) == 40 else "sha256"
    if hashlib.new(algorithm, b"blob %d\0" % len(raw) + raw).hexdigest() == blob:
        return True     # the usual case, with no git run
    out = subprocess.run(["git", "-C", root, "cat-file", "blob", blob], capture_output=True,
                         check=False)
    try:
        there = json.loads(out.stdout.decode("utf-8"))      # as ``log`` reads an entry
    except ValueError:
        return False
    return isinstance(there, dict) and own_digest(there) == mine


def claims_owner(entry: Any) -> bool:
    """The entry says it is the owner's word: anything ``by: owner``, and an approval citing an
    answer or words of theirs. A rejection citing one only corrects the judge's reading, and
    gives nothing."""
    kind, payload = (entry.get("kind"), entry.get("payload")) if isinstance(entry, Mapping) \
        else (entry.kind, entry.payload)
    by = payload.get("by") if isinstance(payload, Mapping) else None
    return by == "owner" or (by in ("owner-answer", "owner-words", "agent-relayed")
                             and kind == "approval")


def judges(entry: Any) -> bool:
    """An approval iaso's judge gave, on the owner's answers or on the request alone: other copies
    count it once the remote's default branch holds it, so the merge and push check it (SR-710)."""
    kind, payload = (entry.get("kind"), entry.get("payload")) if isinstance(entry, Mapping) \
        else (entry.kind, entry.payload)
    return kind == "approval" and isinstance(payload, Mapping) \
        and payload.get("by") in ("auto-judge", "auto-model")


# What the owner or iaso's evaluator concluded and a merge then goes by. iaso leaves a receipt for
# each one it writes, so one without is not its own, or another machine's until it has landed.
PROVES = ("proof-verified", "proof-confirmed", "proof-sandbox-allowed")


def proves(entry: Any) -> bool:
    """An entry that settles a proof the merge would otherwise owe: the merge and push check it
    (SR-721)."""
    return (entry.get("kind") if isinstance(entry, Mapping) else entry.kind) in PROVES


def names_its_own(entry: Any) -> bool:
    """False for an entry naming another one's digest: that one's proof is not its own. A bare
    ``{"digest": ...}`` says nothing to compare."""
    if isinstance(entry, Mapping):
        return "payload" not in entry or entry.get("digest") == own_digest(entry)
    return entry.digest == own_digest(entry)


def recorded(root: Path | str, entry: Any) -> bool:
    """This machine's store itself holds the entry."""
    if not names_its_own(entry):
        return False
    target = _file(root, entry)
    return target is not None and target.is_file()


@functools.lru_cache(maxsize=8)
def _oldest(store: Path, _changed: int) -> str:
    times = [e.stat().st_mtime for e in os.scandir(store) if e.is_file()]
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(min(times))) if times else ""


def _began(root: Path | str) -> str:
    """When this machine began to keep proof here: the time of its store's oldest file, "" when
    it holds none."""
    store = IasoPaths(Path(root)).owner_store()
    return "" if store is None or not store.is_dir() else _oldest(store, store.stat().st_mtime_ns)


def is_old(root: Path | str, entry: Any) -> bool:
    """An approval in the owner's name dated before proof was kept here (the owner, 2026-12-26:
    without proof it counts for nothing and holds no push). The date is the entry's own claim, so
    it lets nothing through by itself: ``archive_old`` puts the entry where it never counts."""
    kind, at = (entry.get("kind"), entry.get("at")) if isinstance(entry, Mapping) \
        else (entry.kind, entry.at)
    return kind == "approval" and claims_owner(entry) and str(at or "") < _began(root)


def archive_old(core: Any) -> list[str]:
    """Archive the old approvals (``is_old``) of the default branch that have no proof; the
    changed paths. An archived entry counts only with this machine's proof, never through the
    remote, and one put back is held like any new one. Left alone, and so held at the push:
    what the default branch itself does not hold, and what someone else's commit brought, a
    colleague's real one with its proof on their machine. A remote whose default branch was
    never fetched may hold them all, unless it has none yet."""
    from iaso import log
    from iaso.boundary.premerge import _git, default_branch_of

    root = Path(core.root)
    main = default_branch_of(root)
    if (_git(root, "symbolic-ref", "--short", "-q", "HEAD") or "").strip() != main or any(
            (root / ".git" / name).exists() for name in log._IN_PROGRESS):
        return []
    tracked = _landed(str(root), (_git(root, "rev-parse", "HEAD") or "").strip())
    old = [e.name for e in core.log_read("events", ["approval"])
           if e.name in tracked and is_old(root, e) and not holds(root, e)]
    if not old or ((_git(root, "remote") or "").strip()
                   and _git(root, "rev-parse", "-q", "--verify",
                            f"refs/remotes/origin/{main}") is None
                   and _git(root, "ls-remote", "origin", f"refs/heads/{main}") != ""):
        return []
    brought: dict[str, set[str]] = {}       # entry -> who committed it, by the commits' authors
    author = ""
    for line in (_git(root, "log", "-c", "--no-renames", "--diff-filter=A", "--format=author %ae",
                      "--name-only", "HEAD", "--", ".iaso/log/approval") or "").splitlines():
        if line.startswith("author "):
            author = line.removeprefix("author ")
        elif line:
            brought.setdefault(line.removeprefix(".iaso/log/"), set()).add(author)
    me = (_git(root, "var", "GIT_AUTHOR_IDENT") or "").partition("<")[2].partition(">")[0]
    return log.archive(core.paths, [n for n in old if brought.get(n) == {me}])


def versions(entry: Any) -> set[tuple[str, str]]:
    """``(id, hash)`` of each record version an approval or a revocation names."""
    payload = entry.get("payload") if isinstance(entry, Mapping) else entry.payload
    items = payload.get("records") if isinstance(payload, Mapping) else None
    return {(str(r.get("id")), str(r.get("hash")))
            for r in (items if isinstance(items, list) else ()) if isinstance(r, Mapping)}


def taken_back(root: Path | str, entry: Mapping[str, Any],
               undos: Iterable[Mapping[str, Any]]) -> bool:
    """``undos`` took back every record version the approval ``entry`` names."""
    left = versions(entry)
    named = bool(left)
    for undo in undos:
        if str(undo.get("at")) >= str(entry.get("at")) and (
                not claims_owner(undo) or recorded(root, undo)):
            left -= versions(undo)
    return named and not left


def bring_back(core: Any) -> list[str]:
    """Give an archived approval this machine has the proof of its own file again; the paths
    written. Another machine of the owner's archived the copy it took in by hand, and dropped the
    original with it; once this one's is on the remote's default branch, it counts there too. One
    of replaced records only stays, as one archived with its undo does: the landing's compaction
    put it there, and would again."""
    from iaso import log
    from iaso.boundary.landing import named_records

    index, statuses = core.index(), core.status()
    folder = core.paths.log_kind_dir("approval")
    live = {e.digest for e in core.log_read("events", ["approval"]) if ":" not in e.name}
    undos = [raw for *_, line in log.segment_lines(core.paths, "events", {"revocation"})
             if (raw := log._parse_entry(line))]
    back = []
    for _kind, _part, _number, line in log.segment_lines(core.paths, "events", {"approval"}):
        raw = log._parse_entry(line)
        name = raw and log.migrated_name(raw)
        if name and raw["digest"] not in live and recorded(core.root, raw) and any(
                i in index and statuses[i].superseded_by is None
                for i in named_records(raw["payload"])) and not taken_back(
                core.root, raw, undos):
            log._write_new(core.paths, folder, line + b"\n", [name])
            live.add(raw["digest"])
            back.append((folder / name).relative_to(core.paths.root).as_posix())
    return back


def holds(root: Path | str, entry: Any) -> bool:
    """The entry is the owner's: the store holds it, or the remote's default branch does, with
    the same words. Three of iaso's own verdicts (``signing.SIGNED``) count too when a computer
    the owner registered signed them; never an approval, nor any entry in the owner's name."""
    return any(True for _ in counted(root, [entry]))


def counted(root: Path | str, entries: Iterable[Any]) -> Iterator[Any]:
    """Those of ``entries`` that ``holds``, asking git for the remote's commit once at most."""
    tip = None
    for entry in entries:
        if recorded(root, entry):
            yield entry
        elif names_its_own(entry):
            from iaso import signing

            name = getattr(entry, "name", "")
            tip = remote_tip(root) if tip is None else tip
            if on_remote(root, name, entry, tip) or (
                    getattr(entry, "kind", "") in signing.SIGNED
                    and signing.vouched(root, name, entry)):
                yield entry


def remote_tip(root: Path | str) -> str:
    """The commit of the remote's default branch as last fetched; "" with no remote."""
    from iaso.boundary.premerge import default_branch_of

    ref = f"refs/remotes/origin/{default_branch_of(Path(root))}"
    return subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "-q", ref],
                          capture_output=True, text=True, check=False).stdout.strip()


def on_remote(root: Path | str, name: str, entry: Any, tip: str | None = None) -> bool:
    """The remote's default branch holds the log entry file ``name`` with ``entry``'s words.
    ``tip``: its commit, where the caller asks about many entries at once."""
    if not name or ":" in name:
        return False
    tip = remote_tip(root) if tip is None else tip
    blob = _landed(str(root), tip).get(name) if tip else None
    return blob is not None and _same_words(str(root), blob, entry)
