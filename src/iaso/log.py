"""Append-only, hash-chained logs: one file per entry (spec 5.7, 12.4; SP6 6, SR-073, SR-074).

Every entry is its own file ``.iaso/log/<kind>/<stamp>-<suffix>.json`` holding the canonical
JSON of ``{v, kind, at, marker, payload, prev, digest}`` plus a newline. ``digest`` is the
sha256 of the canonical JSON of every other field; ``prev`` is the digest of the stream's
previous entry (null for the first). Two streams exist, as before: ``evidence`` for
``test-run`` and ``merge-evidence``, ``events`` for every other kind (``STREAM_OF_KIND``).

Two worktrees or branches that append create different files, so git never sees two changes
to one path and merges under ``.iaso/log/`` cannot conflict; a merge forks the chain, which
is accepted while every ``prev`` resolves. A modified entry, a deleted entry that a later
``prev`` names, and an unparsable file are reported.

During the transition readers also accept the legacy ``events.jsonl`` and ``evidence.jsonl``
lines, deduplicated by digest; ``migrate`` moves them into entry files without changing a
digest (SR-074).

The chain is tamper-evident, not tamper-proof: an agent can forge an entry before it is
committed. Every entry records the session marker in force.
"""

from __future__ import annotations

import base64
import contextlib
import functools
import heapq
import json
import os
import re
import sys
import time
import uuid
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from iaso.contracts import LogEntry, LogStream, MigrationReport
from iaso.legacy_settings import OLD_SETUP_KIND, read_old_payload
from iaso.normalize import canonical_json, scrub_paths, sha256_bytes
from iaso.paths import IasoPaths, is_checkout, state_dir

SCHEMA = 1
LOCK_STALE_S = 10.0
# report-616b17c3: a waiter outlasts any holder whose lock still counts as live, so a busy
# machine delays an append and never loses it; under a hook's time limit (timebox.until)
# it waits only the time left
LOCK_WAIT_S = LOCK_STALE_S + 2.0
# while the lock goes from writer to writer the log moves, so the wait starts again at each
# change: on a slow disk the others' entries alone outlast it. In all it never waits longer:
LOCK_LIMIT_S = 120.0
APPEND_BATCH_SIZE = 32  # bound each lock hold; every entry remains its own immutable file
PACK_VERSION = 1
# A cold read takes the entry files the pack cache misses from git's object store in one
# process once there are this many: one git process costs about as much as this many first
# opens of freshly written files (SR-073; _read_uncached).
GIT_BATCH_MIN = 16
GIT_BATCH_TIMEOUT_S = 10.0
SIBLING_MAX = 16  # other worktrees whose pack caches a cold read may consult
CHAIN_CHUNK = 512  # a cold chain index reads its misses this many at a time (bounded memory)
STREAMS: tuple[LogStream, ...] = ("events", "evidence")
STREAM_OF_KIND: dict[str, LogStream] = {"test-run": "evidence", "merge-evidence": "evidence"}

# SR-321: the kinds another clone needs are committed; the rest are written where they were
# but ignored by git (.gitignore lists exactly LOCAL_KINDS). A kind in neither set is a failing
# test (tests/logs/test_kinds.py).
SHARED_KINDS = frozenset({
    "approval", "config", "calibration",
    "judgment",
    "revocation", "escalation-declined", "renumber", "import", "claims-ingest",
    "conflict-resolution", "waiver",
    "merge-override",     # the owner's bypass of a held merge is never silent (premerge)
    "rejection",          # DEC-598: the owner's "no", with only the digests of their words
    "proof-confirmed",    # DEC-116: the owner's yes to a proof (the outcome, not their words)
    "proof-verified", "proof-not-verified", "proof-overruled",  # SR-397: outcomes only
    "example-settled",    # SR-727: a yes of the owner that was used (no words of theirs)
    "proof-unchecked",    # SR-472: could not check, so a guided check may be offered
    # SR-341: a sandbox limit shown real, and the owner's yes to landing it unseen
    "proof-limit-confirmed", "proof-sandbox-allowed",
    "test-change-verdict",   # SR-207: a judge's reading of a test edit that hid a regression
    "question-pushback", "question-ruling",   # SR-362: past send-backs (the step is gone)
    "intent-closed",      # SR-506: the merge into main reads which branches a loop closed
})
# DEC-116 (owner, 2026-11-01): nothing the owner writes goes into the tracked log. Their words
# stay on the machine that heard them: the entries are LOCAL kinds, and a reader finds the ones
# another checkout of the repository logged through git's common directory (``other_checkouts``).
OWNER_WORDS_KINDS = frozenset({
    "prompt",             # the owner's messages themselves (their digests the records quote)
    "pre-intent",         # iaso's first reading of a message, kept verbatim
    "question-answer",    # the owner's answer to a question of iaso's
    "answer-bound",       # SR-362: an answer given before its rewording, pointed at its keys
    "reply-context",      # SR-468: an unclear reply tied to a record, for the judge to read
    "room-comment",       # SR-633: the owner's comment on a part of the loop's design page
    "premise",            # the messages a record's judgment read (committed before DEC-116)
    "owner-words",        # DEC-116: the text split out of a shared entry, joined by digest
})
# DEC-116, DEC-232: these kinds stay shared (another clone needs the outcome), but the text the
# owner typed in them is not committed: the entry keeps ``<field>_digest`` and a local
# ``owner-words`` entry holds the text; readers join them (``iaso.words.joined``).
OWNER_TEXT_FIELDS: dict[str, tuple[str, ...]] = {
    "approval": ("quote", "message", "evidence", "note", "reason"),
    "revocation": ("quote", "message", "evidence", "note", "reason"),
    "conflict-resolution": ("quote",),   # its ``prompt`` is a digest, not words
    "waiver": ("reason",),
    "escalation-declined": ("quote",),   # the relayed decline; the owner's own has none
    "config": ("quote",),                # the typed /iaso auto-approve command
    "rejection": ("quote",),             # the owner's words the reader took as the "no"
}
# report-0078885f: the same for text held inside each item of an entry's ``records``: the
# premise a rejection pins is the owner's messages and answers the judge read.
OWNER_TEXT_RECORD_FIELDS: dict[str, tuple[str, ...]] = {
    "rejection": ("premise",),
}
# SR-376: telemetry. The live entry files are ignored by git (the records folder's .gitignore);
# the landing moves those of replaced or retired records into the kind's tracked segment.
TELEMETRY_KINDS = frozenset({"judgment"})
# Nearly every entry of a log in use, and almost no reader wants them ("offer" has none left,
# SR-403): ``Core.events`` leaves them out, a caller names them (``Core.events_of``).
BULK_KINDS = TELEMETRY_KINDS | {"offer"}
LOCAL_KINDS = frozenset({
    "verdict", "trial", "card-press", "card-settled", "card-withdrawn", "gate", "read-entry",
    "job-note", "triage", "merge-evidence", "repin", "relink", "unlink", "eval-run", "judge-setup",
    "intent-gate", "intent-done", "card-unsettled", "answer-unbound",
    "question-withdrawn", "answer-read",
    "test-run",         # SR-536: written to the store in git's common folder (paths.test_run_store)
    "link-refresh",     # SR-703, DEC-1214: a moved link whose refresh did not go through
    "loop-setup",       # SR-716: the owner's change of a running loop, on its page
    "study-choice",     # the owner's press on a study idea; the studies stay on the machine too
    # DEC-605, DEC-607: machine-local; a debug case's review, a mod's and the browser's hello
    "selfdebug-review", "selfdebug-guard", "mod-hello", "browser-hello",
    OLD_SETUP_KIND,   # old setup entries still on disk stay ignored by git
}) | OWNER_WORDS_KINDS

_KIND_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*\Z")
_NAME_RE = re.compile(r"^([0-9]{8}T[0-9]{6})\.([0-9]{6})Z-([0-9a-f]{8})\.json\Z")
_AT_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})Z$")
_MIGRATED_MICROS = "000000"
# SR-287: a kind's archive segment, one canonical entry per line, appended by the landing's
# compaction. Hooks and session start read live entry files only (``LIVE_ONLY``, set by the
# hook runner), and so do brief, status and show (``LIVE_COMMANDS``, SR-376); every other reader
# (validate, explain, calibration, judge jobs) reads through.
SEGMENT = "archive.jsonl"
# report-cffe5cf9: a segment is a row of parts, ``archive.jsonl`` then ``archive-0002.jsonl``,
# ``archive-0003.jsonl`` ...; the compaction appends to the last one and starts the next
# before a part would pass ``SEGMENT_CAP`` bytes, so no committed file grows without bound (a
# git host warns above 50 MB and refuses a file above 100 MB). A part past the cap already
# is left as it is and never written again.
SEGMENT_CAP = 40 * 1024 * 1024
_PART_RE = re.compile(r"^archive(?:-([0-9]{4,}))?\.jsonl\Z")
LIVE_ONLY = False
# SR-376: the commands that answer from the live entries alone (under 3 seconds); an archive
# segment is read only to validate the chain or judge a record.
LIVE_COMMANDS = frozenset({"brief", "status", "show"})


@contextlib.contextmanager
def live_only(on: bool = True) -> Iterator[None]:
    """Readers inside this block open no archive segment (``on``), then the switch is put
    back as it was."""
    global LIVE_ONLY
    was = LIVE_ONLY
    LIVE_ONLY = LIVE_ONLY or on
    try:
        yield
    finally:
        LIVE_ONLY = was


class LogLockTimeout(RuntimeError):
    pass


class LogEntryDiffers(OSError):
    """A carried entry's name is held in the main checkout with other content."""


class LogError(RuntimeError):
    """An entry the log refuses to write (the reason is a plain sentence)."""


# approvals written from the owner's words or a judge's verdict come from the worker (SR-210)
WORKER_ONLY_BY = frozenset({"owner-words", "auto-model", "auto-judge"})
# entry kinds only the worker writes; a judge verdict can carry a set approval from the
# request text (owner, 2026-12-12), so only the judge job's worker writes one
WORKER_ONLY_KINDS = frozenset({"pre-intent", "verdict"})


def worker_token_problem(root: Path | str, session: str | None, by: str) -> str | None:
    """Why a ``by`` value (or a worker-only entry kind) may not be written here, or None.
    Those need ``IASO_WORKER`` equal to the ``token`` of the session's ``worker.lock``
    (tamper-evident, not tamper-proof). Other ``by`` values are not checked."""
    if by not in WORKER_ONLY_BY | WORKER_ONLY_KINDS:
        return None
    what = f"a {by} entry" if by in WORKER_ONLY_KINDS else f"a {by} approval"
    token = os.environ.get("IASO_WORKER")
    if not token:
        return f"{what} is written by the worker only (no worker token)"
    base = state_dir(Path(root)) / "session"
    locks = [base / session / "worker.lock"] if session else sorted(base.glob("*/worker.lock"))
    for lock in locks:
        try:
            held = json.loads(lock.read_text(encoding="utf-8")).get("token")
        except (OSError, ValueError, AttributeError):
            continue
        if held and held == token:
            return None
    return f"{what} is written by the worker only (the token does not match)"


def current_marker() -> str:
    return os.environ.get("IASO_AGENT_SESSION") or "none"


def entry_digest(entry: Mapping[str, Any]) -> str:
    return sha256_bytes(canonical_json({k: v for k, v in entry.items() if k != "digest"}))


def stream_of(kind: str) -> LogStream:
    """The stream a kind belongs to: ``evidence`` for test runs and merge evidence."""
    return STREAM_OF_KIND.get(kind, "events")


# --------------------------------------------------------------------------- names


def parse_name(file_name: str) -> tuple[str, str, str] | None:
    """``(stamp seconds, microseconds, suffix)`` of an entry file name, else None."""
    match = _NAME_RE.match(file_name)
    return (match.group(1), match.group(2), match.group(3)) if match else None


def is_migrated_name(file_name: str) -> bool:
    parsed = parse_name(file_name)
    return parsed is not None and parsed[1] == _MIGRATED_MICROS


def migrated_name(raw: Mapping[str, Any]) -> str | None:
    """The file name a legacy line migrates to: its own ``at`` with ``.000000`` and characters
    8 to 15 of its digest's hex, so one line always gets one name. None if ``at`` or the
    digest does not have the expected shape."""
    match = _AT_RE.match(str(raw.get("at", "")))
    digest = str(raw.get("digest", ""))
    hexpart = digest.split(":", 1)[-1]
    if match is None or len(hexpart) < 16 or not re.fullmatch(r"[0-9a-f]+", hexpart):
        return None
    y, mo, d, h, mi, s = match.groups()
    return f"{y}{mo}{d}T{h}{mi}{s}.{_MIGRATED_MICROS}Z-{hexpart[8:16]}.json"


def _new_name(now: float) -> str:
    micros = int(round((now % 1) * 1_000_000)) % 1_000_000 or 1  # .000000 marks a migration
    stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime(now))
    return f"{stamp}.{micros:06d}Z-{uuid.uuid4().hex[:8]}.json"


def is_segment(file_name: str) -> bool:
    """``file_name`` is a part of a kind's archive segment."""
    return _PART_RE.match(file_name) is not None


