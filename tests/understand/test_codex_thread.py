"""SR-439: a Codex $iaso-intent opens the current thread's loop, never another session's."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from capture.capture_helpers import log_prompt

from iaso.api import open_core
from iaso.cliutil import EXIT_FINDINGS
from iaso.stale import SESSION_ENV
from iaso.understand import clarify, cmd_intent, hooks, read, typed, worker

pytestmark = pytest.mark.sr("SR-439")

THREAD = "01a1bf49-bca0-7973-8a1c-dad67830ff3b"
WORDS = "add multiply next to add"
NO_GAP = {"intent": "yes", "topic": "multiply", "gap": False, "gaps": []}


def test_codex_skill_spelling_is_the_intent_command() -> None:
    assert typed.parse("$iaso-intent " + WORDS) == typed.Typed("intent", words=WORDS)
    assert clarify.commanded_words("$iaso-clarify " + WORDS) == WORDS
    assert clarify.commanded_words("$iaso:iaso-clarify " + WORDS) == WORDS
    assert typed.parse("$iaso-intents " + WORDS) is None
    assert typed.parse("$iaso:iaso-intents " + WORDS) is None
    assert typed.parse("$other:iaso-intent " + WORDS) is None
    assert typed.parse("see $iaso:iaso-intent " + WORDS) is None


@pytest.mark.parametrize("spelling", ["$iaso-intent", "$iaso:iaso-intent"])
def test_ex1_the_thread_id_picks_this_threads_request(repo: Path, engine_standins: Any,
                                                      monkeypatch: pytest.MonkeyPatch,
                                                      spelling: str) -> None:
    for name in SESSION_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CODEX_THREAD_ID", THREAD)
    engine_standins.dispatcher.script = {"clarify": NO_GAP}
    text = spelling + " " + WORDS
    digest = log_prompt(repo, text, session=THREAD)
    hooks.on_prompt(SimpleNamespace(session_id=THREAD), open_core(repo),
                    {"digest": digest, "text": text})
    worker.run_once(open_core(repo), THREAD)
    # a later request of another session is the newest prompt in the log
    log_prompt(repo, "/iaso intent something else", session="claude-other",
               at="2999-01-01T00:00:00Z")
    assert cmd_intent.run("intent", ["open", "--wait", "--timeout", "5",
                                     "--root", str(repo)]) == 0
    assert cmd_intent.loop_path(repo, THREAD, digest).exists()
    assert not (repo / ".iaso" / "session" / "claude-other").exists()


@pytest.mark.parametrize("via", ["turn", None], ids=["self-recorded", "nothing recorded"])
def test_ex2_without_a_host_recorded_request_no_loop_opens(
        repo: Path, via: str | None, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    for name in SESSION_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CODEX_THREAD_ID", THREAD)
    # another session's host-recorded command is never used in its place
    log_prompt(repo, "/iaso intent something else", session="claude-other")
    if via:
        log_prompt(repo, "$iaso-intent " + WORDS, session=THREAD, via=via)
    assert cmd_intent.run("intent", ["open", "--wait", "--timeout", "5",
                                     "--root", str(repo)]) == EXIT_FINDINGS
    assert cmd_intent.NO_THREAD_REQUEST in capsys.readouterr().err
    assert cmd_intent.run("intent", ["open", "--json", "--root", str(repo)]) == EXIT_FINDINGS
    assert json.loads(capsys.readouterr().out)["lines"] == [cmd_intent.NO_THREAD_REQUEST]
    # naming a session, another's or the thread's own, does not lift the guard
    for name in ("claude-other", THREAD):
        monkeypatch.setenv("IASO_SESSION_ID", name)
        assert cmd_intent.run("intent", ["open", "--session", name,
                                         "--root", str(repo)]) == EXIT_FINDINGS
    assert not cmd_intent.loops(repo)
    assert not cmd_intent.loops(repo)


def test_a_claude_session_started_from_a_codex_shell_opens_its_own_loop(
        repo: Path, engine_standins: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in SESSION_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CODEX_THREAD_ID", THREAD)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "claude-1")
    engine_standins.dispatcher.script = {"clarify": NO_GAP}
    text = "/iaso intent " + WORDS
    digest = log_prompt(repo, text, session="claude-1")
    hooks.on_prompt(SimpleNamespace(session_id="claude-1"), open_core(repo),
                    {"digest": digest, "text": text})
    worker.run_once(open_core(repo), "claude-1")
    assert cmd_intent.run("intent", ["open", "--wait", "--timeout", "5",
                                     "--root", str(repo)]) == 0
    assert cmd_intent.loop_path(repo, "claude-1", digest).exists()


@pytest.mark.sr("SR-490")
@pytest.mark.parametrize("word", ["$iaso:intent", "$iaso-intents", "/iaso:status", "$iaso:iaso-go",
                                  "/iaso-intent", "$iaso:iaso"])
def test_an_unknown_iaso_spelling_is_warned_about_and_nothing_runs(word: str) -> None:
    lines = typed.on_prompt(None, {"text": f"{word} {WORDS}", "digest": "d"})
    assert len(lines) == 1 and f"does not know {word}," in lines[0], lines
    assert "$iaso:<skill>" in lines[0] and "iaso-intent" in lines[0]
    assert typed.parse(f"{word} {WORDS}") is None


@pytest.mark.sr("SR-490")
@pytest.mark.parametrize("text", [
    "$iaso:iaso-intent " + WORDS, "$iaso-intent " + WORDS, "/iaso:iaso-intent " + WORDS,
    "/iaso:iaso-debug", "$iaso:iaso-records", "/iaso status", "/iaso:iaso status", "/iaso",
    "see $iaso:intent", "/wiring up", "$iaso", "/iaso:iaso-intent, " + WORDS])
def test_a_spelling_iaso_knows_gets_no_warning(text: str) -> None:
    assert typed.unknown_spelling(text) is None


@pytest.mark.sr("SR-490")
def test_the_known_skills_are_the_shipped_ones() -> None:
    shipped = Path(__file__).resolve().parents[2] / "plugin" / "skills"
    assert sorted(typed.SKILLS) == sorted(p.name for p in shipped.iterdir() if p.is_dir())


@pytest.mark.sr("SR-490")
def test_an_unknown_spelling_is_neither_read_nor_clarified(monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[str] = []
    monkeypatch.setattr(read, "on_prompt", lambda *a, **k: called.append("read"))
    monkeypatch.setattr(clarify, "on_prompt", lambda *a, **k: called.append("clarify") or [])
    ctx = SimpleNamespace(session_id=THREAD, root=Path("."))
    lines = hooks.on_prompt(ctx, None, {"text": "$iaso:intent " + WORDS, "digest": "d"})
    assert len(lines) == 1 and "does not know $iaso:intent," in lines[0], lines
    assert called == []
    hooks.on_prompt(ctx, None, {"text": WORDS, "digest": "d"})
    assert called == ["read", "clarify"]


def test_named_session_without_a_message_opens_no_loop(
        repo: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    for name in (*SESSION_ENV, "CODEX_THREAD_ID"):
        monkeypatch.delenv(name, raising=False)
    log_prompt(repo, "/iaso intent something else", session="claude-other")
    assert cmd_intent.run("intent", ["open", "--wait", "--session", "smoke-proof", "--json",
                                     "--timeout", "5", "--root", str(repo)]) == EXIT_FINDINGS
    out = json.loads(capsys.readouterr().out)
    text = " ".join(out["lines"])
    assert out["loop"] is None
    assert "smoke-proof" in text and "start building" not in text
