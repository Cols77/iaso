"""report-cffe5cf9: a kind's archive segment is a row of capped parts. The compaction appended
every entry to one committed ``archive.jsonl`` for ever (94 MB for test-run; a git host refuses
a file above 100 MB); now it starts ``archive-0002.jsonl``, ``archive-0003.jsonl`` ... before a
part would pass the cap, and every reader reads through all the parts."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from iaso import log
from iaso.api import open_core
from iaso.normalize import canonical_json

pytestmark = pytest.mark.sr("SR-287")

KIND = "judgment"


def put(root: Path, number: int) -> dict[str, Any]:
    """Write one entry file as ``log.append`` would; every entry's line has the same length."""
    at = f"2026-10-01T10:00:{number:02d}Z"
    entry: dict[str, Any] = {"v": 1, "kind": KIND, "at": at, "marker": "none",
                             "payload": {"n": f"{number:03d}"}, "prev": None}
    entry["digest"] = log.entry_digest(entry)
    stamp = at.replace("-", "").replace(":", "").rstrip("Z")
    folder = root / ".iaso" / "log" / KIND
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{stamp}.{number:06d}Z-{entry['digest'][7:15]}.json").write_bytes(
        canonical_json(entry) + b"\n")
    return entry


def archive_live(root: Path) -> list[str]:
    folder = root / ".iaso" / "log" / KIND
    return log.archive(open_core(root).paths,
                       [f"{KIND}/{p.name}" for p in folder.glob("*.json")])


def parts(root: Path) -> dict[str, bytes]:
    folder = root / ".iaso" / "log" / KIND
    return {p.name: p.read_bytes() for p in sorted(folder.glob("*.jsonl"))}


def test_the_archive_never_grows_a_file_past_the_cap(repo: Path,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    first = [put(repo, n) for n in range(1, 6)]
    line = len(canonical_json(first[0]) + b"\n")
    cap = line * 2 + line // 2                      # two entries fit in a part, three do not
    monkeypatch.setattr(log, "SEGMENT_CAP", cap, raising=False)

    changed = archive_live(repo)

    after_first = parts(repo)
    assert list(after_first) == ["archive-0002.jsonl", "archive-0003.jsonl", "archive.jsonl"]
    assert all(len(data) <= cap for data in after_first.values())
    assert [len(after_first[n].splitlines()) for n in
            ("archive.jsonl", "archive-0002.jsonl", "archive-0003.jsonl")] == [2, 2, 1]
    assert {p for p in changed if p.endswith(".jsonl")} == {
        f".iaso/log/{KIND}/{name}" for name in after_first}   # every part written is named
    assert not list((repo / ".iaso" / "log" / KIND).glob("*.json"))

    # a later compaction fills the last part and goes on in a new one; a full part is not touched
    second = [put(repo, n) for n in range(6, 9)]
    archive_live(repo)
    after_second = parts(repo)
    assert list(after_second) == ["archive-0002.jsonl", "archive-0003.jsonl",
                                  "archive-0004.jsonl", "archive.jsonl"]
    assert all(len(data) <= cap for data in after_second.values())
    assert after_second["archive.jsonl"] == after_first["archive.jsonl"]
    assert after_second["archive-0002.jsonl"] == after_first["archive-0002.jsonl"]

    # every reader reads through all the parts, each entry once
    wanted = sorted(e["digest"] for e in [*first, *second])
    core = open_core(repo)
    read = [e for s in log.STREAMS for e in core.log_read(s) if e.kind == KIND]
    assert sorted(e.digest for e in read) == wanted
    by_kind = [e for s in log.STREAMS for e in log.read_kinds(core.paths, s, {KIND})]
    assert sorted(e.digest for e in by_kind) == wanted
    assert {e.name.split(":")[0] for e in by_kind} == {f"{KIND}/{n}" for n in after_second}
    latest = [log.last_of(core.paths, s, {KIND}, lambda e: True) for s in log.STREAMS]
    assert [e.digest for e in latest if e is not None] == [second[-1]["digest"]]
    assert not [p for s in log.STREAMS for p in log.verify_chain(core.paths, s)]

    # an entry a part already keeps is not appended again
    again = put(repo, 3)
    assert again["digest"] == first[2]["digest"]
    archive_live(repo)
    assert parts(repo) == after_second


def test_a_part_already_past_the_cap_is_left_and_a_new_one_started(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The 94 MB segment of the report: it stops growing, the next entries start a new part."""
    for n in range(1, 4):
        put(repo, n)
    archive_live(repo)                                   # under the real cap: one part
    before = parts(repo)
    assert list(before) == ["archive.jsonl"]
    monkeypatch.setattr(log, "SEGMENT_CAP", len(before["archive.jsonl"]) - 1, raising=False)

    put(repo, 4)
    archive_live(repo)

    after = parts(repo)
    assert after["archive.jsonl"] == before["archive.jsonl"]
    assert list(after) == ["archive-0002.jsonl", "archive.jsonl"]
    assert len(after["archive-0002.jsonl"].splitlines()) == 1


def test_a_sound_part_is_checked_once_and_any_change_to_it_is_seen(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entries = [put(repo, n) for n in range(1, 4)]
    archive_live(repo)
    paths, read = open_core(repo).paths, []
    real = log.entry_digest
    monkeypatch.setattr(log, "entry_digest", lambda e: read.append(1) or real(e))
    assert log.verify_chain(paths, "events") == [] and len(read) == 3
    assert log.verify_chain(paths, "events") == [] and len(read) == 3     # not read again

    part = repo / ".iaso" / "log" / KIND / "archive.jsonl"
    good, stat = part.read_bytes(), part.stat()
    part.write_bytes(good.replace(b'"n":"002"', b'"n":"009"'))      # same size, same time
    os.utime(part, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    for _ in range(2):      # a damaged part is never taken for sound
        assert log.verify_chain(paths, "events") == [
            f"{KIND}/archive.jsonl line 2: digest {entries[1]['digest'][:19]} does not match "
            "the entry (modified entry)"]
    part.write_bytes(good)
    assert log.verify_chain(paths, "events") == []


def test_the_shared_read_leaves_the_bulk_out_and_a_named_kind_comes_alone(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for n in range(1, 4):
        put(repo, n)
    core = open_core(repo)
    core.log_append("events", "rejection", {"records": []})
    assert [e.kind for e in core.events()] == ["rejection"]
    assert len(core.events_of([KIND])) == 3             # also once the others are held
    everything = list(core.log_read("events"))
    monkeypatch.setattr(log, "_all_entries", lambda *_a: pytest.fail("the whole log was read"))
    for kind in (KIND, "rejection"):
        assert list(core.log_read("events", [kind])) == [e for e in everything if e.kind == kind]


def test_a_line_without_the_wanted_text_is_not_read(repo: Path,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    for n in range(1, 4):
        put(repo, n)
    archive_live(repo)
    core, parsed, real = open_core(repo), [], log._parse_entry
    monkeypatch.setattr(log, "_parse_entry", lambda line: parsed.append(1) or real(line))
    list(core.log_read("events", [KIND]))   # its order is known: only payloads are read from here
    parsed.clear()
    got = list(core.log_read("events", [KIND], having=['"002"', '"003"']))
    assert [e.payload["n"] for e in got] == ["002", "003"] and len(parsed) == 2