def _part_number(file_name: str) -> int:
    match = _PART_RE.match(file_name)
    return int(match.group(1) or 1) if match else 0


def segment_parts(directory: Path | str) -> list[Path]:
    """The parts of the archive segment in a kind's folder, oldest first."""
    try:
        names = [n for n in os.listdir(directory) if is_segment(n)]
    except OSError:
        return []
    return [Path(directory) / n for n in sorted(names, key=lambda n: (_part_number(n), n))
            if (Path(directory) / n).is_file()]


def segment_digests(directory: Path | str) -> set[str]:
    """The digests of the entries a kind's archive segment keeps, over all its parts."""
    out: set[str] = set()
    for part in segment_parts(directory):
        try:
            out |= _digests_in(part.read_bytes())
        except OSError:
            continue
    return out


def _digests_in(data: bytes) -> set[str]:
    out: set[str] = set()
    for line in data.splitlines():
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except ValueError:
            continue
        if isinstance(raw, dict) and isinstance(raw.get("digest"), str):
            out.add(raw["digest"])
    return out


def kept_digests(root: Path | str, kind: str) -> set[str]:
    """``segment_digests`` of ``kind``, with the segments git has staged: a work copy keeps no
    log files on disk (SR-400), so an archived entry read there as lost (report-fb25649a)."""
    import subprocess

    def git(*args: str) -> bytes:
        return subprocess.run(["git", *args], cwd=root, capture_output=True).stdout

    folder = state_dir(Path(root)) / "log" / kind
    out = segment_digests(folder)
    listed = git("ls-files", "-z", "--", str(folder)).decode("utf-8", "replace")
    for name in filter(None, listed.split("\0")):
        if is_segment(name.rsplit("/", 1)[-1]):
            out |= _digests_in(git("show", f":./{name}"))
    return out


def _segment_ref(rest: str) -> tuple[str, int] | None:
    """``(part, line number)`` of an archived entry's name after its folder
    (``archive.jsonl:7``), or None for any other name."""
    part, sep, number = rest.rpartition(":")
    if sep and number.isdigit() and is_segment(part):
        return part, int(number)
    return None


def _sort_name(name: str) -> tuple[str, str]:
    """``kind/file`` sorts by the file name (its stamp) first."""
    kind, _, file_name = name.partition("/")
    return file_name, kind


# --------------------------------------------------------------------------- lock


def _holder_dead(path: Path) -> bool:
    """The lock file names a pid that no longer runs (a crashed or killed hook)."""
    if os.name == "nt":     # no cheap probe, and a waiter's read keeps the holder from deleting it
        return False
    try:
        pid = int(path.read_text(encoding="utf-8").split()[0])  # "<pid> <token>"
    except (OSError, ValueError, IndexError):
        return False
    if pid <= 0 or pid == os.getpid():
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    return False


class _Lock:
    """The per-worktree log lock (``.iaso/cache/log.lock``); nothing spans worktrees."""

    def __init__(self, paths: IasoPaths, *, path: Path | None = None) -> None:
        self.path = path if path is not None else paths.lock
        self.mark = f"{os.getpid()} {uuid.uuid4().hex}"

    def __enter__(self) -> _Lock:
        from iaso import timebox

        self.path.parent.mkdir(parents=True, exist_ok=True)
        limit = time.monotonic() + (timebox.cap(LOCK_LIMIT_S) or LOCK_LIMIT_S)
        deadline, holder = limit, None
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, self.mark.encode())
                os.close(fd)
                return self
            except FileExistsError:
                try:
                    held = self.path.stat()
                    if time.time() - held.st_mtime > LOCK_STALE_S or _holder_dead(self.path):
                        os.remove(self.path)
                        continue
                    if holder != (holder := (held.st_ino, held.st_mtime_ns)):
                        deadline = min(limit, time.monotonic() + LOCK_WAIT_S)
                except OSError:
                    continue
                if time.monotonic() > deadline:
                    raise LogLockTimeout(f"log lock busy: {self.path}") from None
                time.sleep(0.005)
            except PermissionError:  # Windows: the file is being deleted by another holder
                if time.monotonic() > deadline:
                    raise LogLockTimeout(f"log lock busy: {self.path}") from None
                time.sleep(0.005)

    def __exit__(self, *exc: object) -> None:
        # a holder slower than LOCK_STALE_S lost the lock to a waiter: never remove the waiter's
        for _ in range(200):
            try:
                if self.path.read_text(encoding="utf-8") == self.mark:
                    os.remove(self.path)
                return
            except PermissionError:     # Windows: another process has the file open just now
                time.sleep(0.005)
            except OSError:
                return


# --------------------------------------------------------------------------- small files


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_json_atomic(path: Path, data: Any) -> None:
    """Best effort: a cache that cannot be written is rebuilt next time."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
        tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
        try:
            os.replace(tmp, path)
        except OSError:
            try:
                os.remove(tmp)
            except OSError:
                pass
    except OSError:
        pass


def _write_new(paths: IasoPaths, directory: Path, data: bytes,
               names: Iterable[str]) -> str:
    """Write ``data`` under the first of ``names`` that does not exist: a temporary file in
    the gitignored cache, then ``os.link`` to the final name (fails if it exists: no
    replace), fsync. Returns the name written; FileExistsError when every name exists."""
    directory.mkdir(parents=True, exist_ok=True)
    paths.cache.mkdir(parents=True, exist_ok=True)
    tmp = paths.cache / f".log-{uuid.uuid4().hex}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0))
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    try:
        for name in names:
            target = directory / name
            try:
                os.link(tmp, target)
                return name
            except FileExistsError:
                continue
            except OSError:
                # no hard links on this filesystem: an exclusive create is no-replace too
                try:
                    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                                 | getattr(os, "O_BINARY", 0))
                except FileExistsError:
                    continue
                try:
                    os.write(fd, data)
                    os.fsync(fd)
                except OSError:
                    os.close(fd)
                    os.remove(target)  # a cut-off entry (disk full) would read as a different one
                    raise
                os.close(fd)
                return name
        raise FileExistsError(f"no free entry name in {directory}")
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


# --------------------------------------------------------------------------- scanning


def _left_out(paths: IasoPaths) -> Path | None:
    """The committed entries a work copy leaves out of its log folder (SR-400), approvals among
    them, taken from git's index into the copy's own cache; None where git leaves none out.
    Without them every confirmed record read as proposed there, to the judge too. The index is
    looked at again only when it changed. Telemetry and retired kinds stay out: they are all
    but a few MB of the log, and no reader needs them."""
    from iaso.boundary.landing import RETIRED

    git = paths.root / ".git"
    try:
        if git.is_file():
            git = paths.root / git.read_text(encoding="utf-8").split(":", 1)[1].strip()
        if not (git / "info" / "sparse-checkout").is_file():
            return None
        index = (git / "index").stat()
        log_rel = paths.log_dir.relative_to(paths.root).as_posix()
        cache_rel = paths.cache.relative_to(paths.root).as_posix() + "/committed-log/"
    except (OSError, IndexError, ValueError):
        return None
    folder = paths.root / cache_rel / log_rel
    marker = paths.cache / "committed-log.json"
    held = _read_json(marker)
    held = held if isinstance(held, dict) and folder.is_dir() else {}
    stamp = [index.st_mtime_ns, index.st_size]
    if held.get("index") == stamp:
        return folder
    import subprocess

    from iaso import gitrun

    def run(*args: str, names: str = "") -> str:
        return gitrun.run(["git", *args], cwd=paths.root, input=names.encode(), check=True,
                          capture_output=True, timeout=GIT_BATCH_TIMEOUT_S).stdout.decode()

    had, files = held.get("files") or {}, {}
    try:
        for row in run("ls-files", "-t", "-s", "-z", "--", log_rel).split("\0"):
            head, _, name = row.partition("\t")
            kind = name.removeprefix(log_rel + "/").partition("/")[0]
            if head.startswith("S ") and kind not in TELEMETRY_KINDS | RETIRED:
                files[name] = head.split()[2]       # an archive segment grows: its blob tells
        fresh = [n for n, blob in files.items() if had.get(n) != blob]
        if fresh:
            run("checkout-index", "--ignore-skip-worktree-bits", "-f", "-z", "--stdin",
                f"--prefix={cache_rel}", names="\0".join(fresh))
    except (OSError, ValueError, subprocess.SubprocessError):
        return folder if held else None
    for name in had.keys() - files.keys():      # another branch's, or now on disk itself
        (paths.root / cache_rel / name).unlink(missing_ok=True)
    _write_json_atomic(marker, {"index": stamp, "files": files})
    return folder


def _entry_path(paths: IasoPaths, name: str) -> str:
    """The file of the entry or archive part ``kind/file``, taken from git when left out here."""
    path = paths.log_entry(name)
    if not path.is_file() and (left := _left_out(paths)) is not None:
        path = left / name
    return str(path)


def _kind_dirs(paths: IasoPaths, stream: LogStream) -> list[tuple[str, str]]:
    """``(kind, directory path)`` of every kind directory of ``stream``; a kind has a second
    one where git leaves its committed entries out of the checkout (``_left_out``)."""
    out: set[tuple[str, str]] = set()
    for folder in filter(None, (paths.log_dir, _left_out(paths))):
        try:
            with os.scandir(folder) as it:
                out |= {(item.name, item.path) for item in it
                        if item.is_dir(follow_symlinks=False) and _KIND_RE.match(item.name)
                        and stream_of(item.name) == stream}
        except OSError:
            pass
    if stream_of("test-run") == stream and paths.log_kind_dir("test-run").is_dir():
        out = {(kind, path) for kind, path in out if kind != "test-run"}
        out.add(("test-run", str(paths.log_kind_dir("test-run"))))   # SR-536: the shared store
    return sorted(out)


def _entry_files(directory: str) -> Iterator[os.DirEntry[str]]:
    from iaso.signing import SUFFIX

    try:
        with os.scandir(directory) as it:
            for item in it:
                # a signature beside its entry is none; git shows a link, not its entry
                if not item.name.endswith(SUFFIX) and item.is_file(follow_symlinks=False):
                    yield item
    except OSError:
        return


class _Scan:
    """One listing of a stream's entry files through its pack cache."""

    __slots__ = ("files", "fresh", "changed", "order", "segments")

    def __init__(self, files: dict[str, dict[str, Any]], fresh: dict[str, Any],
                 changed: bool, order: list[str] | None, segments: list[str]) -> None:
        self.files = files          # kind/file -> parsed entry (parsable files only)
        self.fresh = fresh          # the pack's file table for this listing
        self.changed = changed      # the table differs from the cached one
        self.order = order          # the cached read order, valid while nothing changed
        self.segments = segments    # the kinds with an archive segment (SR-287)


def _load_files(paths: IasoPaths, stream: LogStream) -> dict[str, dict[str, Any]]:
    """Every parsable entry file of ``stream``, keyed ``kind/file``."""
    scan = _scan(paths, stream)
    if scan.changed:
        _write_pack(paths, stream, scan.fresh, None)
    return scan.files


def _write_pack(paths: IasoPaths, stream: LogStream, fresh: dict[str, Any],
                order: list[str] | None) -> None:
    pack: dict[str, Any] = {"v": PACK_VERSION, "files": fresh}
    if order is not None:
        pack["order"] = order
    _write_json_atomic(paths.log_pack(stream), pack)


def _scan(paths: IasoPaths, stream: LogStream) -> _Scan:
    """Every entry file of ``stream`` through the pack cache: a file whose size and mtime
    are unchanged is not read again; a vanished name is dropped."""
    return _scan_dirs(paths, stream, _kind_dirs(paths, stream), IasoPaths.log_pack, stream)


def _scan_kind(paths: IasoPaths, stream: LogStream, kind: str) -> _Scan:
    """The entry files of one kind through that kind's own pack cache: the stream's pack
    (every kind, parsed) is neither read nor written, so a reader of a few kinds holds
    those kinds only."""
    scan = _scan_dirs(paths, stream, [d for d in _kind_dirs(paths, stream) if d[0] == kind],
                      IasoPaths.log_kind_pack, kind)
    if scan.changed:
        _write_json_atomic(paths.log_kind_pack(kind), {"v": PACK_VERSION, "files": scan.fresh})
    return scan


