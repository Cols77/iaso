"""Case report-9316d1a2: a reply that only quotes a question the owner already has, or already
answered, files no new question; a question the owner has never seen is still filed."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from host.test_answer_rejudge import ASK, answer, judge_asks, world  # noqa: F401
from understand.test_judge_job import SESSION

from iaso.api import open_core
from iaso.contracts import Job
from iaso.understand import judge, question

pytestmark = pytest.mark.sr("SR-223")

OPTIONS = [{"label": "Public pages", "effect": "accepted", "consequence": "Only those."},
           {"label": "Every page", "effect": "change", "consequence": "All of them."}]


def read_from_reply(repo: Path, text: str) -> list[dict[str, Any]]:
    """The reply reader's answer holds one question about SR-001; what is then filed."""
    core = open_core(repo)
    job = Job(id="question-0000000000000001", kind="question", session=SESSION,
              schema=question.SCHEMA_ID, inputs={"reply": text})
    question.apply(core, job, {"questions": [
        {"question": text, "options": OPTIONS, "records": ["SR-001"]}]})
    return [q for q in judge._logged_questions(repo, SESSION)
            if str(q.get("job", "")).startswith("reply:")]


def test_quoting_a_waiting_question_with_a_note_files_nothing(world: Path) -> None:  # noqa: F811
    judge_asks(world, (ASK, ["SR-001"]))
    assert read_from_reply(world, ASK + " (the other session added a note)") == []


def test_quoting_an_answered_question_files_nothing(world: Path, hook_input) -> None:  # noqa: F811
    judge_asks(world, (ASK, ["SR-001"]))
    answer(world, hook_input, ASK, "Every page")
    assert read_from_reply(world, ASK) == []


def test_a_question_the_owner_never_saw_is_still_filed(world: Path) -> None:  # noqa: F811
    judge_asks(world, (ASK, ["SR-001"]))
    (filed,) = read_from_reply(world, "Should the admin pages get a cache too?")
    assert filed["key"] == judge.question_key("Should the admin pages get a cache too?")


HOLD_REPLY = ("Confirm SR-001 in iaso's room or terminal, then tell me \"merge nlsolve-errors\", "
              "or tell me \"merge nlsolve-errors\" now and the merge waits until it is settled.")


def _filed(repo: Path, asked: dict[str, Any]) -> list[dict[str, Any]]:
    core = open_core(repo)
    job = Job(id="question-0000000000000002", kind="question", session=SESSION,
              schema=question.SCHEMA_ID, inputs={"reply": asked["question"]})
    question.apply(core, job, {"questions": [asked]})
    return [q for q in judge._logged_questions(repo, SESSION)
            if str(q.get("job", "")).startswith("reply:")]


def test_a_reply_relaying_a_merge_hold_files_no_question(world: Path) -> None:  # noqa: F811
    """The agent's paraphrase of a hold line asks the owner to act outside the question tool."""
    assert _filed(world, {"question": HOLD_REPLY, "records": ["SR-001"], "options": [
        {"label": "Confirm in the room, then \"merge nlsolve-errors\"", "effect": "accepted"},
        {"label": "Tell me \"merge nlsolve-errors\" now", "effect": "change"}]}) == []


def test_an_option_to_act_outside_the_question_tool_files_nothing(world: Path) -> None:  # noqa: F811
    assert _filed(world, {"question": "Should every page get a cache?", "records": ["SR-001"],
                          "options": [{"label": "Yes", "effect": "accepted"},
                                      {"label": "Confirm it at a terminal", "effect": "change"}]}
                  ) == []


def test_the_same_topic_in_other_words_is_filed_once(world: Path) -> None:  # noqa: F811
    first = {"question": "Should the cache cover every page?", "records": ["SR-001"],
             "topic": "pages cached", "options": OPTIONS}
    (filed,) = _filed(world, first)
    assert filed["principle"] == "pages cached"
    again = {**first, "question": "Do you want caching on all pages, or only some?"}
    assert [q["key"] for q in _filed(world, again)] == [filed["key"]]


def _transcript(path: Path, *said: tuple[str, str]) -> str:
    path.write_text("".join(json.dumps({"type": role, "message": {"role": role, "content": [
        {"type": "text", "text": text}]}}) + "\n" for role, text in said), encoding="utf-8")
    return str(path)


def test_only_the_agents_last_message_is_read(world: Path, tmp_path: Path,  # noqa: F811
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    """A note between two steps ("Is it still open?") was filed as a question to the owner."""
    from iaso.understand import queue

    sent: list[Job] = []
    monkeypatch.setattr(queue, "enqueue", lambda core, job: sent.append(job))
    question.enqueue(open_core(world), SESSION, _transcript(
        tmp_path / "t.jsonl", ("user", "go on"), ("assistant", "One file matters. Is it open?"),
        ("assistant", "Done: SR-001 is saved.")))
    assert [j.inputs["reply"] for j in sent] == ["Done: SR-001 is saved."]
    question.enqueue(open_core(world), SESSION, _transcript(
        tmp_path / "u.jsonl", ("assistant", "Done."), ("user", "and now?")))
    assert len(sent) == 1   # the owner spoke last: that reply was read when it was given


def test_the_reader_is_shown_what_the_owner_already_answered(
        world: Path, hook_input) -> None:  # noqa: F811
    judge_asks(world, (ASK, ["SR-001"]))
    answer(world, hook_input, ASK, "Every page")
    job = question.build(open_core(world), SESSION, reply="You chose every page for SR-001.")
    assert job is not None
    (row,) = job.inputs["answers"]
    assert row["question"] == ASK and row["answer"] == "Every page" and row["date"]
    assert question.recompute(open_core(world), job) == job.inputs
