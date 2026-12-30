"""SR-393: the loops the band counts and its pane lists. ``iaso mod loops`` answers what
``iaso loops --json`` does, with the one change stamp's path; the windows share one list."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from iaso import cli
from iaso.understand import cmd_intent, loops
from mod.helpers import run_mod

pytestmark = pytest.mark.sr("SR-393")


@pytest.fixture(autouse=True)
def seams(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test runs `claude`: no session is running."""
    monkeypatch.setattr(loops, "claude_sessions", lambda: {})


def _files(root: Path) -> dict[str, int]:
    return {p.as_posix(): p.stat().st_mtime_ns for p in root.rglob("*")
            if p.is_file() and ".git/objects" not in p.as_posix()}


def test_mod_loops_answers_the_listing(repo: Path, monkeypatch, capsys) -> None:
    cmd_intent.open_loop(repo, "sess", "sha256:" + "a" * 64)
    before = _files(repo)
    code, answer, _ = run_mod(monkeypatch, capsys, repo, "loops", stdin={})
    assert code == 0 and answer["stamp"].endswith("iaso-loops.stamp")
    assert [r["kind"] for r in answer["rows"]] == ["intent"] and answer["idle"] == 1
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    cli.main(["loops", "--root", str(repo), "--json"])
    assert answer == json.loads(capsys.readouterr().out)
    after = _files(repo)
    assert after.pop((repo / ".git" / loops.SHARED).as_posix())    # the list the windows share
    assert after == before


def test_the_windows_share_one_list_until_the_stamp_moves_or_it_is_old(
        repo: Path, monkeypatch) -> None:
    cmd_intent.open_loop(repo, "sess", "sha256:" + "a" * 64)
    made: list[int] = []
    real = loops.listing
    monkeypatch.setattr(loops, "listing", lambda root: made.append(1) or real(root))
    first = loops.shared(repo)
    assert loops.shared(repo) == first and len(made) == 1
    cmd_intent.open_loop(repo, "other", "sha256:" + "b" * 64)      # moves the stamp
    assert len(loops.shared(repo)["rows"]) == 2 and len(made) == 2
    monkeypatch.setattr(loops, "SHARED_S", -1)
    loops.shared(repo)
    assert len(made) == 3
    (repo / ".git" / loops.SHARED).write_text("{", "utf-8")
    assert len(loops.shared(repo)["rows"]) == 2 and len(made) == 4
