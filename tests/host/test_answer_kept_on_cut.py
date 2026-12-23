"""Case hook-question-answer-e98405d1: an answer the owner gave survives a cut of the
question-answer hook. It is kept before anything slow, and the next owner hook finishes it."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import git

from iaso import log, ownerstore
from iaso.api import open_core
from iaso.hosts.claude_code import prompt, question_answer
from iaso.paths import IasoPaths, state_dir
from iaso.understand import judge

pytestmark = pytest.mark.sr("SR-537")

QUESTION = "Run the slow tests now or later?"
OPTIONS = [{"label": "now", "description": ""}, {"label": "later", "description": ""}]
SRC = str(Path(question_answer.__file__).resolve().parents[3])

# the hook as the host runs it, with one step that never returns before the watchdog fires
CUT = """
import sys, time
from iaso.hosts.claude_code import question_answer
from iaso.understand import judge
judge.{step} = lambda *a, **k: time.sleep(60)
question_answer.main(root=sys.argv[1], watchdog=True)
"""


def _payload(hook_input, answer: str = "later", call: str | None = "call-1",
             session: str = "test-session") -> str:
    asked = {"questions": [{"question": QUESTION, "header": "Tests", "options": OPTIONS,
                            "multiSelect": False}]}
    more = {"tool_use_id": call} if call else {}
    return hook_input("PostToolUse", session_id=session, tool_name="AskUserQuestion",
                      tool_input=asked, tool_response={"answers": {QUESTION: answer}}, **more)


def _cut(repo: Path, payload: str, step: str = "unanswered_anywhere") -> dict:
    config = state_dir(repo) / "config.yaml"
    before = config.read_text(encoding="utf-8") if config.exists() else ""
    config.write_text(before + "\nhooks:\n  hard_limit_s: 3\n", encoding="utf-8")
    try:
        done = subprocess.run([sys.executable, "-c", CUT.format(step=step), str(repo)],
                              input=payload, capture_output=True, text=True, encoding="utf-8",
                              env={**os.environ, "PYTHONPATH": SRC}, timeout=60, check=True)
    finally:
        config.write_text(before, encoding="utf-8")
    return json.loads(done.stdout)


def _answer(repo: Path, payload: str) -> str:
    out = io.StringIO()
    assert question_answer.main(stdin=io.StringIO(payload), stdout=out, root=repo) == 0
    return out.getvalue()


def _type(repo: Path, hook_input, session: str = "test-session") -> str:
    out = io.StringIO()
    payload = hook_input("UserPromptSubmit", session_id=session, prompt="carry on please")
    assert prompt.main(stdin=io.StringIO(payload), stdout=out, root=repo) == 0
    return out.getvalue()


def _logged(repo: Path) -> list[str]:
    return [e.payload["answer"] for e in open_core(repo).log_read("events", ["question-answer"])]


def _kept(repo: Path) -> list[Path]:
    return ownerstore.kept_answers(repo)


def test_a_cut_says_the_answer_is_kept_and_the_next_message_logs_it_once(
        repo: Path, hook_input) -> None:
    said = _cut(repo, _payload(hook_input))

    assert _logged(repo) == [] and len(_kept(repo)) == 1
    # the owner reads the system message, the agent the additional context
    assert "is kept" in said["systemMessage"] and "not processed yet" in said["systemMessage"]
    assert "is kept" in said["hookSpecificOutput"]["additionalContext"]

    assert QUESTION in _type(repo, hook_input)       # the agent hears it is logged now
    assert _logged(repo) == ["later"] and _kept(repo) == []
    entry = next(iter(open_core(repo).log_read("events", ["question-answer"])))
    assert ownerstore.holds(repo, entry)             # written by an owner hook (SR-537)

    _type(repo, hook_input)
    assert _logged(repo) == ["later"]


def test_the_next_answer_finishes_the_kept_one_first(repo: Path, hook_input) -> None:
    _cut(repo, _payload(hook_input, "now"))
    _answer(repo, _payload(hook_input, "later", call="call-2"))
    assert _logged(repo) == ["now", "later"]         # the owner's latest answer stays the latest
    assert _kept(repo) == []


def test_a_cut_after_the_log_write_leaves_no_second_entry(
        repo: Path, hook_input, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the host's call id too: the kept answer carries its own identity."""
    monkeypatch.setattr(Path, "unlink", lambda *a, **k: None)     # it dies before the removal
    _answer(repo, _payload(hook_input, call=None))
    monkeypatch.undo()
    (left,) = _kept(repo)
    stamp, _pid, tries, _ = left.name.split(".")
    left.rename(left.with_name(f"{stamp}.{2**22 + 1}.{tries}.json"))   # its process is gone
    _type(repo, hook_input)
    assert _logged(repo) == ["later"] and _kept(repo) == []


