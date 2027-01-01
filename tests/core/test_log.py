"""K3: append-only, hash-chained logs (spec 5.7), one file per entry (SP6 6)."""

from __future__ import annotations

import json
import shutil
import sys
import threading
import time
from pathlib import Path

import pytest
from logutil import entries as log_entries
from logutil import entry_files, legacy_entry, tamper, write_legacy

from iaso import log
from iaso.paths import IasoPaths

pytestmark = pytest.mark.sr("SR-232")


@pytest.fixture
def paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> IasoPaths:
    monkeypatch.delenv("IASO_AGENT_SESSION", raising=False)
    p = IasoPaths(tmp_path)
    p.log_dir.mkdir(parents=True)
    return p


def test_append_chains_prev_digest(paths: IasoPaths) -> None:
    first = log.append(paths, "events", "repin", {"a": 1})
    second = log.append(paths, "events", "approval", {"b": 2})
    assert first.prev is None
    assert second.prev == first.digest
    assert first.digest.startswith("sha256:")
    raw = log_entries(paths.root, "events")
    assert [r["kind"] for r in raw] == ["repin", "approval"]
    assert raw[1]["prev"] == raw[0]["digest"]
    on_disk = json.loads((paths.log_dir / first.name).read_text(encoding="utf-8"))
    assert set(on_disk) == {"v", "kind", "at", "marker", "payload", "prev", "digest"}
    assert log.verify_chain(paths, "events") == []


def test_digest_detects_modified_line(paths: IasoPaths) -> None:
    log.append(paths, "events", "approval", {"records": [{"id": "SR-001"}]})
    log.append(paths, "events", "repin", {})
    name = tamper(paths.root, "events", 0, lambda t: t.replace("SR-001", "SR-002"))
    problems = log.verify_chain(paths, "events")
    assert any("digest" in p and p.startswith(name) for p in problems)


def test_missing_prev_not_reported(paths: IasoPaths) -> None:
    entries = [log.append(paths, "events", "repin", {"i": i}) for i in range(3)]
    (paths.log_dir / entries[1].name).unlink()
    problems = log.verify_chain(paths, "events")
    assert problems == []  # DEC-224: a prev naming no entry here is not an error


def test_reordered_legacy_lines_are_no_error(paths: IasoPaths) -> None:  # SR-322, DEC-234
    first = legacy_entry("repin", {"i": 0}, None)
    second = legacy_entry("repin", {"i": 1}, first["digest"])
    third = legacy_entry("repin", {"i": 2}, second["digest"])
    write_legacy(paths.root, "events", [second, first, third])
    assert log.verify_chain(paths, "events") == []


def test_union_merged_fork_accepted(paths: IasoPaths, tmp_path: Path) -> None:
    """Two branches that each appended: their entry files sit side by side after the merge,
    the chain forks, and every prev still resolves."""
    log.append(paths, "events", "repin", {"base": True})
    base_files = set(entry_files(paths.root))
    snapshot = tmp_path / "base-log"
    shutil.copytree(paths.log_dir, snapshot)
    branch_a = log.append(paths, "events", "repin", {"branch": "a"})
    a_file = (paths.log_dir / branch_a.name).read_bytes()
    shutil.rmtree(paths.log_dir)
    shutil.copytree(snapshot, paths.log_dir)
    paths.log_head.unlink()
    branch_b = log.append(paths, "events", "repin", {"branch": "b"})
    (paths.log_dir / branch_a.name).write_bytes(a_file)  # the merge brings a's file
    assert branch_a.prev == branch_b.prev
    assert set(entry_files(paths.root)) == base_files | {branch_a.name, branch_b.name}
    assert log.verify_chain(paths, "events") == []
    after = log.append(paths, "events", "repin", {"after": True})
    assert after.prev == branch_b.digest
    assert log.verify_chain(paths, "events") == []


