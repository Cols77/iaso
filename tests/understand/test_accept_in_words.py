"""The owner answers iaso's open questions in a typed message, with no question tool, in a
session that starts in main's folder while its loop went on in a work copy (iaso 892f46210 on a
scratch shop, 2026-12-30: "Your call, go ahead ..." and "I accept all your recommendations. Go
ahead ..." were each sent eight times, never read, and nothing was built)."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import git

from iaso.api import open_core
from iaso.understand import cmd_clarify, cmd_intent, cmd_question, files, jobs, judge, read
from understand.fakes import as_worker
from understand.test_read_apply import write_applied
from understand.test_read_job import SESSION, log_prompt, make_core, record_text, state

pytestmark = pytest.mark.sr("SR-214", "SR-468")

ACCEPT = "I accept all your recommendations. Go ahead, and merge it into main when it is ready."
YOUR_CALL = "Your call, go ahead, and merge it into main when it is ready."
QUESTIONS = {
    "Does the 50 euro limit count each refund, or all refunds of an order?":
        ("All refunds of one order together", "Each refund on its own"),
    "How do you approve a waiting refund?": ("A command you can test", "A screen"),
    "What happens to a new refund while one waits?": ("It waits too", "It is turned down")}
REPLY = ("The question picker isn't available, so please reply here. 1. What does the 50 euro "
         "limit count? All refunds of an order (my recommendation), or each refund?")


@pytest.fixture(params=["loop", "no loop"])
def resumed(request, repo: Path, write_record, tmp_path: Path):
    """(main's core, the work copy, the transcript): three questions wait in the work copy, where
    the session's loop went on or, with no loop, where it captured the records; the session's
    hook runs in main."""
    core = make_core(repo, write_record, [record_text(1)])
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "records")
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "impl/refunds", str(wt))
    digest = "sha256:" + "a" * 64
    if request.param == "loop":
        old = cmd_intent.open_loop(repo, SESSION, digest)
        assert cmd_intent.run("intent", ["adopt", "--root", str(wt), "--session", SESSION]) == 0
        assert files.read_json(old)["handed_to"]["root"] == wt.as_posix()
    there = open_core(wt)
    for text, (best, other) in QUESTIONS.items():
        judge.add_question(there, SESSION, {
            "key": judge.question_key(text), "job": f"judge-{text[:4]}", "principle": text[:20],
            "blocking": True, "diagram": False, "reword": False, "question": text,
            "header": "Refunds",
            "records": [{"id": "SR-001", "hash": there.index()["SR-001"].hash}],
            "options": [{"label": f"{best} (Recommended)", "description": "a"},
                        {"label": other, "description": "b"}]})
    state(there, ["SR-001"])
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("".join(json.dumps(x) + "\n" for x in (
        {"type": "user", "message": {"role": "user", "content": "Refunds need my approval."}},
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "text", "text": REPLY}]}})), encoding="utf-8")
    return core, wt, transcript


def _say(resumed, text: str, **entry) -> dict:
    """What the prompt hook and the worker do with ``text``: the inputs the reader got."""
    core, wt, transcript = resumed
    digest = log_prompt(core, text)
    ctx = SimpleNamespace(session_id=SESSION, root=core.root,
                          data={"transcript_path": str(transcript)})
    read.on_prompt(ctx, open_core(core.root), {"digest": digest, "text": text})
    (job,) = [j for j in jobs.queued(wt, SESSION) if j.kind == "read"]
    there = open_core(wt)
    waiting = cmd_clarify.wait(there, SESSION)
    assert waiting.state == "waiting" and not waiting.questions, "no question before the reading"
    inputs = read.recompute(there, job)
    assert not inputs["shown"], "an older reply in that work copy is not the one answered"
    job = dataclasses.replace(job, inputs=inputs)       # as the worker does
    answers = {"entries": [
        {"id": q["id"], "hash": "", "answer": "change", "option": q["recommended"],
         "change": None, "evidence": text.split(",")[0].split(".")[0], "confidence": 0.95, **entry}
        for q in inputs["questions"]]}
    with as_worker(wt, SESSION):
        applied = read.apply(there, job, answers)
    write_applied(there, applied)
    path = files.results_dir(wt, SESSION) / f"{job.id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"id": job.id, "status": "ok", "answer": answers}))
    files.ran_dir(wt, SESSION).mkdir(parents=True, exist_ok=True)
    (files.ran_dir(wt, SESSION) / job.id).write_text("ok")
    return dict(inputs)


def test_accepting_all_recommendations_answers_every_question_with_the_owners_words(
        resumed) -> None:
    inputs = _say(resumed, ACCEPT)
    after = open_core(resumed[1])
    assert [q["recommended"] for q in inputs["questions"]] == [b for b, _ in QUESTIONS.values()]
    assert inputs["reply"] == REPLY, "the reader sees what the agent put to the owner"
    assert judge.open_questions(after, SESSION) == []
    said = [e.payload for e in after.events() if e.kind == "pre-intent"]
    assert {p["question"]: p["option"] for p in said} == {
        q: best for q, (best, _) in QUESTIONS.items()}
    assert {p["text"] for p in said} == {ACCEPT}
    # the judge reads the questions' own record with them; nothing is approved by the reading
    assert {r for j in jobs.queued(resumed[1], SESSION) if j.kind == "judge"
            for r in j.inputs["records"]} == {"SR-001"}
    assert not [e for e in after.events() if e.kind == "approval"]


def test_your_call_takes_the_recommendations_as_iasos_choice_never_the_owners(resumed) -> None:
    from iaso.understand import premise

    _say(resumed, YOUR_CALL, delegated=True)
    after = open_core(resumed[1])
    assert judge.open_questions(after, SESSION) == []
    assert premise.answer_entries(after, after.index()["SR-001"]) == [], "no pick of the owner's"
    assert not [j for j in jobs.queued(resumed[1], SESSION) if j.kind == "judge"]
    assert not [e for e in after.events() if e.kind in ("approval", "pre-intent")]
    outcome = cmd_clarify.wait(after, SESSION)
    assert outcome.state == "ready"
    for question, (best, _) in QUESTIONS.items():
        assert any(question in line and best in line and "iaso's choice" in line
                   for line in outcome.lines)
    assert outcome.lines.count(cmd_clarify.ONE_OF_THEM) == 1, "two may contradict each other"
    made = {"principle": next(iter(QUESTIONS))[:20], "records": [{"id": "SR-001", "hash": "new"}]}
    job = files.make_job("judge", SESSION, judge.SCHEMA_ID, {"records": ["SR-001"]})
    assert judge._answered_before(after, after.index(), made, job), "not asked again once reworded"
    # the owner can take it back
    assert cmd_question.run("question", ["--root", str(resumed[1]), "--session", SESSION,
                                         "reopen", next(iter(QUESTIONS))[:30]]) == 0
    assert len(judge.open_questions(open_core(resumed[1]), SESSION)) == 1


def test_the_judge_is_told_what_was_left_until_the_owner_takes_it_back(resumed) -> None:
    """A contradicting pair, 2026-12-30: the agent kept the other option and the judge asked the
    owner the very point they had left, in new words."""
    said = "Your call, as long as I hear of it the same day."
    _say(resumed, said, delegated=True, evidence="Your call")
    there = open_core(resumed[1])
    (entry,) = judge.entries_for(there, ["SR-001"])
    assert [(p["question"], p["recommended"], p["said"]) for p in entry["left"]] == [
        (q, best, said) for q, (best, _) in QUESTIONS.items()]
    assert cmd_question.run("question", ["--root", str(resumed[1]), "--session", SESSION,
                                         "reopen", next(iter(QUESTIONS))[:30]]) == 0
    (entry,) = judge.entries_for(open_core(resumed[1]), ["SR-001"])
    assert [p["question"] for p in entry["left"]] == list(QUESTIONS)[1:]


def test_a_point_left_on_a_decision_reaches_the_requirement_it_decides(
        repo: Path, write_record) -> None:
    core = make_core(repo, write_record, [record_text(1)])
    write_record(core.root, """---
id: DEC-001
title: How refunds are approved
question: How are refunds approved?
chosen: a command
links:
- kind: decides
  to: SR-001
---
""")
    judge.withdraw(core, SESSION, "how?", judge.LEFT, option="A command", said="your call",
                   kept={"question": "How?", "principle": "how", "records": [{"id": "DEC-001"}]})
    entries = judge.entries_for(open_core(core.root), ["SR-001", "DEC-001"])
    assert [e["left"][0]["recommended"] for e in entries] == ["A command", "A command"]


def test_left_to_iaso_without_a_recommendation_leaves_the_question_open(
        repo: Path, write_record) -> None:
    from understand.test_read_job import open_question

    core = make_core(repo, write_record, [record_text(1)])
    open_question(core)
    digest = log_prompt(core, YOUR_CALL)
    job = read.build(core, SESSION, message={"digest": digest, "text": YOUR_CALL})
    with as_worker(core.root, SESSION):
        applied = read.apply(core, job, {"entries": [{
            "id": job.inputs["questions"][0]["id"], "hash": "", "answer": "change",
            "option": "CSV", "change": None, "delegated": True, "evidence": "Your call",
            "confidence": 0.95}]})
    write_applied(core, applied)
    assert len(judge.open_questions(open_core(core.root), SESSION)) == 1


def test_once_answered_the_next_message_asks_no_model_there(resumed) -> None:
    core, wt, transcript = resumed
    _say(resumed, ACCEPT)
    text = "Thanks. Now add a logo."
    digest = log_prompt(core, text)
    ctx = SimpleNamespace(session_id=SESSION, root=core.root, data={})
    read.on_prompt(ctx, open_core(core.root), {"digest": digest, "text": text})
    later = [j for j in jobs.queued(wt, SESSION) if j.kind == "read"
             and j.inputs["message"]["digest"] == digest]
    assert all(read.recompute(open_core(wt), j) is None for j in later)


def test_the_gate_waits_for_the_reading_of_the_answer(resumed, monkeypatch) -> None:
    core, wt, transcript = resumed
    left = [True, True, False]
    monkeypatch.setattr(read, "reading", lambda *a, **k: left.pop(0))
    monkeypatch.setattr(cmd_intent.time, "sleep", lambda s: None)
    assert cmd_intent._read_first(open_core(wt), SESSION) and left == []
