"""SR-376: iaso brief, status and show answer from the live entries; no command reads an
archive segment unless it validates the chain or judges a record."""

from __future__ import annotations

import builtins
from pathlib import Path

import pytest
from core.test_log_compaction import compact, put, segment, superseding

from iaso import cli, log

pytestmark = pytest.mark.sr("SR-376")


@pytest.fixture
def opened(repo: Path, write_record, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """A repository whose old judgment entries sit in the archive segment, and the list of
    every read of a segment from here on."""
    superseding(repo, write_record)
    for n in range(5):
        put(repo, "judgment", {"subject": "SR-001", "n": n})
    put(repo, "judgment", {"subject": "SR-002"}, at="2026-10-25T10:00:00Z")
    compact(repo)
    assert len(segment(repo, "judgment")) == 5
    seen: list[str] = []
    real_bytes, real_text, real_open = Path.read_bytes, Path.read_text, builtins.open

    def note(path: object) -> None:
        if str(path).endswith(log.SEGMENT):
            seen.append(str(path))

    def read_bytes(self: Path, *a, **k):
        note(self)
        return real_bytes(self, *a, **k)

    def read_text(self: Path, *a, **k):
        note(self)
        return real_text(self, *a, **k)

    def open_(file, *a, **k):
        note(file)
        return real_open(file, *a, **k)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    monkeypatch.setattr(Path, "read_text", read_text)
    monkeypatch.setattr(builtins, "open", open_)
    return seen


@pytest.mark.parametrize("argv", [["brief"], ["status"], ["status", "--json"],
                                  ["show", "SR-002"]])
def test_brief_status_and_show_open_no_archive_segment(
        repo: Path, opened: list[str], argv: list[str], capsys) -> None:
    assert cli.main([*argv, "--root", str(repo)]) == 0
    assert capsys.readouterr().out
    assert opened == []
    assert log.LIVE_ONLY is False            # the switch is the command's own, and is put back


def test_validate_still_reads_through_the_segment(repo: Path, opened: list[str]) -> None:
    cli.main(["validate", "--root", str(repo)])
    assert opened
