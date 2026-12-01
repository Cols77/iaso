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
])
def test_anything_else_picks_nothing(words: str) -> None:
    assert not proof.request_picks_evaluator(words)


def _loop(repo: Path, text: str, *, via: str = "hook", session: str = SESSION) -> None:
    digest = "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()
    log = repo / ".iaso" / "session" / "prompts.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"digest": digest, "session": session, "text": text,
                                 "at": "2026-12-01T00:00:00Z", "via": via,
                                 "origin": "owner"}) + "\n")
    cmd_intent.open_loop(repo, SESSION, digest, "2026-12-01T00:00:00Z")


@pytest.fixture(autouse=True)
def _session(monkeypatch):
    monkeypatch.setattr("iaso.stale.current_session", lambda root: SESSION)


def test_the_opening_request_counts_as_the_pick(repo: Path) -> None:
    _loop(repo, PICKED)
    proof.require_pick(open_core(repo))


@pytest.mark.parametrize("kw", [{"via": "turn"}, {"session": "someone-else"}])
def test_only_the_owners_hook_recorded_words_of_this_session(repo: Path, kw: dict) -> None:
    _loop(repo, PICKED, **kw)
    with pytest.raises(CaptureError):
        proof.require_pick(open_core(repo))


def test_a_silent_request_still_has_to_be_asked(repo: Path) -> None:
    _loop(repo, "/iaso intent add greet.py. I will check it by running it.")
    with pytest.raises(CaptureError):
        proof.require_pick(open_core(repo))


def test_an_earlier_loops_pick_does_not_carry_over(repo: Path) -> None:
    _loop(repo, PICKED)
    _loop(repo, "/iaso intent add a farewell too.")
    path = sorted((repo / ".iaso" / "session" / SESSION / "intent").glob("*.json"))
    assert len(path) == 2
    with pytest.raises(CaptureError):
        proof.require_pick(open_core(repo))


def test_a_later_answer_declining_wins_over_the_request(repo: Path) -> None:
    _loop(repo, PICKED)
    core = open_core(repo)
    core.log_append("events", "question-answer", {
        "session": SESSION, "via": "question-tool", "answer": "No, I check it myself",
        "options": [{"label": proof.EVALUATOR_OPTION}, {"label": "No, I check it myself"}]})
    with pytest.raises(CaptureError):
        proof.require_pick(open_core(repo))