def _scan_dirs(paths: IasoPaths, stream: LogStream, dirs: list[tuple[str, str]],
               pack_of: Callable[[IasoPaths, str], Path], pack_key: str) -> _Scan:
    """The entry files of ``dirs`` through the pack cache ``pack_of(paths, pack_key)``."""
    pack = _read_json(pack_of(paths, pack_key))
    cached: dict[str, Any] = {}
    order: list[str] | None = None
    if isinstance(pack, dict) and pack.get("v") == PACK_VERSION \
            and isinstance(pack.get("files"), dict):
        cached = pack["files"]
        if isinstance(pack.get("order"), list):
            order = pack["order"]
    fresh: dict[str, Any] = {}
    out: dict[str, dict[str, Any]] = {}
    misses: list[tuple[str, str, int]] = []
    segments: list[str] = []
    for kind, directory in dirs:
        prefix = kind + "/"
        for item in _entry_files(directory):
            if is_segment(item.name):
                if kind not in segments:
                    segments.append(kind)
                continue
            name = prefix + item.name
            try:
                st = item.stat()  # free on Windows: it comes with the directory listing
            except OSError:
                continue
            size, mtime = st.st_size, st.st_mtime_ns
            hit = cached.get(name)
            if type(hit) is list and len(hit) == 3 and hit[0] == size and hit[1] == mtime:
                fresh[name] = hit  # immutable entry, unchanged on disk: never read again
                if hit[2] is not None:
                    out[name] = hit[2]
            elif parse_name(item.name) is not None:
                fresh[name] = [size, mtime, None]
                misses.append((name, item.path, size))
    if misses:  # read in one place, git's object store first (_read_uncached)
        for name, raw in _read_uncached(paths, stream, misses, pack_of, pack_key).items():
            fresh[name][2] = raw
            if raw is not None:
                out[name] = raw
    changed = bool(misses) or len(fresh) != len(cached)
    return _Scan(out, fresh, changed, None if changed else order, segments)


def _parse_entry(data: bytes) -> dict[str, Any] | None:
    try:
        # UTF-8 as ``append`` writes it: bytes would let json read UTF-16 or a byte-order mark,
        # which git's text search (the owner checks) does not see
        raw = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    return raw if isinstance(raw, dict) else None


def _read_uncached(paths: IasoPaths, stream: LogStream,
                   misses: list[tuple[str, str, int]],
                   pack_of: Callable[[IasoPaths, str], Path] = IasoPaths.log_pack,
                   pack_key: str | None = None) -> dict[str, dict[str, Any] | None]:
    """The parsed content of the entry files the pack cache does not hold (``kind/file``,
    path, size on disk): the one place a reader reads an entry file.

    Guarantee (SR-073, the hook ceiling): a read in a worktree whose entry files git has just
    written (a ``git worktree add``, a ``git clone``, a merge, pull or checkout that brought
    many entries, a deleted or outdated pack cache) does not open those files one by one.
    The first open of a freshly written file pays the operating system's on-access scan
    (about 7 ms per file on Windows with Defender): seconds for a few hundred entries, more
    than a hook may spend. From ``GIT_BATCH_MIN`` misses on, an entry is taken, in order:

    1. from the pack cache of another worktree of the repository (entries are immutable and
       a name is unique, so the same name with the same size is the same entry; read-only,
       found through git's files, no process);
    2. from git's object store, in ONE ``git cat-file --batch`` by index path, when the
       blob's size matches the file on disk (with or without CRLF conversion);
    3. from the file itself (untracked new entries, a size mismatch, no git).

    An entry edited in place to the same size reads as the other copy; ``verify_chain``
    reads the files themselves and reports the edit."""
    out: dict[str, dict[str, Any] | None] = {}
    if len(misses) >= GIT_BATCH_MIN:
        out.update(_read_from_siblings(paths, misses, pack_of, pack_key or stream))
        rest = [miss for miss in misses if miss[0] not in out]
        if len(rest) >= GIT_BATCH_MIN:
            out.update(_read_from_git(paths, rest))
    for name, path, _size in misses:
        if name not in out:
            try:
                out[name] = _parse_entry(_read_file(path))
            except OSError:
                out[name] = None
    return out


def sibling_roots(paths: IasoPaths) -> list[Path]:
    """The iaso roots of all the repository's other worktrees, read from git's own files (the
    ``.git`` file or directory, ``commondir``, ``worktrees/*/gitdir``); no process."""
    try:
        root = paths.root.resolve()
    except OSError:
        return []
    top = next((d for d in (root, *root.parents) if is_checkout(d)), None)
    if top is None:
        return []
    dotgit = top / ".git"
    try:
        if dotgit.is_file():
            text = dotgit.read_text(encoding="utf-8").strip()
            if not text.startswith("gitdir:"):
                return []
            gitdir = Path(text[len("gitdir:"):].strip())
            gitdir = gitdir if gitdir.is_absolute() else top / gitdir
            try:
                common = gitdir / (gitdir / "commondir").read_text(encoding="utf-8").strip()
            except OSError:
                common = gitdir
        else:
            common = dotgit
        common = common.resolve()
    except OSError:
        return []
    tops: list[Path] = [common.parent] if common.name == ".git" else []
    try:
        with os.scandir(common / "worktrees") as it:
            for item in it:
                try:
                    pointer = Path(item.path, "gitdir").read_text(encoding="utf-8").strip()
                except OSError:
                    continue
                tops.append(Path(pointer).parent)
    except OSError:
        pass
    rel = root.relative_to(top)
    own = os.path.normcase(str(top))
    return [t / rel for t in tops if os.path.normcase(str(t)) != own]


def _worktree_roots(paths: IasoPaths) -> list[Path]:
    """``sibling_roots`` up to ``SIBLING_MAX``, those that logged the owner's words last first:
    whose caches and decisions a read may consult."""
    still = _still.get()

    def last_words(root: Path) -> int:
        if still is not None and root in still:
            return still[root]
        times = [0]
        folder = state_dir(root) / "log"
        for kind in OWNER_WORDS_KINDS:
            try:
                times.append((folder / kind).stat().st_mtime_ns)
            except OSError:
                continue
        if still is not None:
            still[root] = max(times)
        return max(times)

    return sorted(sibling_roots(paths), key=last_words, reverse=True)[:SIBLING_MAX]


_shared: ContextVar[dict[str, LogEntry | None] | None] = ContextVar("iaso_shared", default=None)


# What ``still_reads`` keeps: a checkout's last time of words, a kind folder's entries.
_still: ContextVar[dict[Path, Any] | None] = ContextVar("iaso_still", default=None)


@contextlib.contextmanager
def still_reads() -> Iterator[None]:
    """``shared_reads``, for a block that logs nothing: what the other checkouts hold is also
    listed once, as of the first look, however many checkouts ask."""
    token = _still.set({})
    try:
        with shared_reads():
            yield
    finally:
        _still.reset(token)


@contextlib.contextmanager
def shared_reads() -> Iterator[None]:
    """Inside, ``other_checkouts`` reads each entry file once however many checkouts ask: a
    pass over N checkouts read every other one's words N times, minutes on a loaded machine
    (case hook-question-answer-e98405d1). Entry files never change; the reads go at the end
    of the outermost block."""
    held = _shared.get()
    token = _shared.set({} if held is None else held)
    try:
        yield
    finally:
        _shared.reset(token)


def _words_entry(path: str, name: str, packed: Any = None,
                 sound: bool = False) -> LogEntry | None:
    """One entry file of another checkout (``name``: kind/file; ``packed``: what its own pack
    cache holds of it, ``sound`` when that pack was checked before); None when unreadable or
    not matching its digest."""
    held = _shared.get()
    if held is not None and path in held:
        return held[path]
    try:
        raw = packed if isinstance(packed, dict) else _parse_entry(_read_file(path))
    except OSError:
        return None
    entry = _to_entry("events", raw, -1, name) \
        if raw is not None and (sound or raw.get("digest") == entry_digest(raw)) else None
    if held is not None and entry is not None:   # one caught half-written is read again
        held[path] = entry
    return entry


def _folder_words(other: Path, kind: str, sound: dict[str, str]) -> list[LogEntry]:
    """The readable entries of one kind folder of another checkout, by name: a file unchanged
    since that checkout packed it is not opened (thousands of them, on every read). ``sound``:
    by folder, the hash of the pack whose entries all matched their digests; any change to the
    pack has them checked again."""
    folder = state_dir(other) / "log" / kind
    still = _still.get()
    if still is not None and folder in still:
        return still[folder]
    names = {}
    for item in _entry_files(str(folder)):
        if not item.name.endswith(".json"):
            continue
        with contextlib.suppress(OSError):
            stat = item.stat()
            names[f"{kind}/{item.name}"] = [stat.st_size, stat.st_mtime_ns], item.path
    held = _shared.get() or {}
    pack, key = None, ""
    if any(path not in held for _, path in names.values()):
        with contextlib.suppress(OSError, ValueError):
            data = IasoPaths(other).log_kind_pack(kind).read_bytes()
            pack, key = json.loads(data), sha256_bytes(data)
    known = bool(key) and sound.get(str(folder)) == key
    files = pack.get("files") if isinstance(pack, dict) and pack.get("v") == PACK_VERSION else None
    entries = []
    for name, (stat, path) in sorted(names.items()):
        hit = files.get(name) if isinstance(files, dict) else None
        same = type(hit) is list and len(hit) == 3 and hit[:2] == stat
        entry = _words_entry(path, name, hit[2] if same else None, known and same)
        if entry is not None:
            entries.append(entry)
        elif same:
            key = ""
    if key:
        sound[str(folder)] = key
    if still is not None and len(entries) == len(names):   # one half-written is read again
        still[folder] = entries
    return entries


def other_checkouts(paths: IasoPaths, kinds: Collection[str] | None = None) -> list[LogEntry]:
    """The owner's-words entries (``OWNER_WORDS_KINDS``) the repository's other checkouts
    logged: read-only, from their entry files, found through git's own files (DEC-116). They
    are local, so a worktree does not have the main checkout's; an entry a checkout has itself
    is not repeated (by digest). Every checkout is read, not ``SIBLING_MAX`` of them: an approval
    whose answer lies in one left out counts for nothing (SR-710)."""
    out: list[LogEntry] = []
    seen: set[str] = set()
    cache = paths.cache / "log-words-sound.json"
    noted = _read_json(cache)
    sound = dict(noted) if isinstance(noted, dict) else {}
    for other in sibling_roots(paths):
        for kind in sorted(OWNER_WORDS_KINDS):
            if kinds is not None and kind not in kinds:
                continue
            for entry in _folder_words(other, kind, sound):
                if entry.digest in seen:
                    continue
                seen.add(entry.digest)
                out.append(entry)
    if sound != noted and sound:
        _write_json_atomic(cache, {f: key for f, key in sound.items() if os.path.isdir(f)})
    return out


def watched(paths: IasoPaths) -> list[str]:
    """Every folder whose time moves when a read of the events would find something new: this
    checkout's kinds, the owner's words of every other checkout, and the lists of both; and the
    remote's branches as last fetched, whose default one vouches for an approval (SR-710)."""
    from iaso.levels import _git_dir

    git = _git_dir(paths.root, common=True)
    out = [str(paths.log_dir),
           *([str(git / "worktrees"), str(git / "refs/remotes/origin")] if git else []),
           *(path for _, path in _kind_dirs(paths, "events"))]
    for other in sibling_roots(paths):
        folder = os.path.join(state_dir(other), "log")
        out.append(folder)      # moves when a first entry of a kind makes its folder
        with contextlib.suppress(OSError):
            out += [os.path.join(folder, k) for k in os.listdir(folder) if k in OWNER_WORDS_KINDS]
    return out


def signs(folders: Iterable[str]) -> list[int]:
    """When each folder last got a file (0: not there). An entry's file is never changed, so
    its folder is enough to see another process's new one."""
    def moved(folder: str) -> int:
        try:
            return os.stat(folder).st_mtime_ns
        except OSError:
            return 0

    return [moved(folder) for folder in folders]


def waivers_of_other_checkouts(paths: IasoPaths) -> list[LogEntry]:
    """The ``waiver`` entries the repository's other checkouts logged, read-only
    (report-bfc940e8): the owner waives a branch's full run in its worktree, and the merge is
    checked in the main checkout, whose own log never holds that entry before the landing."""
    return kinds_of_other_checkouts(paths, ("waiver",))


def kinds_of_other_checkouts(paths: IasoPaths, kinds: Collection[str],
                             since: str = "") -> list[LogEntry]:
    """The entries of ``kinds`` the repository's other checkouts logged, read-only. A merge is
    checked in the main checkout, whose own log never holds what a branch's worktree logged
    before the landing: a waiver (report-bfc940e8), an evaluator's verdict on the branch.
    ``since`` (YYYYMMDD): only the entries written from that day on."""
    out: list[LogEntry] = []
    for other in sibling_roots(paths):   # every one, as the full runs: not capped
        for kind in sorted(kinds):
            folder = IasoPaths(other).log_kind_dir(kind)
            try:
                names = sorted(n for n in os.listdir(folder)
                               if n.endswith(".json") and n >= since)
            except OSError:
                continue
            for name in names:
                try:
                    raw = _parse_entry(_read_file(str(folder / name)))
                except OSError:
                    continue
                if raw is not None and raw.get("digest") == entry_digest(raw):
                    out.append(_to_entry("events", raw, -1, f"{kind}/{name}"))
    return out