def test_a_kept_answer_still_closes_the_question_it_answers(repo: Path, hook_input) -> None:
    path = judge.questions_path(repo, "test-session")
    path.parent.mkdir(parents=True, exist_ok=True)
    question = {"key": judge.question_key(QUESTION), "question": QUESTION, "options": OPTIONS,
                "records": [], "job": "judge:1"}
    path.write_text(json.dumps([question]), encoding="utf-8")

    _cut(repo, _payload(hook_input))
    assert judge.unanswered(open_core(repo), "test-session")
    _type(repo, hook_input, session="another-session")       # any session's owner hook does it
    assert judge.unanswered(open_core(repo), "test-session") == []
    notes = state_dir(repo) / "session" / "test-session" / "agent_notes.json"
    assert QUESTION in notes.read_text(encoding="utf-8")     # its own agent is told


def test_an_answer_whose_processing_keeps_failing_is_logged_with_no_other_step(
        repo: Path, hook_input, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*args: object, **kwargs: object) -> None:
        raise RuntimeError("broken")

    _cut(repo, _payload(hook_input))
    monkeypatch.setattr(judge, "unanswered_anywhere", broken)
    monkeypatch.setattr(ownerstore, "_running", lambda pid: False)
    for _ in range(question_answer.KEPT_TRIES):
        _type(repo, hook_input)
    assert _logged(repo) == ["later"] and _kept(repo) == []


def test_an_answer_another_hook_is_still_processing_is_left_to_it(
        repo: Path, hook_input) -> None:
    ownerstore.keep_answer(repo, {"root": str(repo), "session": "s", "entries": [],
                                  "questions": []})        # this very process: running
    _type(repo, hook_input)
    assert len(_kept(repo)) == 1


@pytest.mark.parametrize("tool", ["Write", "Edit"])
def test_an_agent_cannot_plant_a_kept_answer(repo: Path, tool: str) -> None:
    from iaso import guard

    store = IasoPaths(repo).owner_store()
    assert store is not None
    planted = str(store / ownerstore.KEPT / "1.1.0.json")
    name = store.name
    for path in (planted, f"{name}/{ownerstore.KEPT}/1.1.0.json", f"{name}\\kept\\1.1.0.json",
                 f".git/./{name.upper()}/x", f".git/hooks/../{name}/x"):
        assert guard.denied(tool, {"file_path": path}) == guard.OWNER_REASON, path
    for path in (".iaso/log/x.json", ".iaso/./log/x.json", ".iaso/session/../log/x.json"):
        assert guard.denied(tool, {"file_path": path}) == guard.LOG_REASON, path
    assert guard.denied(tool, {"file_path": f"docs/{name}.md"}) is None
    assert guard.denied("Bash", {"command": f"cp x {planted}"}) == guard.STORE_REASON
    assert guard.denied(tool, {"file_path": str(repo / "src" / "a.py")}) is None


def test_the_other_checkouts_words_are_read_once_for_all_of_them(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """What took the hook past 90 s: each of N work copies read the words of all the others."""
    asked = json.dumps([{"key": "k", "question": "q?", "options": [], "records": []}])
    for n in range(4):
        tree = tmp_path / f"wt{n}"
        git(repo, "worktree", "add", "-q", "-b", f"b{n}", str(tree))
        path = judge.questions_path(tree, "s")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(asked, encoding="utf-8")
        open_core(tree).log_append_many("events", [("question-answer", {
            "session": "s", "question": f"other {n}?", "answer": "yes"})])
    reads: list[str] = []
    real = log._read_file
    monkeypatch.setattr(log, "_read_file", lambda p: reads.append(str(p)) or real(p))
    core = open_core(repo)

    found = judge.unanswered_siblings(core, "s")

    assert len(found) == 4 and all(mine for _core, _q, mine in found)
    words = [p for p in reads if "question-answer" in p]
    # its own checkout reads it twice (the order, then the entry), all the others once
    # together: 3 however many work copies there are (8 with these four before)
    assert max(words.count(p) for p in set(words)) <= 3, words


def test_a_proof_answer_cut_before_the_log_write_still_confirms_later(
        repo: Path, write_record, hook_input, monkeypatch: pytest.MonkeyPatch) -> None:
    """The pending proof question leaves its file only once the yes is logged."""
    from iaso.capture import proof

    write_record(repo, "---\nid: SR-001\ntitle: Thing\nstatement: The thing works.\n---\n")
    proof.set_plan(open_core(repo), "SR-001", "run the thing", "command")
    (repo / "run.txt").write_text("thing\n", encoding="utf-8")
    proof.set_evidence(open_core(repo), "SR-001", "run.txt", "it printed thing", True)
    asked = proof.ask(open_core(repo), "SR-001", "test-session")
    text = asked["questions"][0]["question"]
    payload = hook_input("PostToolUse", tool_name="AskUserQuestion", tool_use_id="call-1",
                         tool_input=asked, tool_response={"answers": {text: proof.YES}})

    def cut(*args: object, **kwargs: object) -> None:
        raise RuntimeError("cut after the proof was matched")

    with monkeypatch.context() as patched:
        patched.setattr(question_answer, "_tag_waivers", cut)
        assert "is kept" in _answer(repo, payload)
    assert _logged(repo) == [] and not proof.owner_confirmed(open_core(repo), "SR-001")

    monkeypatch.setattr(ownerstore, "_running", lambda pid: False)
    _type(repo, hook_input)
    assert _logged(repo) == [proof.YES] and proof.owner_confirmed(open_core(repo), "SR-001")


def test_a_kept_answer_is_logged_at_the_time_it_was_given(repo: Path, hook_input) -> None:
    """Answer A, cut, then the owner says B: A never reads as their latest word, whether B was
    typed or picked in another session before A was finished."""
    _cut(repo, _payload(hook_input, "now"))
    (left,) = _kept(repo)
    given = int(left.name.split(".")[0]) // 10**9
    time.sleep(max(0.0, given + 1.1 - time.time()))
    # B, picked elsewhere, reaches the log while A still waits
    asked = {"key": judge.question_key(QUESTION), "keys": []}
    b = open_core(repo).log_append_many("events", [("question-answer", {
        "session": "other", "question": QUESTION, "answer": "later", "asked": asked})])[0]

    _type(repo, hook_input)

    a, last = open_core(repo).log_read("events", ["question-answer"])
    assert (a.payload["answer"], last.payload["answer"]) == ("now", "later")
    assert a.at == time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(given)) < b.at
    prompts = (state_dir(repo) / "session" / "prompts.jsonl").read_text(encoding="utf-8")
    assert a.at < json.loads(prompts.splitlines()[-1])["at"]     # the typed reversal is later
    newest = log.last_of(open_core(repo).paths, "events", ("question-answer",), lambda e: True)
    assert newest is not None and newest.payload["answer"] == "later"
    assert judge.answers_by_key(open_core(repo))[asked["key"]] == "later"
    assert log.verify_chain(open_core(repo).paths, "events") == []


