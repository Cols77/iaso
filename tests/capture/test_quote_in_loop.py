"""SR-208: inside an open loop a quote counts for that loop's own request; the agent does not
choose another. Benchmark round lean, 2027-01-02: an intent written with no request was never
approved and nobody was told; later the agent looked for a request by itself and took an old one."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from capture_helpers import log_prompt, run

from iaso.api import open_core
from iaso.understand import cmd_intent, files

pytestmark = pytest.mark.sr("SR-208")

ASKED = "add a pow function to calc"
LATER = "and let it take negative numbers"
BEFORE = "add a sqrt function to calc"


@pytest.fixture
def loop(repo: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """This session's open loop; the digest of its request."""
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "test-session")
    log_prompt(repo, BEFORE, at="2026-10-06T09:00:00Z")
    digest = log_prompt(repo, ASKED, at="2026-10-06T10:00:00Z")
    path = cmd_intent.open_loop(repo, "test-session", digest)
    files.write_json_atomic(path, {**files.read_json(path), "opened_at": "2026-10-06T10:00:01Z"})
    log_prompt(repo, LATER, at="2026-10-06T10:05:00Z")
    return digest


def intent(repo: Path, quote: str, *more: str) -> int:
    return run(repo, "intent", "--quote", quote, "--readback", "calc gets it", *more)


def held(repo: Path) -> list[str]:
    return [str(r.fields.get("prompt") or "") for r in open_core(repo).index().values()
            if r.kind == "intent"]


def short(digest: str) -> str:
    return digest.removeprefix("sha256:")[:16]


def test_a_quote_with_no_request_counts_for_the_loops_own(
        repo: Path, loop: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert intent(repo, ASKED) == 0
    assert "quote not checked" not in capsys.readouterr().out
    assert held(repo) == [short(loop)]


def test_words_the_request_does_not_hold_are_refused(
        repo: Path, loop: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert intent(repo, "add a log function") != 0
    assert "not a verbatim part" in capsys.readouterr().err
    assert held(repo) == []


def test_a_request_from_before_the_loop_is_refused_and_the_right_one_named(
        repo: Path, loop: str, capsys: pytest.CaptureFixture[str]) -> None:
    import hashlib

    old = "sha256:" + hashlib.sha256(BEFORE.encode()).hexdigest()
    assert intent(repo, BEFORE, "--prompt", old) != 0
    assert loop in capsys.readouterr().err
    other = log_prompt(repo, "make it blue", at="2026-10-06T11:00:00Z", session="another")
    assert intent(repo, "make it blue", "--prompt", other) != 0     # of another session's work
    assert held(repo) == []


def test_a_message_sent_in_the_loop_counts_too(repo: Path, loop: str) -> None:
    later = log_prompt(repo, LATER, at="2026-10-06T10:05:00Z")
    assert intent(repo, LATER, "--prompt", later) == 0
    assert held(repo) == [short(later)]


def test_a_short_answer_is_kept_unchecked_as_before(
        repo: Path, loop: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert intent(repo, "yes", "--question", "Should pow take floats?") == 0
    assert "quote not checked" in capsys.readouterr().out


def test_a_capture_takes_the_loops_request_too(repo: Path, loop: str, tmp_path: Path) -> None:
    doc = tmp_path / "doc.json"
    doc.write_text(json.dumps({
        "intent": {"title": "Pow", "quote": ASKED, "readback": "calc gets pow"},
        "requirements": [{"title": "Pow raises", "statement": "calc has pow.", "examples": [
            {"given": "2 and 3", "when": "pow runs", "then": "it returns 8",
             "quote": "a pow function"}]}]}), encoding="utf-8")
    assert run(repo, "capture", "--file", str(doc)) == 0
    assert held(repo) == [short(loop)]
    (sr,) = [r for r in open_core(repo).index().values() if r.kind == "requirement"]
    assert sr.fields["examples"][0]["prompt"] == short(loop)


def test_outside_a_loop_nothing_changes(
        repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "test-session")
    log_prompt(repo, ASKED)
    assert intent(repo, ASKED) == 0
    assert "quote not checked" in capsys.readouterr().out
    assert held(repo) == [""]