def _read_from_siblings(paths: IasoPaths, misses: list[tuple[str, str, int]],
                        pack_of: Callable[[IasoPaths, str], Path],
                        pack_key: str) -> dict[str, dict[str, Any]]:
    """The misses another worktree's pack cache (the one this scan reads: the stream's, or
    one kind's) holds with the same size on disk."""
    out: dict[str, dict[str, Any]] = {}
    for other in _worktree_roots(paths):
        pack = _read_json(pack_of(IasoPaths(other), pack_key))
        valid = isinstance(pack, dict) and pack.get("v") == PACK_VERSION
        files = pack.get("files") if valid else None
        if not isinstance(files, dict):
            continue
        for name, _path, size in misses:
            hit = files.get(name)
            if (name not in out and type(hit) is list and len(hit) == 3 and hit[0] == size
                    and isinstance(hit[2], dict)):
                out[name] = hit[2]
        if len(out) == len(misses):
            break
    return out


def _read_file(path: str) -> bytes:
    """One entry file read from disk (the direct path of ``_read_uncached``)."""
    return Path(path).read_bytes()


def _read_from_git(paths: IasoPaths,
                   misses: list[tuple[str, str, int]]) -> dict[str, dict[str, Any] | None]:
    """The misses git's index holds with a blob the size of the file on disk; {} when git is
    unavailable, the root is not in a work tree, or anything goes wrong."""
    try:
        prefix = paths.log_dir.relative_to(paths.root).as_posix()
    except ValueError:
        return {}
    import subprocess  # lazy: the post-edit fast path imports this module (SR-287 EX-4)

    request = "".join(f":./{prefix}/{name}\n" for name, _, _ in misses).encode("ascii")
    try:
        result = subprocess.run(["git", "cat-file", "--batch"], cwd=paths.root, input=request,
                                capture_output=True, timeout=GIT_BATCH_TIMEOUT_S,
                                check=False)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}
    data = result.stdout
    out: dict[str, dict[str, Any] | None] = {}
    pos = 0
    for name, _path, disk_size in misses:
        end = data.find(b"\n", pos)
        if end < 0:
            break
        header = data[pos:end].split()
        pos = end + 1
        if len(header) != 3 or header[1] != b"blob" or not header[2].isdigit():
            continue  # "<request> missing": untracked or not in this index
        size = int(header[2])
        blob = data[pos:pos + size]
        pos += size + 1
        if len(blob) != size:
            break
        if disk_size in (size, size + blob.count(b"\n")):  # same file, maybe with CRLF
            out[name] = _parse_entry(blob)
    return out


def _legacy_lines(paths: IasoPaths, stream: LogStream,
                  since_offset: int = 0) -> Iterator[tuple[int, int, bytes]]:
    """``(line number, byte offset, line)`` of the legacy JSONL file of ``stream``."""
    path = paths.log_path(stream)
    try:
        handle = open(path, "rb")
    except FileNotFoundError:
        return
    with handle:
        offset = 0
        number = 0
        for line in handle:
            number += 1
            if offset >= since_offset:
                yield number, offset, line
            offset += len(line)


def slim_test_run(payload: Mapping[str, Any]) -> dict[str, Any]:
    """A ``test-run`` payload in its compact stored form (SR-454): each test once as a row
    under its file, the closure hashes listed once, attempts only where a rerun made more
    than one (SR-254's flaky evidence); a single attempt is the outcome and is dropped."""
    out = {k: v for k, v in payload.items() if k != "nodes"}
    closures: list[Any] = []
    files: dict[str, list[list[Any]]] = {}
    for node in payload.get("nodes") or []:
        file, sep, rest = str(node.get("id", "")).partition("::")
        closure = node.get("closure")
        if closure is not None and closure not in closures:
            closures.append(closure)
        duration = node.get("duration_s")
        row = [rest if sep else None, node.get("outcome"), _pack_hash(node.get("test_hash")),
               None if closure is None else closures.index(closure), duration]
        extra = {k: v for k, v in node.items() if k not in _SLIM_KEYS}
        if len(node.get("attempts") or ()) > 1:
            extra["attempts"] = node["attempts"]
        files.setdefault(file, []).append(row + [extra] if extra else row)
    out["slim"] = {"closures": [_pack_hash(c) for c in closures], "files": files}
    return out


_SLIM_KEYS = frozenset({"id", "outcome", "test_hash", "closure", "duration_s", "attempts"})
_SHA_HEX = re.compile(r"sha256:[0-9a-f]{64}")
_PACKED = re.compile(r"[A-Za-z0-9+/]{43}")
_HEX = re.compile(r"[0-9a-f]{64}")


def _pack_hash(value: Any) -> Any:
    """A ``sha256:`` hex hash as 43 base64 characters (SR-454: the hashes are most of a
    full run's entry); anything else as it is."""
    if isinstance(value, str) and _SHA_HEX.fullmatch(value):
        return base64.b64encode(bytes.fromhex(value[7:])).decode("ascii")[:43]
    return value


def _unpack_hash(value: Any) -> Any:
    """``_pack_hash`` undone; also reads the earlier slim form, the bare 64 hex characters."""
    if isinstance(value, str):
        if _PACKED.fullmatch(value):
            return "sha256:" + base64.b64decode(value + "=").hex()
        if _HEX.fullmatch(value):
            return "sha256:" + value
    return value


def expand_test_run(payload: Mapping[str, Any]) -> dict[str, Any]:
    """The payload of today's format from a slim one; a payload without ``slim`` as is."""
    slim = payload.get("slim")
    if not isinstance(slim, dict):
        return payload  # type: ignore[return-value]
    closures = [_unpack_hash(c) for c in slim.get("closures") or []]
    nodes = []
    for file, rows in (slim.get("files") or {}).items():
        for name, outcome, test_hash, closure, duration, *extra in rows:
            node = {"id": file if name is None else f"{file}::{name}", "outcome": outcome,
                    "duration_s": duration, "closure": None if closure is None
                    else closures[closure], "test_hash": _unpack_hash(test_hash)}
            if extra:
                node.update(extra[0])
            node.setdefault("attempts", [outcome])
            nodes.append(node)
    out = {k: v for k, v in payload.items() if k != "slim"}
    out["nodes"] = nodes
    return out


def _to_entry(stream: LogStream, raw: Mapping[str, Any], offset: int, name: str) -> LogEntry:
    """A ``LogEntry`` built without the frozen dataclass's per-field ``__setattr__`` (a
    third of a warm read of 2000 entries); same class, same fields."""
    get = raw.get
    if get("kind") == "test-run" and "slim" in (get("payload") or ()):
        raw = {**raw, "payload": expand_test_run(raw["payload"])}
        get = raw.get
    stored = get("payload") or {}
    payload = read_old_payload(stored)
    entry = object.__new__(LogEntry)
    entry.__dict__.update(stream=stream, kind=str(get("kind", "")), at=str(get("at", "")),
                          marker=str(get("marker", "none")),
                          payload=payload, stored_payload=stored if payload is not stored else None,
                          prev=get("prev"), digest=str(get("digest", "")), offset=offset,
                          name=name)
    return entry


def _genuine(raw: Mapping[str, Any] | None) -> bool:
    """The entry's digest is its own, not one it only names."""
    try:
        return raw is not None and raw.get("digest") == entry_digest(raw)
    except UnicodeError:
        return False


def _ordered(items: list[tuple[tuple[Any, ...], LogEntry]],
             genuine: Callable[[str], bool]) -> list[LogEntry]:
    """By ``at``, then the chain (an entry after the entry its ``prev`` names), then the
    name: a heap-ordered topological walk, so a skewed clock never puts an entry before the
    entry it chains to. Only a ``genuine`` entry (by name) moves another one later (SR-539): one
    that is not is asked about only when it did, and the walk is made again without it."""
    loose: set[int] = set()     # the entries that wait for nobody
    while True:
        out, moved = _walk(items, loose)
        forged = {i for i, parent in moved if not genuine(items[parent][1].name)}
        if not forged:
            return out
        loose |= forged


def _walk(items: list[tuple[tuple[Any, ...], LogEntry]],
          loose: Collection[int]) -> tuple[list[LogEntry], list[tuple[int, int]]]:
    """``_ordered``'s walk, and ``(entry, parent)`` of each entry its parent made later."""
    by_digest = {entry.digest: i for i, (_, entry) in enumerate(items)}
    children: dict[int, list[int]] = {}
    ready: list[tuple[tuple[Any, ...], int]] = []
    for i, (key, entry) in enumerate(items):
        parent = by_digest.get(entry.prev) if entry.prev else None
        if parent is None or parent == i or i in loose:
            ready.append((key, i))
        else:
            children.setdefault(parent, []).append(i)
    heapq.heapify(ready)
    out: list[LogEntry] = []
    done: set[int] = set()
    moved: list[tuple[int, int]] = []
    latest: tuple[Any, ...] = ()
    while ready:
        key, i = heapq.heappop(ready)
        latest = max(latest, key)
        done.add(i)
        out.append(items[i][1])
        for child in children.get(i, ()):
            if latest > items[child][0]:
                moved.append((child, i))
            heapq.heappush(ready, (items[child][0], child))
    if len(out) < len(items):  # a cycle of forged digests: the rest by key
        out.extend(entry for _, entry in sorted(
            (item for j, item in enumerate(items) if j not in done), key=lambda t: t[0]))
        moved += [(i, by_digest[items[i][1].prev]) for i in range(len(items)) if i not in done]
    return out, moved


def segment_lines(paths: IasoPaths, stream: LogStream,
                  kinds: Iterable[str] | None = None
                  ) -> Iterator[tuple[str, str, int, bytes]]:
    """``(kind, part, line number, line)`` of every archive segment of ``stream`` (SR-287),
    or of ``kinds`` only (the kinds a listing found a segment in): every part of a segment,
    oldest first, the line number counted within its part (report-cffe5cf9)."""
    wanted = None if kinds is None else set(kinds)
    for kind, directory in _kind_dirs(paths, stream):
        if wanted is not None and kind not in wanted:
            continue
        for part in segment_parts(directory):
            try:
                data = part.read_bytes()
            except OSError:
                continue
            for number, line in enumerate(data.splitlines(), 1):
                if line.strip():
                    yield kind, part.name, number, line


def _all_entries(paths: IasoPaths, stream: LogStream,
                 since_offset: int = 0) -> list[LogEntry]:
    scan = _scan(paths, stream)
    try:
        legacy_present = paths.log_path(stream).stat().st_size > 0
    except OSError:
        legacy_present = False
    archived = ([] if LIVE_ONLY or not scan.segments
                else list(segment_lines(paths, stream, scan.segments)))
    legacy_present = legacy_present or bool(archived)  # the cached order is of live files only
    if scan.order is not None and not legacy_present:
        files = scan.files  # warm: nothing changed since the order was computed
        if all(name in files for name in scan.order):
            return [_to_entry(stream, files[name], -1, name) for name in scan.order]
    items: list[tuple[tuple[Any, ...], LogEntry]] = []
    raws: dict[str, Any] = {}       # name -> the entry as saved
    kept: dict[str, str] = {}       # digest -> the name that holds it

    def genuine(name: str) -> bool:
        return _genuine(raws[name])

    def hidden(name: str, raw: Mapping[str, Any]) -> bool:
        """The same entry was read already. One that only names this digest hides nothing, or a
        forged file could make an entry of the owner's vanish (SR-539)."""
        digest = str(raw.get("digest", ""))
        if digest in kept and genuine(kept[digest]):
            return True
        raws[name], kept[digest] = raw, name
        return False

    for name, raw in scan.files.items():
        if hidden(name, raw):
            continue
        entry = _to_entry(stream, raw, -1, name)
        items.append(((entry.at, 1, *_sort_name(name), 0), entry))
    legacy = paths.log_path(stream).name
    for number, offset, line in _legacy_lines(paths, stream, since_offset):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except ValueError:
            continue
        if not isinstance(raw, dict):
            continue
        if hidden(f"{legacy}:{number}", raw):  # a migrated line and its file are one entry
            continue
        entry = _to_entry(stream, raw, offset, f"{legacy}:{number}")
        items.append(((entry.at, 0, "", "", offset), entry))
    for kind, part, number, line in archived:
        raw = _parse_entry(line)
        name = f"{kind}/{part}:{number}"
        if raw is None or hidden(name, raw):
            continue
        items.append(((str(raw.get("at", "")), 1, *_sort_name(name), 0),
                      _to_entry(stream, raw, -1, name)))
    result = _ordered(items, genuine)
    if not legacy_present:  # the order depends on the entry files alone: cache it
        _write_pack(paths, stream, scan.fresh, [e.name for e in result])
    elif scan.changed:
        _write_pack(paths, stream, scan.fresh, None)
    return result


class _Link:
    """An entry's chain fields only: what ``_ordered`` needs to place it among every kind."""

    __slots__ = ("name", "kind", "digest", "prev", "offset")

    def __init__(self, name: str, kind: str, digest: str, prev: str, offset: int) -> None:
        self.name, self.kind, self.digest, self.prev, self.offset = (
            name, kind, digest, prev, offset)


def _chain_row(raw: Mapping[str, Any] | None) -> list[str] | None:
    """``[kind, at, digest, prev]`` of a parsed entry; the digests keep their last 16 hex
    characters, which is all a match of ``prev`` to ``digest`` needs."""
    if raw is None:
        return None
    return [str(raw.get("kind", "")), str(raw.get("at", "")),
            str(raw.get("digest", ""))[-16:], str(raw.get("prev") or "")[-16:]]


