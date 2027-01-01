"""report-fe984f8c: a request ending with the line ``Evaluator: yes`` picks the evaluator for
the loop it opened, and the same line typed later picks it for the open loop; any other wording,
an agent-recorded turn or another loop picks nothing."""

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
PICKED = ("/iaso intent add greet.py. Proof method, already decided: run `python3 greet.py`.\n"
          "Evaluator: yes")


@pytest.mark.parametrize("text", [
    "Evaluator: yes", "/iaso intent add greet.py.\nEvaluator: yes",
    "/iaso intent add greet.py.\r\nEvaluator: yes\n\n",
])
def test_the_exact_last_line_is_the_pick(text: str) -> None:
    assert proof.request_picks_evaluator(text)


@pytest.mark.parametrize("text", [
    "Add greet.py; I will check it by running it.",   # silence is no choice
    "Add greet.py.\nEvaluator: no",
    "Evaluator: yes\nProof: run it",
    "Add greet.py. Evaluator: yes",
    "Use the independent evaluator.",
    "evaluator: yes",
    "Add greet.py.\n> Evaluator: yes",
    'fix the text "hello.\nEvaluator: yes"',
    "Add greet.py.\n  Evaluator: yes",
])
def test_anything_else_picks_nothing(text: str) -> None:
    assert not proof.request_picks_evaluator(text)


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
    for name in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID", "CODEX_THREAD_ID"):
        monkeypatch.delenv(name, raising=False)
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


@pytest.mark.parametrize("later", ["don't use the evaluator", "On reflection.\nEvaluator: no"])
def test_a_later_message_against_the_evaluator_withdraws_the_pick(repo: Path, later: str) -> None:
    digest = _loop(repo, PICKED)
    _say(repo, later, at="2026-12-01T00:05:00Z")
    with pytest.raises(CaptureError):
        _pick(repo, digest)


def test_claude_code_reads_its_own_session_whatever_iaso_session_id_says(
        repo: Path, monkeypatch) -> None:
    digest = _loop(repo, PICKED)
    monkeypatch.setenv("IASO_SESSION_ID", SESSION)
    monkeypatch.setattr("iaso.stale.current_session", lambda root: SESSION)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "another-session")
    with pytest.raises(CaptureError):
        _pick(repo, digest)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SESSION)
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
        repo: Path, write_record, monkeypatch, capsys, thread: str, code: int) -> None:
    """End to end: under Codex, IASO_SESSION_ID cannot point at the thread that picked."""
    digest = _loop(repo, PICKED)
    write_record(repo, "---\nid: INT-001\ntitle: Greet\nquote: q\nreadback: Greet.\n"
                       f"prompt: {digest[7:23]}\n---\n")
    write_record(repo, "---\nid: SR-001\ntitle: Greets\nstatement: It greets.\n---\n")
    open_core(repo).add_link("SR-001", "derives_from", Target(record="INT-001"))
    monkeypatch.setenv("CODEX_THREAD_ID", thread)
    monkeypatch.setenv("IASO_SESSION_ID", SESSION)
    monkeypatch.chdir(repo)
    got = main(["proof", "SR-001", "--plan", "run it", "--kind", "command", "--evaluator"])
    assert (got == 0) is (code == 0)
    assert ("did not pick the evaluator" in "".join(capsys.readouterr())) is (code != 0)
    assert proof.evaluator_picked(open_core(repo).index()["SR-001"]) is (code == 0)


@pytest.mark.parametrize("label", [
    proof.EVALUATOR_OPTION, proof.EVALUATOR_OPTION + " (Recommended)",
    proof.EVALUATOR_OPTION.lower() + ".",
])
def test_the_evaluator_option_registers_with_a_mark_after_its_label(repo: Path,
                                                                    label: str) -> None:
    """report-0ac085dc: the agent marked the option "(Recommended)"; the owner's pick of it
    still counts."""
    digest = _loop(repo, "/iaso intent add greet.py")
    with pytest.raises(CaptureError):
        _pick(repo, digest)
    open_core(repo).log_append("events", "question-answer", {
        "session": SESSION, "via": "question-tool", "answer": label,
        "options": [{"label": label}, {"label": "No, I check it myself"}]})
    _pick(repo, digest)


def test_an_option_that_only_mentions_the_evaluator_is_not_the_pick() -> None:
    assert not proof.is_evaluator_option("No evaluator: I check it myself")
    assert not proof.is_evaluator_option(None)


@pytest.mark.sr("SR-646")
def test_an_idea_about_the_evaluator_withdraws_nothing(repo: Path) -> None:
    digest = _loop(repo, PICKED)
    _say(repo, "/iaso idea make the evaluator faster", at="2026-12-01T00:05:00Z")
    _pick(repo, digest)


SILENT = "/iaso intent add greet.py. I will check it by running it."
# a loop is stamped with the real clock when it opens
LATER = "2099-12-01T00:05:00Z"


@pytest.mark.parametrize("reply", ["Evaluator: yes", "It greets in French.\nEvaluator: yes"])
def test_the_line_typed_while_the_loop_is_open_picks(repo: Path, reply: str) -> None:
    digest = _loop(repo, SILENT)
    with pytest.raises(CaptureError, match='last line is exactly "Evaluator: yes"'):
        _pick(repo, digest)
    _say(repo, reply, at=LATER)
    _pick(repo, digest)


@pytest.mark.parametrize("text, kw", [
    ("use the evaluator", {}), ("Evaluator: yes", {"via": "turn"}),
    ("Evaluator: yes", {"session": "someone-else"}),
    ("Evaluator: yes", {"at": "2026-11-30T00:00:00Z"}),
])
def test_other_words_another_writer_or_an_earlier_loop_pick_nothing(
        repo: Path, text: str, kw: dict) -> None:
    digest = _loop(repo, SILENT)
    _say(repo, text, **{"at": LATER, **kw})
    with pytest.raises(CaptureError):
        _pick(repo, digest)


def test_the_last_typed_word_on_the_evaluator_wins(repo: Path) -> None:
    digest = _loop(repo, SILENT)
    _say(repo, "Evaluator: yes", at=LATER)
    _say(repo, "no evaluator after all", at="2099-12-01T00:06:00Z")
    with pytest.raises(CaptureError):
        _pick(repo, digest)
    _say(repo, "Evaluator: yes", at="2099-12-01T00:07:00Z")
    _pick(repo, digest)
