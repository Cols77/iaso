"""SR-740: iaso's hooks and worker run outside a host's sandbox; a link that a program in it
leaves in iaso's folder never takes their writes out of the project."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path

import pytest

from iaso.api import open_core
from iaso.hosts.claude_code import session_start
from iaso.hosts.claude_code.hookio import no_links_out
from iaso.paths import drop_links_out, state_dir
from iaso.understand import files, worker

pytestmark = [pytest.mark.sr("SR-740"),
              pytest.mark.skipif(os.name == "nt", reason="a link needs a right there")]


@pytest.fixture
def links(repo: Path, tmp_path: Path) -> tuple[Path, Path]:
    """Every kind of link out, to a folder and a file whose content must stay."""
    out, top = tmp_path / "out", state_dir(repo)
    out.mkdir()
    (out / "config.json").write_text("mine", encoding="utf-8")
    (out / "errors.log").write_text("mine", encoding="utf-8")
    (top / "session" / "s" / "x").mkdir(parents=True, exist_ok=True)
    for name in ("cache", "session/s/jobs", "log/prompt"):
        place = top / name
        if place.is_dir():
            place.rename(tmp_path / place.name)
        place.parent.mkdir(exist_ok=True)
        place.symlink_to(out)
    (top / "session" / "errors.log").unlink(missing_ok=True)
    (top / "session" / "errors.log").symlink_to(out / "errors.log")
    (top / "session" / "s" / "later").symlink_to(tmp_path / "not-made-yet")
    (top / "kept").symlink_to(repo)
    return repo, out


def _untouched(out: Path) -> bool:
    return sorted(p.name for p in out.iterdir()) == ["config.json", "errors.log"] and all(
        p.read_text(encoding="utf-8") == "mine" for p in out.iterdir())


def test_each_link_out_goes_and_what_it_led_to_stays(links: tuple[Path, Path]) -> None:
    repo, out = links
    assert sorted(line.split(" -> ")[0] for line in drop_links_out(repo, "s")) == [
        ".iaso/cache", ".iaso/log/prompt", ".iaso/session/errors.log", ".iaso/session/s/jobs",
        ".iaso/session/s/later"]
    assert drop_links_out(repo, "s") == [] and (state_dir(repo) / "kept").is_symlink()
    assert _untouched(out)


@pytest.fixture
def codex(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IASO_HOST", "codex")


@pytest.mark.parametrize("sandbox", [None, False, True])
def test_in_claude_code_only_with_its_sandbox_on(
        links: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
        sandbox: bool | None) -> None:
    """Without one the agent can write anywhere itself, and the link may be the owner's."""
    repo, _out = links
    monkeypatch.setenv("IASO_HOST", "claude-code")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    (tmp_path / "claude").mkdir()
    settings = {} if sandbox is None else {"sandbox": {"enabled": sandbox}}
    (tmp_path / "claude" / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    (repo / ".claude").mkdir(exist_ok=True)     # the agent's own word for off counts for nothing
    (repo / ".claude" / "settings.json").write_text('{"sandbox": {"enabled": false}}', "utf-8")
    no_links_out(repo, "s")
    assert (state_dir(repo) / "cache").is_symlink() is not (sandbox is True)


@pytest.mark.usefixtures("codex")
def test_a_hook_writes_nothing_through_a_link_and_says_it_is_gone(
        links: tuple[Path, Path]) -> None:
    repo, out = links
    data = json.dumps({"session_id": "s", "hook_event_name": "SessionStart", "cwd": str(repo)})
    assert session_start.main(stdin=io.StringIO(data), stdout=io.StringIO(), root=repo) == 0
    assert _untouched(out) and not (state_dir(repo) / "cache").is_symlink()
    (said,) = [line for line in files.read_json(
        files.session_dir(repo, "s") / "agent_notes.json") if "led out of this project" in line]
    assert f".iaso/cache -> {out}" in said       # so it can be put back


@pytest.mark.usefixtures("codex")
def test_the_worker_looks_again_before_each_round(links: tuple[Path, Path]) -> None:
    repo, out = links
    worker.run_loop(open_core(repo), "s")
    assert _untouched(out) and not (state_dir(repo) / "session/s/jobs").is_symlink()