def test_a_kept_answer_whose_process_id_was_reused_is_taken_over(
        repo: Path, hook_input) -> None:
    """Its number now belongs to a program that never ends (here: this test)."""
    _cut(repo, _payload(hook_input))
    (left,) = _kept(repo)
    stamp, _pid, tries, _ = left.name.split(".")
    held = left.rename(left.with_name(f"{stamp}.{os.getpid()}.{tries}.json"))
    _type(repo, hook_input)
    assert _logged(repo) == []                      # taken seconds ago: maybe still at work
    old = time.time() - ownerstore.TAKEN_S - 1
    os.utime(held, (old, old))
    taken = ownerstore.take_answer(held)
    assert taken is not None
    assert ownerstore.take_answer(taken[0]) is None     # the takeover has its own time
    os.utime(taken[0], (old, old))
    _type(repo, hook_input)
    assert _logged(repo) == ["later"] and _kept(repo) == []


@pytest.mark.parametrize("name, text", [
    ("1.4194305.0.json", "{}"), ("2.4194305.0.json", "not json"), ("3.4194305.0.json", "[1]"),
    ("4.x.0.json", "{}"), ("5.json", "{}"),
    ("6.4194305.0.json", '{"root": 1, "session": "s", "questions": [], "entries": [2]}')])
def test_a_malformed_kept_file_stops_neither_the_prompt_nor_the_other_answers(
        repo: Path, hook_input, name: str, text: str) -> None:
    _cut(repo, _payload(hook_input))
    (good,) = _kept(repo)
    (good.parent / name).write_text(text, encoding="utf-8")
    assert "check skipped" not in _type(repo, hook_input)
    assert _logged(repo) == ["later"]
    assert _kept(repo) == [] and len(list(good.parent.iterdir())) == 1   # set aside, not deleted


def test_a_kept_reply_is_not_taken_as_read_because_a_later_one_was(repo: Path) -> None:
    """The tidy job marks what it read; a reply logged afterwards at an earlier time was not."""
    from iaso.understand import files, tidy

    core = open_core(repo)

    def reply(text: str, at: float | None = None) -> str:
        return core.log_append_many("events", [("question-answer", {
            "session": "s", "question": QUESTION, "answer": text, "via": "question-tool",
            "free_text": True, "asked": {"key": "k", "keys": [], "records": []}})],
            at=at)[0].digest

    def read(*digests: str) -> None:
        tidy._read_typed(core, files.make_job("tidy", "s", tidy.SCHEMA_ID, {
            "answers": [{"id": d} for d in digests]}))

    later = reply("only the slow ones")
    read(later)
    assert judge._typed_unread(core) == set()
    kept = reply("wait for the other branch", at=time.time() - 60)
    assert judge._typed_unread(core) == {"k"}
    read(later, kept)
    assert judge._typed_unread(core) == set()
    # a mark written before marks named their answers still counts
    core.log_append_many("events", [("answer-read", {"session": "s", "keys": ["k"]})])
    assert judge._typed_unread(core) == set()