def test_concurrent_appends_do_not_interleave(paths: IasoPaths) -> None:
    failed: list[BaseException] = []

    def worker(n: int) -> None:
        try:
            for i in range(10):
                log.append(paths, "events", "repin", {"worker": n, "i": i, "pad": "x" * 200})
        except BaseException as exc:  # a writer that gives up reads as its error, not a count
            failed.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert failed == []
    entries = log_entries(paths.root, "events")
    assert len(entries) == 40 and len(entry_files(paths.root)) == 40
    assert log.verify_chain(paths, "events") == []
    digests = [e["digest"] for e in entries]
    assert [e["prev"] for e in entries[1:]] == digests[:-1]
    assert not paths.lock.exists()


def _held_lock(paths: IasoPaths) -> None:
    """The lock as a live writer of this process holds it: not stale, holder alive."""
    import os

    paths.cache.mkdir(parents=True, exist_ok=True)
    paths.lock.write_text(str(os.getpid()), encoding="utf-8")


def test_append_waits_for_a_holder_past_two_seconds(paths: IasoPaths) -> None:
    """report-616b17c3: on a busy machine a writer holds the lock past 2 s; the next append
    waits for it and keeps its entry."""
    import time

    _held_lock(paths)
    release = threading.Timer(2.5, paths.lock.unlink)
    began = time.monotonic()
    release.start()
    try:
        log.append(paths, "events", "repin", {"i": 0})
    finally:
        release.cancel()
    assert time.monotonic() - began >= 2.4
    assert [e["payload"]["i"] for e in log_entries(paths.root, "events")] == [0]
    assert not paths.lock.exists()


def _passed_on(paths: IasoPaths, stop: threading.Event) -> threading.Thread:
    """The lock goes from one live writer to the next, never free in between."""
    import os

    def run() -> None:
        n = 0
        while not stop.wait(0.05):
            n += 1
            new = paths.cache / f"next-{n}"
            new.write_text(str(os.getpid()), encoding="utf-8")
            os.replace(new, paths.lock)
        paths.lock.unlink()

    _held_lock(paths)
    thread = threading.Thread(target=run)
    thread.start()
    return thread


@pytest.mark.skipif(sys.platform == "win32", reason="an open lock file is not replaced there")
def test_a_writer_waits_on_while_the_lock_changes_hands_and_not_for_ever(
        paths: IasoPaths, monkeypatch: pytest.MonkeyPatch) -> None:
    """vm-run.wslp, 2026-12-30: on a slow disk the entries of the others alone outlasted the
    wait, and the entry was lost; a lock one writer keeps still ends it (the tests around)."""
    monkeypatch.setattr(log, "LOCK_WAIT_S", 0.4)
    stop = threading.Event()
    thread = _passed_on(paths, stop)
    threading.Timer(1.5, stop.set).start()
    log.append(paths, "events", "repin", {"i": 0})
    thread.join()
    assert [e["payload"]["i"] for e in log_entries(paths.root, "events")] == [0]
    monkeypatch.setattr(log, "LOCK_LIMIT_S", 0.8)
    stop = threading.Event()
    thread = _passed_on(paths, stop)
    try:
        with pytest.raises(log.LogLockTimeout):
            log.append(paths, "events", "repin", {"i": 1})
    finally:
        stop.set()
        thread.join()
    _held_lock(paths)       # one holder that keeps it: the short wait, not the long limit
    monkeypatch.setattr(log, "LOCK_LIMIT_S", 60.0)
    began = time.monotonic()
    with pytest.raises(log.LogLockTimeout):
        log.append(paths, "events", "repin", {"i": 2})
    assert time.monotonic() - began < 10


def test_a_holder_that_lost_a_stale_lock_leaves_the_new_holders_lock(paths: IasoPaths) -> None:
    import os
    import time

    slow = log._Lock(paths)
    slow.__enter__()
    old = time.time() - 60
    os.utime(paths.lock, (old, old))          # held past LOCK_STALE_S: a waiter takes it over
    with log._Lock(paths):
        slow.__exit__(None, None, None)
        assert paths.lock.exists()            # the new holder keeps its lock
    assert not paths.lock.exists()


