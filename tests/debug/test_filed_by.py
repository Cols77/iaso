"""SR-507 (INT-155): every debug case records who filed it, ``owner`` (the owner's own words),
``agent`` (an agent's flag) or ``hook`` (opened by iaso itself); ``iaso debug`` and the case
file show it; a case file without it reads as ``unknown``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from iaso import debug
from iaso.hosts.claude_code import hookio

pytestmark = pytest.mark.sr("SR-507")


def _row(repo: Path, case_id: str) -> dict:
    return next(r for r in debug.all_cases(repo) if r["id"] == case_id)


def test_ex1_an_agents_flag_is_filed_by_agent(repo: Path) -> None:
    case_id = debug.flag(repo, "add returns the difference")
    assert _row(repo, case_id)["filed_by"] == "agent"


def test_ex2_the_owners_own_words_are_filed_by_owner(repo: Path) -> None:
    case_id = debug.flag(repo, "the band shows no loop", by="owner")
    assert _row(repo, case_id)["filed_by"] == "owner"


def test_ex2_the_report_command_files_the_owners_words_with_owner(repo: Path, capsys) -> None:
    debug.run("debug", ["--root", str(repo), "report", "--owner", "the band shows no loop"])
    debug.run("debug", ["--root", str(repo), "report", "my own finding"])
    by = {r["detail"]: r["filed_by"] for r in debug.all_cases(repo) if r["kind"] == "report"}
    assert by == {"the band shows no loop": "owner", "my own finding": "agent"}


def test_ex3_a_failed_hook_is_filed_by_hook(repo: Path) -> None:
    debug.hook_error(repo, "stop", "Traceback\nValueError: boom")
    [row] = [r for r in debug.all_cases(repo) if r["kind"] == "hook-error"]
    assert row["filed_by"] == "hook"


def test_ex3_the_hook_io_opener_files_by_hook(repo: Path) -> None:
    hookio._open_case(repo, "prompt", "ValueError: boom")
    [row] = [r for r in debug.all_cases(repo) if r["kind"] == "hook-error"]
    assert row["filed_by"] == "hook"


def test_iaso_debug_shows_who_filed_each_case_and_an_old_case_reads_unknown(
        repo: Path, capsys) -> None:
    debug.hook_error(repo, "stop", "ValueError: boom")
    old = debug.state_dir(repo).joinpath(*debug.STORE, "hook-old.json")
    old.write_text(json.dumps({"id": "hook-old", "kind": "hook-error", "target": "stop",
                               "detail": "old failure", "state": "open"}), encoding="utf-8")
    debug.run("debug", ["--root", str(repo)])
    out = capsys.readouterr().out
    assert "filed by hook" in out and "filed by unknown" in out