def chain_order(paths: IasoPaths, stream: LogStream, since_offset: int = 0, *,
                bulk: bool = True) -> list[tuple[str, str, int]]:
    """``(name, kind, offset)`` of every entry of ``stream``, in the full read's order (by ``at``,
    the
    chain through every kind, the name; the same keys and dedup as ``_all_entries``), through
    a cache of those fields alone (``log_chain_pack``): a read of some kinds is ordered
    exactly as the full read without holding the other kinds' payloads (report-30e224a3).
    An entry counts under its own ``kind`` field, whatever folder holds it. Not ``bulk``: without
    the folders of ``BULK_KINDS``, through a cache of its own, so the time does not grow with them.
    shortcut: two entries of one second chained through a bulk one are then ordered by name (its
    microseconds); keep the bulk rows' chain if a clock is ever seen running back."""
    pack_path = paths.log_chain_pack(stream if bulk else f"{stream}-lean")
    pack = _read_json(pack_path)
    valid = isinstance(pack, dict) and pack.get("v") == PACK_VERSION
    cached = pack["files"] if valid and isinstance(pack.get("files"), dict) else {}
    cached_segments = (pack["segments"] if valid and isinstance(pack.get("segments"), dict)
                       else {})
    fresh: dict[str, Any] = {}
    segments: dict[str, Any] = {}
    misses: list[tuple[str, str, int]] = []
    for kind, directory in _kind_dirs(paths, stream):
        if not bulk and kind in BULK_KINDS:
            continue
        for item in _entry_files(directory):
            try:
                st = item.stat()
            except OSError:
                continue
            size, mtime = st.st_size, st.st_mtime_ns
            if is_segment(item.name):
                key = f"{kind}/{item.name}"   # one cache row per part of a segment
                hit = cached_segments.get(key)
                ok = (type(hit) is list and len(hit) == 3 and hit[0] == size
                      and hit[1] == mtime and isinstance(hit[2], list))
                segments[key] = hit if ok else [size, mtime, None]
                continue
            name = f"{kind}/{item.name}"
            hit = cached.get(name)
            if type(hit) is list and len(hit) == 3 and hit[0] == size and hit[1] == mtime:
                fresh[name] = hit
            elif parse_name(item.name) is not None:
                fresh[name] = [size, mtime, None]
                misses.append((name, item.path, size))
    changed = bool(misses) or fresh.keys() != cached.keys()
    for start in range(0, len(misses), CHAIN_CHUNK):  # the payloads are dropped chunk by chunk
        chunk = misses[start:start + CHAIN_CHUNK]
        got = _read_from_git(paths, chunk) if len(chunk) >= GIT_BATCH_MIN else {}
        for name, path, _size in chunk:
            if name not in got:
                try:
                    got[name] = _parse_entry(_read_file(path))
                except OSError:
                    got[name] = None
            fresh[name][2] = _chain_row(got[name])
    if not LIVE_ONLY:
        stale = {key for key, hit in segments.items() if hit[2] is None}
        if stale:
            changed = True
            for key in stale:
                segments[key][2] = []
            for kind, part, number, line in segment_lines(
                    paths, stream, {key.partition("/")[0] for key in stale}):
                row = _chain_row(_parse_entry(line))
                if f"{kind}/{part}" in stale and row is not None:
                    segments[f"{kind}/{part}"][2].append([number, *row])
    changed = changed or segments.keys() != cached_segments.keys()
    try:
        legacy_present = paths.log_path(stream).stat().st_size > 0
    except OSError:
        legacy_present = False
    order = pack.get("order") if valid and pack.get("live") is LIVE_ONLY else None
    if not changed and not legacy_present and isinstance(order, list):
        return [(name, kind, -1) for name, kind in order]  # warm: nothing moved since
    links: list[tuple[tuple[Any, ...], _Link]] = []
    kept: dict[str, str] = {}       # as in ``_all_entries``; an entry is read again to tell
    parts: dict[tuple[str, str], list[bytes]] = {}

    @functools.cache
    def genuine(name: str) -> bool:
        return _genuine(_raw_named(paths, stream, name, parts))

    def hidden(name: str, digest: str) -> bool:
        if digest in kept and genuine(kept[digest]):
            return True
        kept[digest] = name
        return False

    for name, (_size, _mtime, row) in fresh.items():
        if row is None or hidden(name, row[2]):
            continue
        links.append(((row[1], 1, *_sort_name(name), 0), _Link(name, row[0], row[2], row[3], -1)))
    legacy = paths.log_path(stream).name
    for number, offset, line in _legacy_lines(paths, stream, since_offset):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except ValueError:
            continue
        if not isinstance(raw, dict):
            continue
        row = _chain_row(raw) or []
        if hidden(f"{legacy}:{number}", row[2]):
            continue
        links.append(((row[1], 0, "", "", offset),
                      _Link(f"{legacy}:{number}", row[0], row[2], row[3], offset)))
    if not LIVE_ONLY:
        for key in sorted(segments, key=lambda k: (k.partition("/")[0],
                                                   _part_number(k.partition("/")[2]), k)):
            for number, entry_kind, at, digest, prev in segments[key][2] or ():
                name = f"{key}:{number}"
                if hidden(name, digest):
                    continue
                links.append(((at, 1, *_sort_name(name), 0),
                              _Link(name, entry_kind, digest, prev, -1)))
    ordered = [(link.name, link.kind, link.offset)
               for link in _ordered(links, genuine)]  # type: ignore[arg-type]  # its fields only
    if changed or not legacy_present:
        data: dict[str, Any] = {"v": PACK_VERSION, "files": fresh, "segments": segments}
        if not legacy_present:  # the order rests on the entry files alone: keep it
            data.update(live=LIVE_ONLY, order=[[name, kind] for name, kind, _ in ordered])
        _write_json_atomic(pack_path, data)
    return ordered


def read_kinds(paths: IasoPaths, stream: LogStream, kinds: Iterable[str],
               since_offset: int = 0, *,
               order: Sequence[tuple[str, str, int]] | None = None,
               having: Collection[str] = ()) -> list[LogEntry]:
    """``read(paths, stream, kinds)`` in the same order, loading the payloads of ``kinds``
    only: an entry file through its folder's own pack cache (a file of a wanted kind in
    another folder is read alone), an archived or legacy line from its file. For a reader
    that lives long while the log grows (the worker, report-30e224a3). ``order``: a
    ``chain_order`` the caller already holds. ``having``: an archived line with none of these
    texts is left out unread; the caller still looks at what it gets."""
    texts = [t.encode("utf-8") for t in having]
    wanted = set(kinds)
    if order is None:
        order = chain_order(paths, stream, since_offset, bulk=bool(wanted & BULK_KINDS))
    chosen = [item for item in order if item[1] in wanted]
    raws: dict[str, Any] = {}
    folders: set[str] = set()
    archived: set[str] = set()
    for name, _kind, _offset in chosen:
        folder, _, rest = name.partition("/")
        if not rest:
            continue                      # a legacy line, below
        if _segment_ref(rest) is not None:
            archived.add(folder)
        elif folder in wanted:
            folders.add(folder)
        else:                             # a wanted entry in another kind's folder
            try:
                raws[name] = _parse_entry(_read_file(_entry_path(paths, name)))
            except OSError:
                pass
    for folder in sorted(folders):
        raws.update(_scan_kind(paths, stream, folder).files)
    names = {name for name, _, _ in chosen}
    if archived:
        for kind, part, number, line in segment_lines(paths, stream, archived):
            name = f"{kind}/{part}:{number}"
            if name in names and (not texts or any(t in line for t in texts)):
                raws[name] = _parse_entry(line)
    if any("/" not in name for name in names):
        legacy = paths.log_path(stream).name
        for number, _offset, line in _legacy_lines(paths, stream, since_offset):
            if f"{legacy}:{number}" in names:
                raws[f"{legacy}:{number}"] = _parse_entry(line)
    return [_to_entry(stream, raws[name], offset, name) for name, _, offset in chosen
            if raws.get(name) is not None]


def _raw_named(paths: IasoPaths, stream: LogStream, name: str,
               parts: dict[tuple[str, str], list[bytes]]) -> dict[str, Any] | None:
    """The one entry ``chain_order`` names, read alone; ``parts``: the archive parts read."""
    folder, _, rest = name.partition("/")
    try:
        if not rest:                  # a legacy line
            if ("", "") not in parts:
                parts["", ""] = [line for _, _, line in _legacy_lines(paths, stream)]
            return _parse_entry(parts["", ""][int(name.rpartition(":")[2]) - 1])
        if (ref := _segment_ref(rest)) is None:
            return _parse_entry(_read_file(_entry_path(paths, name)))
        part, number = ref
        if (folder, part) not in parts:
            parts[folder, part] = _read_file(
                _entry_path(paths, f"{folder}/{part}")).splitlines()
        lines = parts[folder, part]
        return _parse_entry(lines[number - 1]) if 0 < number <= len(lines) else None
    except (OSError, ValueError, IndexError):
        return None


def last_of(paths: IasoPaths, stream: LogStream, kinds: Collection[str],
            match: Callable[[LogEntry], bool]) -> LogEntry | None:
    """The latest entry of ``kinds`` in the full read's order that ``match`` accepts, read one
    entry at a time from the newest: the latest of a large kind without loading the kind."""
    archives: dict[tuple[str, str], list[bytes]] = {}
    order = chain_order(paths, stream, bulk=not BULK_KINDS.isdisjoint(kinds))
    for name, kind, offset in reversed(order):
        if kind not in kinds:
            continue
        raw = _raw_named(paths, stream, name, archives)
        if raw is not None:
            entry = _to_entry(stream, raw, offset, name)
            if match(entry):
                return entry
    return None


# --------------------------------------------------------------------------- head


