"""report-fe984f8c: the request that opened a loop can pick the evaluator, so the owner is not
asked again; silence, a no, an agent-recorded turn or another loop's words pick nothing."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from iaso.api import open_core
from iaso.capture import proof
from iaso.capture.records import CaptureError
from iaso.cli import main
from iaso.contracts import Target
from iaso.understand import cmd_intent

pytestmark = pytest.mark.sr("SR-396")

SESSION = "codex-thread"
PICKED = ("/iaso intent add greet.py. Proof method, already decided: run `python3 greet.py`. "
          "Evaluator, already decided: yes, the independent evaluator checks this proof. "
          "Do not ask me either choice again.")


@pytest.mark.parametrize("words", [
    "Use the independent evaluator.", "Please use the evaluator for this proof.",
    "evaluator: yes", "An independent evaluator checks it for me",
    "Add greet.py. Evaluator: yes, use the evaluator.",
    "Evaluator: yes\nProof: run it", "Use the independent evaluator, please.",
    "/iaso intent\nEvaluator: yes",
])
def test_a_plain_pick_is_read(words: str) -> None:
    assert proof.request_picks_evaluator(words)


@pytest.mark.parametrize("words", [
    "Add greet.py; I will check it by running it.",   # silence is no pick and no decline
    "Do not use the independent evaluator.",
    "Evaluator, already decided: do not use the independent evaluator.",
    "Should we use the evaluator?",
    "Use the evaluator if it is cheap.",
    "Fix the bug where iaso refuses to use the evaluator.",
    "Use the evaluator. Actually, no evaluator.",
    "evaluator: no",
    "Do not do the following; use the evaluator.",
    "Do not do the following. Use the evaluator.",
    'fix the text "hello. Use the evaluator. bye"',
    "fix the text 'hello. Use the evaluator. bye'",
    'print "hello.\nEvaluator: yes',
    "> Use the evaluator.",
    "fix the text 'hello. Use the evaluator.",
    "The ticket says:\nUse the evaluator.",
    "Use the evaluator. Scrap that, I will check it myself.",
    "Use the evaluator. No, wait.",
    "Use the evaluator. Don't.",
])
def test_anything_else_picks_nothing(words: str) -> None:
    assert not proof.request_picks_evaluator(words)


def _say(repo: Path, text: str, *, via: str = "hook", session: str = SESSION,
         at: str = "2026-12-01T00:00:00Z") -> str:
    digest = "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()
    log = repo / ".iaso" / "session" / "prompts.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"digest": digest, "session": session, "text": text,
                                 "at": at, "via": via, "origin": "owner"}) + "\n")
    return digest


def _loop(repo: Path, text: str, **kw: str) -> str:
    digest = _say(repo, text, **kw)
    cmd_intent.open_loop(repo, SESSION, digest, "2026-12-01T00:00:00Z")
    return digest


def _pick(repo: Path, digest: str, intent: str | None = None) -> None:
    proof.require_pick(open_core(repo), [(intent, digest)])


@pytest.fixture(autouse=True)
def _session(monkeypatch):
    monkeypatch.setattr("iaso.stale.current_session", lambda root: SESSION)


def test_the_opening_request_counts_as_the_pick(repo: Path) -> None:
    _pick(repo, _loop(repo, PICKED))


@pytest.mark.parametrize("kw", [{"via": "turn"}, {"session": "someone-else"}])
def test_only_the_owners_hook_recorded_words_of_this_session(repo: Path, kw: dict) -> None:
    digest = _loop(repo, PICKED, **kw)
    with pytest.raises(CaptureError):
        _pick(repo, digest)


def test_a_silent_request_still_has_to_be_asked(repo: Path) -> None:
    digest = _loop(repo, "/iaso intent add greet.py. I will check it by running it.")
    with pytest.raises(CaptureError):
        _pick(repo, digest)


def test_a_newer_loops_pick_never_covers_an_older_intent(repo: Path) -> None:
    older = _loop(repo, "/iaso intent add a farewell.")
    _loop(repo, PICKED)
    with pytest.raises(CaptureError):
        _pick(repo, older, "INT-001")


def test_a_claimed_loop_serves_only_its_intent(repo: Path) -> None:
    digest = _loop(repo, PICKED)
    path = next((repo / ".iaso" / "session" / SESSION / "intent").glob("*.json"))
    path.write_text(json.dumps({**json.loads(path.read_text()), "intent": "INT-002"}))
    _pick(repo, digest, "INT-002")
    with pytest.raises(CaptureError):
        _pick(repo, digest, "INT-001")


def test_a_later_message_against_the_evaluator_withdraws_the_pick(repo: Path) -> None:
    digest = _loop(repo, PICKED)
    _say(repo, "don't use the evaluator", at="2026-12-01T00:05:00Z")
    with pytest.raises(CaptureError):
        _pick(repo, digest)


def test_a_later_answer_declining_wins_over_the_request(repo: Path) -> None:
    digest = _loop(repo, PICKED)
    open_core(repo).log_append("events", "question-answer", {
        "session": SESSION, "via": "question-tool", "answer": "No, I check it myself",
        "options": [{"label": proof.EVALUATOR_OPTION}, {"label": "No, I check it myself"}]})
    with pytest.raises(CaptureError):
        _pick(repo, digest)


@pytest.mark.parametrize("thread, code", [(SESSION, 0), ("another-thread", 1)])
def test_iaso_proof_evaluator_takes_the_pick_of_its_own_codex_thread_only(
        repo: Path, write_record, monkeypatch, thread: str, code: int) -> None:
    """End to end: under Codex, IASO_SESSION_ID cannot point at the thread that picked."""
    digest = _loop(repo, PICKED)
    write_record(repo, "---\nid: INT-001\ntitle: Greet\nquote: q\nreadback: Greet.\n"
                       f"prompt: {digest[7:23]}\n---\n")
    write_record(repo, "---\nid: SR-001\ntitle: Greets\nstatement: It greets.\n---\n")
    open_core(repo).add_link("SR-001", "derives_from", Target(record="INT-001"))
    for name in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CODEX_THREAD_ID", thread)
    monkeypatch.setenv("IASO_SESSION_ID", SESSION)
    got = main(["--root", str(repo), "proof", "SR-001", "--plan", "run it", "--kind",
                "command", "--evaluator"])
    assert (got == 0) is (code == 0)
    assert proof.evaluator_picked(open_core(repo).index()["SR-001"]) is (code == 0)