def test_under_a_hook_time_limit_the_wait_ends_with_the_time_left(paths: IasoPaths) -> None:
    import time

    from iaso import timebox

    _held_lock(paths)
    began = time.monotonic()
    with timebox.until(0.2), pytest.raises(log.LogLockTimeout):
        log.append(paths, "events", "repin", {})
    assert time.monotonic() - began < 2.0
    assert log_entries(paths.root, "events") == []


def test_a_full_disk_without_hard_links_leaves_no_cut_off_entry(
        paths: IasoPaths, monkeypatch: pytest.MonkeyPatch) -> None:
    """SR-320 EX-11: a copy that fails on a full disk leaves nothing a later copy would read as
    a different entry."""
    import errno
    import os

    fsync, calls = os.fsync, []

    def no_link(*_args: object) -> None:
        raise OSError(errno.EPERM, "no hard links here")

    def full(fd: int) -> None:
        calls.append(fd)
        if len(calls) > 1:                 # the temporary file is written, the entry is not
            raise OSError(errno.ENOSPC, "No space left on device")
        fsync(fd)

    monkeypatch.setattr(os, "link", no_link)
    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(OSError):
        log._write_new(paths, paths.log_dir / "prompt", b"{}", ["a.json"])
    assert not (paths.log_dir / "prompt" / "a.json").exists()


def test_read_kinds_streams_and_legacy_offset(paths: IasoPaths) -> None:
    log.append(paths, "events", "repin", {"i": 0})
    log.append(paths, "events", "approval", {"i": 1})
    log.append(paths, "evidence", "test-run", {"i": 2})
    entries = list(log.read(paths, "events"))
    assert [e.payload["i"] for e in entries] == [0, 1]
    assert all(e.offset == -1 and e.name for e in entries)
    assert [e.kind for e in log.read(paths, "events", kinds=["approval"])] == ["approval"]
    assert [e.stream for e in log.read(paths, "evidence")] == ["evidence"]
    assert list(log.read(IasoPaths(paths.root / "nowhere"), "events")) == []
    # legacy lines keep their byte offsets for since_offset during the transition
    shutil.rmtree(paths.log_dir)
    one = legacy_entry("repin", {"i": 0}, None)
    two = legacy_entry("approval", {"i": 1}, one["digest"])
    write_legacy(paths.root, "events", [one, two])
    legacy = list(log.read(paths, "events"))
    assert legacy[0].offset == 0 and legacy[1].offset > 0
    assert legacy[1].name == "events.jsonl:2"
    assert [e.payload["i"] for e in log.read(paths, "events",
                                             since_offset=legacy[1].offset)] == [1]


def test_marker_recorded(paths: IasoPaths, monkeypatch: pytest.MonkeyPatch) -> None:
    assert log.append(paths, "events", "repin", {}).marker == "none"
    monkeypatch.setenv("IASO_AGENT_SESSION", "claude-code")
    assert log.append(paths, "events", "repin", {}).marker == "claude-code"
    assert log_entries(paths.root, "events")[1]["marker"] == "claude-code"


def test_stale_lock_is_removed(paths: IasoPaths) -> None:
    import os
    import time

    paths.cache.mkdir(parents=True, exist_ok=True)
    paths.lock.write_text("stale", encoding="utf-8")
    old = time.time() - 60
    os.utime(paths.lock, (old, old))
    log.append(paths, "events", "repin", {})
    assert not paths.lock.exists()


def test_lock_of_dead_holder_is_taken_over_at_once(paths: IasoPaths) -> None:
    import subprocess
    import sys

    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    paths.cache.mkdir(parents=True, exist_ok=True)
    paths.lock.write_text(str(proc.pid), encoding="utf-8")  # fresh mtime, holder gone
    log.append(paths, "events", "repin", {})
    assert not paths.lock.exists()