def _head(paths: IasoPaths, stream: LogStream, data: dict[str, Any]) -> str | None:
    """The stream's latest digest: the head pointer, rebuilt by a scan when it is missing or
    names a file that no longer exists."""
    head = data.get(stream)
    if isinstance(head, dict):
        name = str(head.get("name", ""))
        digest = head.get("digest")
        if (isinstance(digest, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
                and "/" in name and Path(_entry_path(paths, name)).is_file()):
            return digest
    entries = _all_entries(paths, stream)
    if not entries:
        return None
    last = entries[-1]
    data[stream] = {"digest": last.digest, "name": last.name}
    return last.digest


# --------------------------------------------------------------------------- API


_WRITTEN: dict[str, list[str]] = {}   # checkout -> the entries (``kind/file``) this process wrote


def write_beside(paths: IasoPaths, name: str, data: bytes) -> None:
    """Put a file beside the entry this process wrote (``kind/file``; an entry's signature,
    ``signing``): it is committed with it."""
    kind, _, file_name = name.partition("/")
    (paths.log_kind_dir(kind) / file_name).write_bytes(data)
    written = _WRITTEN.setdefault(os.path.realpath(paths.root), [])
    if name not in written:
        written.append(name)


def written_here(root: Path | str) -> list[str]:
    """The repo-relative paths of the log entries this process wrote in ``root``, local kinds
    left out (SR-321). A step that stages the log for a commit in progress stages these and
    nothing else: an entry another session left uncommitted in the checkout is not this
    step's to commit (report-5f3a5de0)."""
    prefix = f"{state_dir(Path(root)).name}/log/"
    return [prefix + n for n in _WRITTEN.get(os.path.realpath(root), [])
            if n.split("/")[0] not in LOCAL_KINDS and (Path(root) / prefix / n).is_file()]


def stage_written(root: Path | str, timeout: float | None = None) -> list[str]:
    """Stage the entries ``written_here`` names that git does not ignore, and the change or
    removal of an entry git already tracks. An untracked entry this process did not write is
    never staged. Returns the entries staged."""
    from iaso import gitrun

    root = Path(root)
    rel = f"{state_dir(root).name}/log"
    if not (root / rel).exists():
        return []
    env = {**os.environ, "GIT_LITERAL_PATHSPECS": "1"}
    gitrun.run(["git", "add", "-u", "--", rel], cwd=root, capture_output=True,
               timeout=timeout, env=env)
    own = written_here(root)
    if not own:
        return []
    # an ignored entry (telemetry) named to ``git add`` would fail the whole call
    listed = gitrun.run(["git", "ls-files", "-o", "--exclude-standard", "-z", "--", *own],
                        cwd=root, capture_output=True, text=True, encoding="utf-8",
                        errors="replace", timeout=timeout, env=env).stdout
    own = sorted(p for p in listed.split(chr(0)) if p)
    if own:
        gitrun.run(["git", "add", "--", *own], cwd=root, capture_output=True,
                   timeout=timeout, env=env)
    return own


RECORDS_SUBJECT = "iaso: records written"
_RECORDS: dict[str, dict[str, bool]] = {}   # checkout -> file this process wrote -> clean before
_IN_PROGRESS = ("index.lock", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge",
                "rebase-apply")


def _on_default(root: Path) -> bool:
    """True in a repository's main checkout with the default branch checked out, or being
    rebased (HEAD is detached then; the commit waits for the rebase to end)."""
    try:    # a worktree's ``.git`` is a file: reading a HEAD inside it fails
        head = (root / ".git" / "HEAD").read_text(encoding="utf-8").strip()
    except OSError:
        return False
    from iaso.boundary.premerge import default_branch_of

    if not head.startswith("ref: "):
        for name in ("rebase-merge", "rebase-apply"):
            with contextlib.suppress(OSError):
                head = "ref: " + (root / ".git" / name / "head-name").read_text(
                    encoding="utf-8").strip()
    return head == f"ref: refs/heads/{default_branch_of(root)}"


def _run_git(root: Path, *args: str, paths: Sequence[str] = ()) -> str:
    from iaso import gitrun, timebox

    done = gitrun.run(["git", *args, *(["--", *paths] if paths else [])], cwd=root,
                      env={**os.environ, "GIT_LITERAL_PATHSPECS": "1"},
                      timeout=timebox.cap(10.0),
                      capture_output=True, text=True, encoding="utf-8", errors="replace")
    if done.returncode:
        raise RuntimeError(f"git {args[0]}: {done.stderr.strip()[:200]}")
    return done.stdout


def _status(root: Path, paths: Sequence[str]) -> dict[str, bool]:
    """``{path: untracked}`` of those of ``paths`` that differ from HEAD (never an ignored
    one). Not ``git status``: a hook keeps to its one pass over the tree."""
    def names(*args: str) -> list[str]:
        return [p for p in _run_git(root, *args, "-z", paths=paths).split("\0") if p]

    try:
        tracked = names("diff", "--name-only", "--no-renames", "--relative", "HEAD")
    except RuntimeError:
        try:
            _run_git(root, "rev-parse", "--verify", "-q", "HEAD")
        except RuntimeError:
            tracked = names("ls-files", "-c")   # no commit yet: every staged file differs
        else:
            raise
    changed = dict.fromkeys(tracked, False)
    return changed | dict.fromkeys(names("ls-files", "-o", "--exclude-standard"), True)


def _pending_dir(root: Path) -> Path:
    return state_dir(root) / "session" / "records-pending"


def _file_digest(root: Path, rel: str) -> str:
    try:
        return sha256_bytes((root / rel).read_bytes())
    except OSError:
        return ""   # a removed file


def _pending(root: Path) -> tuple[list[Path], set[str]]:
    """The notes of skipped commits, and the files they name that still hold what iaso left:
    one changed since is its writer's to commit. One note a skip, so no lock is needed."""
    notes = sorted(_pending_dir(root).glob("*.json"))
    own = set()
    for note in notes:
        try:
            held = json.loads(note.read_text(encoding="utf-8"))
            own |= {rel for rel, digest in held.items() if _ours(root, rel)
                    and _file_digest(root, rel) == digest}
        except (OSError, ValueError, AttributeError):
            continue    # taken by another process, or unreadable
    return notes, own


def _ours(root: Path, rel: str) -> bool:
    """A file another process says iaso wrote may be committed for it: an agent can write that
    note too, and its sandbox may keep it from committing. So only what lies in iaso's own folder,
    never the settings, and an entry of the owner, the judge or a proof only with its receipt."""
    from iaso import ownerstore

    folder = state_dir(root).name
    parts = rel.split("/")
    if parts[0] != folder or len(parts) < 3 or {"", ".", ".."} & set(parts):
        return False
    if parts[1] != "log" or not (root / rel).is_file():
        return True
    raw = _parse_entry((root / rel).read_bytes()) or {}
    return not (ownerstore.claims_owner(raw) or ownerstore.judges(raw)
                or ownerstore.proves(raw)) or ownerstore.recorded(root, raw)


def _keep_pending(root: Path, paths: Iterable[str]) -> None:
    note = _pending_dir(root) / f"{os.getpid()}-{time.time_ns()}.json"
    note.parent.mkdir(parents=True, exist_ok=True)
    _write_json_atomic(note, {rel: _file_digest(root, rel) for rel in paths})


def note_write(root: Path | str, path: Path | str, *, new: bool = False) -> None:
    """Call before writing a record file: ``commit_written`` takes it only when it held no
    uncommitted change before this process's first write to it (SR-329). ``new``: called after
    writing a file this process itself created."""
    key = os.path.realpath(root)
    if not _on_default(Path(key)):
        return
    rel = os.path.relpath(os.path.realpath(path), key).replace(os.sep, "/")
    held = _RECORDS.setdefault(key, {})
    if rel not in held:
        try:
            held[rel] = (new or rel in _pending(Path(key))[1]
                         or not _status(Path(key), [rel]))
        except Exception:  # noqa: BLE001 - unknown is not clean; the write itself goes on
            held[rel] = False


def _waiting(root: Path) -> bool:
    """True when a note of a skipped commit is there; an unreadable folder holds none."""
    with contextlib.suppress(OSError):
        return any(_pending_dir(root).glob("*.json"))
    return False


def _keys(root: Path | str | None) -> list[str]:
    """The checkouts with something to commit: what this process wrote in, and ``root`` when a
    skipped commit waits there."""
    waiting = {os.path.realpath(root)} if root and _waiting(Path(root)) else set()
    return sorted({*_WRITTEN, *_RECORDS, *waiting})


def commit_written(root: Path | str | None = None) -> list[str]:
    """End of one unit of work (a command, a hook, a worker job): in a main checkout on the
    default branch, one commit of exactly the record files and shared log entries this process
    wrote and git does not ignore (DEC-634). Never another session's file, never other staged
    work, never a local kind. A commit skipped earlier in ``root`` is made now. In a work copy:
    iaso's own results only (``ownresults.save``). Never raises: returns one line for each
    checkout where something stays uncommitted."""
    from iaso import ownresults

    lines = []
    for key in sorted({*_WRITTEN, *([os.path.realpath(root)] if root else [])}):
        try:
            line = ownresults.save(key)
        except Exception as exc:  # noqa: BLE001 - as below
            line = f"iaso: its own results in {key} stay unsaved for now: {exc}"
        if line:
            lines.append(" ".join(line.split()))
    for key in _keys(root):
        try:
            line = _commit_in(Path(key))
        except Exception as exc:  # noqa: BLE001 - a commit never fails the unit of work
            line = f"iaso: what iaso wrote in {key} stays uncommitted: {exc}"
        if line:
            lines.append(" ".join(line.split()))
    return lines


def commit_next_time(root: Path | str) -> None:
    """In the middle of git's own commit, where HEAD must not move: what this process wrote in
    main's checkout is only noted, and the next iaso command there commits it."""
    key = Path(os.path.realpath(root))
    if _on_default(key) and (own := written_here(key)):
        _keep_pending(key, own)


def commit_later(root: Path | str | None = None, session: str | None = None) -> None:
    """A hook's end: its commit is not work the reader waits for, so a background process makes
    it (SR-375, SR-310): the session's worker, asked through a request file. The hook starts
    no process of its own for it, since nothing would be left to collect that process when it
    ends (report-1619d3a3: one defunct process per hook). With no session to ask, the commit
    is made here. Under pytest it runs here, unless IASO_FAKE_DISPATCH."""
    if os.environ.get("PYTEST_CURRENT_TEST") and not os.environ.get("IASO_FAKE_DISPATCH"):
        with live_only():
            for line in commit_written(root):
                print(line, file=sys.stderr)
        return
    for key in _keys(root):
        try:
            records = _RECORDS.get(key, {})
            if not (records or written_here(key) or _waiting(Path(key))) \
                    or not _on_default(Path(key)):
                continue    # only local files: no process
            held = any((Path(key) / ".git" / n).exists()
                       for n in _IN_PROGRESS if n != "index.lock")
            if not held and root and session:
                # here: the post-edit fast path imports none (SR-011)
                from iaso import background

                own = sorted({*(p for p, clean in records.items() if clean),
                              *written_here(key)})
                if own:     # should no worker ever come, the next commit here takes them
                    _keep_pending(Path(key), own)
                if background.ask(root, session, "commit", key=key, records=records,
                                  written=_WRITTEN.get(key, [])):
                    continue
            # a held merge or rebase (only noted), or nobody to ask: here, no process
            line = _commit_in(Path(key))
            if line:
                from iaso.hosts.claude_code.hookio import log_error

                log_error(Path(key), "records-commit", line)
        except Exception as exc:  # noqa: BLE001 - a commit never fails the unit of work
            print(f"iaso: what iaso wrote in {key} stays uncommitted: {exc}", file=sys.stderr)


def commit_asked(key: str, records: Mapping[str, bool], names: Sequence[str]) -> list[str]:
    """The session's worker, asked by ``commit_later``: commit what a hook wrote in ``key``.
    Returns the lines saying what stays uncommitted; the worker logs them or, when another git
    command held the index (``busy_index``), asks again."""
    mine, mine_records = _WRITTEN.get(key), _RECORDS.get(key)
    root, folder = Path(key), f"{state_dir(Path(key)).name}/log/"
    _RECORDS[key] = {**{p: clean for p, clean in records.items() if _ours(root, p)},
                     **(mine_records or {})}
    _WRITTEN[key] = [*(mine or []), *(n for n in names if _ours(root, folder + n))]
    try:
        with live_only():   # SR-287 EX-4: part of a hook, so no archive segment is opened
            return commit_written(key)
    finally:    # committed or noted as waiting: the hook's entries are no longer this worker's
        for held, was in ((_WRITTEN, mine), (_RECORDS, mine_records)):
            if was is None:
                held.pop(key, None)
            else:
                held[key] = was     # type: ignore[assignment]


def busy_index(lines: Iterable[str]) -> bool:
    """True when a commit failed only because another git command held the index for a moment
    (git's "Unable to create '.../index.lock': File exists"): worth asking again."""
    return any("index.lock" in line for line in lines)


def _commit_in(root: Path) -> str:
    records = _RECORDS.get(str(root), {})
    entries = written_here(root)
    if not (records or entries or _waiting(root)) or not _on_default(root):
        return ""
    from iaso import gitfolder

    held = [name for name in _IN_PROGRESS if (root / ".git" / name).exists()]
    closed = gitfolder.closed(root)     # a sandboxed command: the next hook, outside it, commits
    if held or closed:  # no git run and no note read: only what this process wrote is noted
        own = sorted({*(p for p, clean in records.items() if clean), *entries})
        if own:
            _keep_pending(root, own)
        records.clear()
        return (f"iaso: {len(own)} file(s) iaso wrote stay uncommitted: {held[0]} shows a "
                "git command in progress") if own and not closed else ""
    notes, waiting = _pending(root)
    own = committable(root, sorted({*(p for p, clean in records.items() if clean), *entries,
                                    *waiting}))
    changed = _status(root, own) if own else {}
    others = [p for p, clean in records.items() if not clean]
    kept = (f"iaso: left uncommitted, changed before iaso wrote: {', '.join(others)}"
            if others and _status(root, others) else "")
    for path in others:
        del records[path]

    def settle(skipped: Iterable[str] = ()) -> None:
        """Replace the notes read by one of what is skipped now (SR-329)."""
        if skipped:
            _keep_pending(root, skipped)
        for note in notes:
            note.unlink(missing_ok=True)
        for path in changed:
            records.pop(path, None)

    if not changed:
        settle()
        return kept
    new = [p for p, untracked in changed.items() if untracked]
    try:
        if new:
            _run_git(root, "add", paths=new)
        # no SR trailer: a number of iaso's own records names nothing in an adopting repository
        _run_git(root, "commit", "-q", "--no-verify", "-m", RECORDS_SUBJECT,
                 paths=sorted(changed))
    except Exception:
        still: Iterable[str] = changed
        with contextlib.suppress(Exception):   # the commit's own error is the one to report
            if new:
                _run_git(root, "reset", "-q", paths=new)
        with contextlib.suppress(Exception):
            still = _status(root, sorted(changed))   # another process may have committed
        with contextlib.suppress(Exception):
            settle(still)
        if not still:
            return kept
        raise
    settle()
    from iaso.awareness import inflight

    try:
        branch = (root / ".git" / "HEAD").read_text(encoding="utf-8").strip().split("heads/", 1)[1]
        # the commit's own parent: another session may have committed since this one began
        new, *parents = _run_git(root, "rev-list", "--parents", "-n", "1", "HEAD").split()
        if parents:     # a repository's first commit moved no claim
            inflight.follow(root, branch, parents[0], new, changed)
    except Exception as exc:  # noqa: BLE001 - the commit is made: only the claims stayed
        return f"{kept} iaso: records committed, but main's claims did not move: {exc}".strip()
    return kept


def append(paths: IasoPaths, stream: LogStream, kind: str,
           payload: Mapping[str, Any]) -> LogEntry:
    """Write one entry as its own file under the per-worktree log lock; returns it."""
    return append_many(paths, stream, [(kind, payload)])[0]


def _validate_append(paths: IasoPaths, stream: LogStream, kind: str,
                     payload: Mapping[str, Any]) -> None:
    if stream not in STREAMS:
        raise ValueError(f"unknown log stream: {stream}")
    if not _KIND_RE.match(kind):
        raise ValueError(f"not a log entry kind: {kind!r}")
    if stream_of(kind) != stream:
        raise ValueError(f"a {kind} entry belongs to the {stream_of(kind)} stream, "
                         f"not {stream}")
    by = kind if kind in WORKER_ONLY_KINDS else payload.get("by") if kind == "approval" else None
    if by in WORKER_ONLY_BY | WORKER_ONLY_KINDS:
        session = payload.get("session")
        problem = worker_token_problem(paths.root, session if isinstance(session, str)
                                       else None, str(by))
        if problem:
            raise LogError(problem)


def words_digest(value: Any) -> str:
    """The digest an entry keeps in place of a text the owner typed (``quote_digest`` for a
    quote keeps its meaning: the digest of the normalized text)."""
    from iaso.normalize import sha256_text

    return sha256_text(value) if isinstance(value, str) else entry_digest(
        {"words": value})


def words_only_change(old_text: str, new_text: str) -> bool:
    """SR-322 EX-6, DEC-598: ``new_text`` is the entry ``old_text`` with only the owner's words
    replaced by their digests (DEC-116: a record's ``premise``, a shared kind's text fields)
    and its own digest recomputed."""
    try:
        old, new = json.loads(old_text), json.loads(new_text)
    except ValueError:
        return False
    if not (isinstance(old, dict) and isinstance(new, dict)) or old == new \
            or new.get("digest") != entry_digest(new):
        return False
    payload, _ = split_owner_words(str(old.get("kind")), old.get("payload") or {})
    records = []
    for record in payload.get("records") or ():
        if isinstance(record, dict) and record.get("premise"):
            record = {k: v for k, v in record.items() if k != "premise"} | {
                "premise_digest": words_digest(record["premise"])}
        records.append(record)
    if records:
        payload["records"] = records
    return {k: v for k, v in new.items() if k != "digest"} == {
        k: v for k, v in old.items() if k != "digest"} | {"payload": payload}


def split_owner_words(kind: str, payload: Mapping[str, Any]
                      ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The payload without the owner's text (DEC-116) and the ``owner-words`` payloads that
    hold it, one per distinct text."""
    fields = OWNER_TEXT_FIELDS.get(kind)
    if payload.get("by") in ("auto-judge", "auto-model"):   # the judge's own words stay
        fields = None
    kept = dict(payload)
    held: dict[str, dict[str, Any]] = {}
    for field in fields or ():
        value = kept.get(field)
        if value is None or value == "" or value == {}:
            continue
        digest = words_digest(value)
        kept.pop(field)
        kept[f"{field}_digest"] = digest
        held.setdefault(digest, {"digest": digest, "field": field, "text": value})
    nested = OWNER_TEXT_RECORD_FIELDS.get(kind, ())
    items = kept.get("records")
    if nested and isinstance(items, (list, tuple)):
        out: list[Any] = []
        for item in items:
            if isinstance(item, Mapping):
                item = dict(item)
                for field in nested:
                    value = item.get(field)
                    if value is None or value == "" or value == {}:
                        continue
                    digest = words_digest(value)
                    item.pop(field)
                    item[f"{field}_digest"] = digest
                    held.setdefault(digest, {"digest": digest, "field": field, "text": value})
            out.append(item)
        kept["records"] = out
    return kept, list(held.values())


OWNER_HOOK = False   # SR-537: true while the prompt or answer hook runs


def append_many(paths: IasoPaths, stream: LogStream,
                entries: Sequence[tuple[str, Mapping[str, Any]]], *,
                at: float | None = None) -> list[LogEntry]:
    """Append separate entries, with one lock and head publication per bounded chunk.

    Validate the whole request before writing. A failed chunk can persist a prefix: the
    head is removed BEFORE its first write, so even a process interruption forces the next
    writer to recover from the entry files instead of trusting an obsolete pointer.

    ``at``: the owner said it then, and it could not be logged before now. Every reader orders
    by that time; the entries start a chain of their own and the head stays where it is, since
    an entry never sorts before the one it chains to.
    """
    from iaso import ownresults

    if stream not in STREAMS:
        raise ValueError(f"unknown log stream: {stream}")
    pending: list[tuple[str, dict[str, Any]]] = []
    asked: set[int] = set()   # positions in ``pending`` of the entries the caller asked for
    for kind, payload in entries:
        kept, held = split_owner_words(kind, payload)
        pending.extend(("owner-words", words) for words in held)   # the words first
        asked.add(len(pending))
        if kind != "test-run":   # summed before the append: scrubbed at its source
            kept = scrub_paths(kept, paths.root)     # no machine path in a new entry
        pending.append((kind, slim_test_run(kept) if kind == "test-run" else kept))
    for kind, payload in pending:
        _validate_append(paths, stream, kind, payload)
        canonical_json(payload)  # serialization errors must also precede persistence
    result: list[LogEntry] = []
    for offset in range(0, len(pending), APPEND_BATCH_SIZE):
        with _Lock(paths):
            data = _read_json(paths.log_head)
            if not isinstance(data, dict):
                data = {}
                prev = None
                for other in STREAMS:
                    recovered = _head(paths, other, data)
                    if other == stream:
                        prev = recovered
            else:
                prev = _head(paths, stream, data)
            if at is not None:
                prev = None
            # An inability to invalidate must abort before persisting any entry.
            paths.log_head.unlink(missing_ok=True)
            for position in range(offset, min(offset + APPEND_BATCH_SIZE, len(pending))):
                kind, payload = pending[position]
                now = time.time() if at is None else at
                entry: dict[str, Any] = {
                    "v": SCHEMA, "kind": kind,
                    "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
                    "marker": current_marker(), "payload": payload, "prev": prev}
                entry["digest"] = entry_digest(entry)
                file_name = _write_new(paths, paths.log_kind_dir(kind),
                                       canonical_json(entry) + b"\n",
                                       (_new_name(now) for _ in range(100)))
                name = f"{kind}/{file_name}"
                _WRITTEN.setdefault(os.path.realpath(paths.root), []).append(name)
                prev = entry["digest"]
                if at is None:
                    data[stream] = {"digest": prev, "name": name}
                if OWNER_HOOK or ownresults.by_worker(paths.root, kind, payload):
                    from iaso import ownerstore

                    ownerstore.record(paths.root, entry, name)
                if position in asked:
                    result.append(_to_entry(stream, entry, -1, name))
            _write_json_atomic(paths.log_head, data)
    return result


def read(paths: IasoPaths, stream: LogStream, kinds: Iterable[str] | None = None,
         since_offset: int = 0, *, since: Collection[str] | None = None,
         having: Collection[str] = ()) -> Iterator[LogEntry]:
    """Entries of both formats, deduplicated by digest, in order (by ``at``, then the chain,
    then the name), optionally only of ``kinds``. ``since`` skips the names already applied;
    ``since_offset`` skips legacy lines before that byte offset; ``having``: ``read_kinds``.
    Bad files and lines are skipped (``verify_chain`` reports them)."""
    skip = set(since) if since else None
    for entry in (_all_entries(paths, stream, since_offset) if kinds is None
                  else read_kinds(paths, stream, kinds, since_offset, having=having)):
        if skip is not None and entry.name in skip:
            continue
        yield entry


def valid_entries(paths: IasoPaths, stream: LogStream) -> dict[str, str]:
    """``kind/file`` -> digest of every entry file whose content matches its digest."""
    return {name: str(raw.get("digest")) for name, raw in _load_files(paths, stream).items()
            if raw.get("digest") == entry_digest(raw)}


def legacy_count(paths: IasoPaths) -> int:
    """Lines still in the legacy JSONL files (both streams)."""
    count = 0
    for stream in STREAMS:
        try:
            if paths.log_path(stream).stat().st_size == 0:
                continue
        except OSError:
            continue
        count += sum(1 for _, _, line in _legacy_lines(paths, stream) if line.strip())
    return count


def stream_stamp(paths: IasoPaths, stream: LogStream) -> str:
    """A cheap token that changes whenever an entry of ``stream`` is added, removed or
    rewritten (per kind directory: its mtime, the number of entries and the last name; the
    legacy file's size and mtime), for derived caches. One listing per kind, no file read."""
    parts: list[str] = []
    try:
        st = os.stat(paths.log_path(stream))
        parts.append(f"legacy:{st.st_size}:{st.st_mtime_ns}")
    except OSError:
        pass
    for kind, directory in _kind_dirs(paths, stream):
        names = [item.name for item in _entry_files(directory)]
        try:
            mtime = os.stat(directory).st_mtime_ns
        except OSError:
            mtime = 0
        parts.append(f"{kind}:{mtime}:{len(names)}:{max(names, default='')}")
    return ";".join(parts) or "-"


def verify_chain(paths: IasoPaths, stream: LogStream) -> list[str]:
    """Problems in a stream, naming the file or the legacy line: unparsable files and lines,
    wrong digests (an edited entry or legacy line), a file name that does not parse or a migrated
    name whose
    suffix does not match its digest. A ``prev`` naming no entry here is no problem (SR-322)."""
    problems: list[str] = []
    for kind, directory in _kind_dirs(paths, stream):
        for item in sorted(_entry_files(directory), key=lambda e: e.name):
            name = f"{kind}/{item.name}"
            parsed = parse_name(item.name)
            if is_segment(item.name):
                continue
            if parsed is None:
                problems.append(f"{name}: not an entry file name (<stamp>-<suffix>.json)")
                continue
            try:
                raw = json.loads(Path(item.path).read_bytes())
            except (OSError, ValueError):
                problems.append(f"{name}: not valid JSON")
                continue
            if not isinstance(raw, dict):
                problems.append(f"{name}: not a JSON object")
                continue
            digest = raw.get("digest")
            if digest != entry_digest(raw):
                problems.append(f"{name}: digest does not match the entry (modified entry)")
            elif parsed[1] == _MIGRATED_MICROS and \
                    str(digest).split(":", 1)[-1][8:16] != parsed[2]:
                problems.append(f"{name}: migrated name does not match the entry's digest")
            if raw.get("kind") != kind:
                problems.append(f"{name}: kind {raw.get('kind')!r} does not match its "
                                "directory")
    # nearly the whole log is in archive segments, which only grow at a landing: one found sound
    # is known by its content's hash, so any change to it is read line by line again
    pack = paths.cache / f"log-sound-{stream}.json"
    held = _read_json(pack)
    known = set(held["parts"]) if isinstance(held, dict) and held.get("v") == PACK_VERSION \
        and isinstance(held.get("parts"), list) else set()
    sound: set[str] = set()
    for kind, directory in _kind_dirs(paths, stream):
        for part in segment_parts(directory):
            try:
                data = part.read_bytes()
            except OSError:
                continue
            key, before = f"{kind}:{sha256_bytes(data)}", len(problems)
            for number, line in enumerate(() if key in known else data.splitlines(), 1):
                if not line.strip():
                    continue
                name = f"{kind}/{part.name} line {number}"
                raw = _parse_entry(line)
                if raw is None:
                    problems.append(f"{name}: not a JSON object")
                    continue
                if raw.get("digest") != entry_digest(raw):
                    problems.append(f"{name}: digest {str(raw.get('digest'))[:19]} does not "
                                    "match the entry (modified entry)")
                if raw.get("kind") != kind:
                    problems.append(f"{name}: kind {raw.get('kind')!r} does not match its "
                                    "directory")
            if len(problems) == before:
                sound.add(key)
    if sound != known:
        _write_json_atomic(pack, {"v": PACK_VERSION, "parts": sorted(sound)})
    legacy: list[tuple[int, dict[str, Any] | None, str]] = []
    legacy_name = paths.log_path(stream).name
    for number, _, line in _legacy_lines(paths, stream):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except ValueError:
            problems.append(f"{legacy_name} line {number}: not valid JSON")
            continue
        if not isinstance(raw, dict):
            problems.append(f"{legacy_name} line {number}: not a JSON object")
            continue
        legacy.append((number, raw, legacy_name))
    # SR-322: a ``prev`` naming no entry here is not a problem (another session's, branch's or
    # a local kind's entry), for entry files and legacy lines alike; the merge check refuses
    # deletions.
    for number, raw, file_name in legacy:
        assert raw is not None
        if raw.get("digest") != entry_digest(raw):
            problems.append(f"{file_name} line {number}: digest does not match the entry "
                            "(modified line)")
    return problems


def archive(paths: IasoPaths, names: Iterable[str]) -> list[str]:
    """Move entry files (``kind/file``) into their kind's archive segment (SR-287): each
    entry appended once, unchanged (its digest and prev kept), then its file removed. Returns
    the paths, relative to the root, of the segments written and the files removed."""
    by_kind: dict[str, list[str]] = {}
    for name in sorted(names, key=_sort_name):
        kind, _, file_name = name.partition("/")
        by_kind.setdefault(kind, []).append(file_name)
    changed: list[str] = []
    with _Lock(paths):
        for kind, file_names in sorted(by_kind.items()):
            directory = paths.log_kind_dir(kind)
            have = segment_digests(directory)
            parts = segment_parts(directory)
            # report-cffe5cf9: the last part takes the entries, and a new part starts before
            # one would pass the cap; a part is only ever appended to, never renamed
            segment = parts[-1] if parts else directory / SEGMENT
            try:
                size = segment.stat().st_size
            except OSError:
                size = 0
            lines: list[bytes] = []
            batches: list[tuple[Path, list[bytes]]] = []
            moved: list[str] = []
            for file_name in file_names:
                raw = _read_json(directory / file_name)
                if not isinstance(raw, dict) or raw.get("digest") != entry_digest(raw):
                    continue  # an unreadable or edited entry stays where validate reports it
                moved.append(file_name)
                if str(raw.get("digest")) not in have:
                    line = canonical_json(raw) + b"\n"
                    if size and size + len(line) > SEGMENT_CAP:   # this part is full
                        if lines:
                            batches.append((segment, lines))
                        part = str(_part_number(segment.name) + 1).zfill(4)
                        segment = directory / f"archive-{part}.jsonl"
                        lines, size = [], 0
                    lines.append(line)
                    size += len(line)
                    have.add(str(raw.get("digest")))
            if lines:
                batches.append((segment, lines))
            for part, part_lines in batches:
                with open(part, "ab") as handle:
                    handle.write(b"".join(part_lines))
                    handle.flush()
                    os.fsync(handle.fileno())
                changed.append(part.relative_to(paths.root).as_posix())
                # report-937394d2: a segment this process wrote or created is its own, so a
                # later ``stage_written`` takes it along with the removals of the moved entries
                written = _WRITTEN.setdefault(os.path.realpath(paths.root), [])
                if f"{kind}/{part.name}" not in written:
                    written.append(f"{kind}/{part.name}")
            # removed only once the segment holds it; its signature (``signing``) goes with it
            for file_name in (n for m in moved for n in (m, m + ".sig")):
                try:
                    os.remove(directory / file_name)
                    changed.append((directory / file_name).relative_to(paths.root).as_posix())
                except OSError:
                    pass
    return changed


# --------------------------------------------------------------------------- migration


def migrate(paths: IasoPaths, *, dry_run: bool) -> MigrationReport:
    """Move every legacy JSONL line into its own entry file with exactly the line's fields
    (SR-074). A bad line (not JSON, not an object, a digest that does not match, an unusable
    kind or ``at``) refuses the whole run and writes nothing. Existing names are skipped (a
    name is a function of the digest). The legacy files are emptied, not deleted, once every
    line is present as a file; the head pointer and pack caches are rebuilt."""
    planned: list[tuple[LogStream, str, str, dict[str, Any]]] = []
    refused: list[str] = []
    lines = 0
    for stream in STREAMS:
        legacy_name = paths.log_path(stream).name
        for number, _, line in _legacy_lines(paths, stream):
            if not line.strip():
                continue
            lines += 1
            where = f"{legacy_name} line {number}"
            try:
                raw = json.loads(line)
            except ValueError:
                refused.append(f"{where}: not valid JSON")
                continue
            if not isinstance(raw, dict):
                refused.append(f"{where}: not a JSON object")
                continue
            if raw.get("digest") != entry_digest(raw):
                refused.append(f"{where}: digest does not match the entry (modified line)")
                continue
            kind = str(raw.get("kind", ""))
            if not _KIND_RE.match(kind) or stream_of(kind) != stream:
                refused.append(f"{where}: kind {kind!r} cannot be an entry of the {stream} "
                               "stream")
                continue
            file_name = migrated_name(raw)
            if file_name is None:
                refused.append(f"{where}: its time {raw.get('at')!r} cannot name an entry")
                continue
            planned.append((stream, kind, file_name, raw))
    if refused:
        return MigrationReport(lines=lines, refused=tuple(refused),
                               remaining=lines, dry_run=dry_run)
    written: list[str] = []
    skipped = 0
    seen: set[str] = set()
    with _Lock(paths):
        for _stream, kind, file_name, raw in planned:
            name = f"{kind}/{file_name}"
            target = paths.log_kind_dir(kind) / file_name
            if name in seen:  # the same line twice (a union merge): one entry
                skipped += 1
                continue
            seen.add(name)
            if target.exists():
                existing = _read_json(target)
                same = isinstance(existing, dict) and existing.get("digest") == raw.get("digest")
                if not same:
                    refused.append(f"{name}: exists with other content; its line stays")
                skipped += 1
                continue
            written.append(name)
            if not dry_run:
                try:
                    _write_new(paths, paths.log_kind_dir(kind), canonical_json(raw) + b"\n",
                               [file_name])
                except FileExistsError:
                    written.pop()
                    skipped += 1
        truncated: list[str] = []
        if not dry_run and not refused:
            for stream in STREAMS:
                path = paths.log_path(stream)
                try:
                    if path.stat().st_size == 0:
                        continue
                except OSError:
                    continue
                with open(path, "wb"):
                    pass
                truncated.append(path.name)
        if not dry_run:
            for stream in STREAMS:
                try:
                    os.remove(paths.log_pack(stream))
                except OSError:
                    pass
            try:
                os.remove(paths.log_head)
            except OSError:
                pass
            heads: dict[str, Any] = {}
            for stream in STREAMS:
                _head(paths, stream, heads)
            _write_json_atomic(paths.log_head, heads)
    remaining = lines if dry_run else legacy_count(paths)
    return MigrationReport(lines=lines, written=tuple(written), skipped=skipped,
                           refused=tuple(refused), truncated=tuple(truncated),
                           remaining=remaining, dry_run=dry_run)


def carry_local_entries(main: Path, tree: Path) -> list[str]:
    """DEC-116 (report-48c5faa0): before the worktree ``tree`` is removed, its log entries that
    exist nowhere else are copied into the main checkout's log, where the other checkouts read
    them: the owner's-words kinds and the live telemetry files. Returns the ``kind/file`` names
    copied. A file git tracks in the worktree (its branch keeps it) or that the main checkout
    already has byte for byte is left alone; nothing is staged. An entry that cannot be copied,
    or whose name the main checkout holds with other content, raises ``OSError``."""
    main = Path(main).resolve()
    tree = Path(tree).resolve()
    source, target = state_dir(tree) / "log", state_dir(main) / "log"
    if tree == main or not source.is_dir() or source.resolve() == target.resolve():
        return []
    tracked = tracked_names(tree)
    carried: list[str] = []
    for kind in sorted(OWNER_WORDS_KINDS | TELEMETRY_KINDS):
        try:
            names = sorted(os.listdir(source / kind))
        except OSError:
            continue                      # the worktree logged none of this kind
        for name in names:
            rel = f"{kind}/{name}"
            if not name.endswith(".json") or rel in tracked:
                continue
            data = (source / kind / name).read_bytes()
            try:
                _write_new(IasoPaths(main), target / kind, data, [name])   # SR-232: no replace
            except FileExistsError:
                if (target / kind / name).read_bytes() != data:
                    raise LogEntryDiffers(f"log entry {rel} differs in the main checkout") from None
                continue
            carried.append(rel)
    return carried


def tracked_names(root: Path) -> set[str]:
    """The committed entry files (``kind/file``) of the log, as ``git ls-files`` lists them."""
    import subprocess

    from iaso import timebox

    prefix = f"{state_dir(root).name}/log/"
    out = subprocess.run(["git", "ls-files", "--", prefix], cwd=root, capture_output=True,
                         text=True, encoding="utf-8", errors="replace", check=True,
                         timeout=timebox.cap(10.0)).stdout
    return {p[len(prefix):] for p in out.split("\n") if p.startswith(prefix)}


def shared_written(root: Path) -> list[str]:
    """SR-329: the uncommitted entries of shared log kinds in ``root`` that this process (the
    landing job) wrote; another session's entries wait for that session's own commit (the
    owner's answer, 2026-11-21). Local kinds are ignored by git, so they never appear."""
    import subprocess

    own = set(written_here(root))
    if not own:
        return []
    rel = f"{state_dir(root).name}/log"
    out = subprocess.run(["git", "ls-files", "-o", "--exclude-standard", "-z", "--", rel],
                         cwd=root, capture_output=True, text=True, encoding="utf-8",
                         errors="replace", check=True).stdout
    return sorted(p for p in out.split(chr(0)) if p.count("/") >= 3
                  and p.split("/")[2] in SHARED_KINDS and p in own)


def ignored(root: Path, paths: Iterable[str]) -> set[str]:
    """``paths`` the checkout's ignore rules exclude, tracked or not (SR-322 EX-5, DEC-597:
    a committed entry whose path the result ignores left git on purpose, not by loss)."""
    import subprocess

    paths = list(paths)
    if not paths:
        return set()
    out = subprocess.run(["git", "check-ignore", "--no-index", "-z", "--stdin"], cwd=root,
                         input="\0".join(paths), capture_output=True, text=True,
                         encoding="utf-8", errors="replace").stdout   # exit 1: none ignored
    return {p for p in out.split("\0") if p}


def committable(root: Path, paths: Iterable[str]) -> list[str]:
    """``paths`` without a local kind's content: never an entry or a segment of a kind in
    ``LOCAL_KINDS`` is committed, whatever git ignores or already tracks at the time, so naming
    one cannot fail the commit (SR-287 EX-16) or carry the owner's words in (SR-321). The one
    local path kept is a tracked file that is gone from disk (its removal adds no content).
    Every path outside the log and every shared kind's path, the judgment segment included, is
    kept. Only the log code knows where the log lives (DEC-195, EX-15)."""
    prefix = f"{state_dir(root).name}/log/"
    paths = list(paths)
    local = {p for p in paths if p.startswith(prefix) and p.count("/") >= 3
             and p.split("/")[2] in LOCAL_KINDS}
    known = {prefix + n for n in tracked_names(root)}
    return untracked_telemetry_out(root, [
        p for p in paths if p not in local or (p in known and not (Path(root) / p).exists())])


def untracked_telemetry_out(root: Path, paths: Iterable[str]) -> list[str]:
    """``paths`` without the telemetry entry files git does not track (ignored: naming them
    would fail ``git add`` and ``git commit``)."""
    paths = list(paths)
    prefix = f"{state_dir(root).name}/log/"

    def loose(p: str) -> bool:
        parts = p.split("/")
        return (len(parts) == 4 and p.startswith(prefix) and parts[2] in TELEMETRY_KINDS
                and not is_segment(parts[3]))

    if not any(loose(p) for p in paths):
        return paths
    known = {prefix + n for n in tracked_names(root)}
    return [p for p in paths if p in known or not loose(p)]


def stage(root: Path, changed: Iterable[str]) -> None:
    """``git add -A`` of the paths ``archive`` returned (segments written, files removed).
    Nothing else is staged."""
    # a local kind's entry is never staged (SR-321, SR-287 EX-16), nor an ignored telemetry file
    changed = [c for c in changed if not (c.startswith(f"{state_dir(root).name}/log/")
                                          and c.split("/")[2] in LOCAL_KINDS)]
    changed = untracked_telemetry_out(root, changed)
    if not changed:
        return
    import subprocess

    done = subprocess.run(["git", "add", "-A", "--pathspec-from-file=-", "--pathspec-file-nul"],
                          cwd=root, input="\0".join(changed), env={**os.environ,
                          "GIT_LITERAL_PATHSPECS": "1"}, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if done.returncode:
        raise RuntimeError(f"git add: {done.stderr.strip()[:200]}")


def untracked_own(tree: Path, status_line: str) -> bool:
    """Is this ``git status --porcelain`` line an untracked log or cache file of ``tree``:
    iaso's own output, not uncommitted work?"""
    own = IasoPaths(tree)
    skip = tuple(p.relative_to(tree).as_posix() + "/" for p in (own.log_dir, own.cache))
    return status_line.startswith("?? ") and status_line[3:].startswith(skip)


def full_runs_of_every_checkout(paths: Any, marker: bytes = rb'"full"\s*:\s*true'
                                ) -> Iterator[LogEntry]:
    """The full runs in the test-run logs of this checkout and the repository's others, newest
    first by entry name, read-only (report-d188e19d: the merge check counts a branch worktree's
    run of the tree it merges). An entry's bytes are tried before it is parsed, as these
    logs run to hundreds of megabytes; an entry two checkouts share is read once, and one whose
    digest does not hold is left out. ``marker``: the bytes that pick the runs (another kind of
    run: a covering run that extends a full one, ``fullrun.run_delta``)."""
    is_full = re.compile(marker)
    names: dict[str, Path] = {}
    for root in (paths.root, *sibling_roots(paths)):   # every one: not capped at SIBLING_MAX
        folder = IasoPaths(root).log_kind_dir("test-run")
        try:
            found = [name for name in os.listdir(folder) if name.endswith(".json")]
        except OSError:
            continue
        for name in found:
            names.setdefault(name, folder)
    for name in sorted(names, reverse=True):
        try:
            data = _read_file(str(names[name] / name))
        except OSError:
            continue
        if not is_full.search(data):
            continue
        raw = _parse_entry(data)
        if raw is not None and raw.get("digest") == entry_digest(raw):
            yield _to_entry("evidence", raw, -1, f"test-run/{name}")
