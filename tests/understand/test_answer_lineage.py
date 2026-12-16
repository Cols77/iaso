from __future__ import annotations

import pytest

from iaso.api import open_core
from iaso.approvals import approval_items
from iaso.confirm import checked
from iaso.hosts.codex.tools import _answers
from iaso.understand import premise
from understand.fakes import as_worker
from understand.test_auto_model import _plain_answer, world  # noqa: F401
from understand.test_judge_job import SESSION

pytestmark = [pytest.mark.sr("SR-611"), pytest.mark.sr("SR-612")]


def test_codex_repeated_wording_keeps_native_ids():
    data = {
        "tool_input": {
            "questions": [
                {"id": key, "question": "Same?"} for key in ("first", "second", "unanswered")
            ]
        },
        "tool_response": {
            "answers": {
                "first": {"answers": ["A"]},
                "second": {"answers": ["B"]},
                "unanswered": {"answers": []},
            }
        },
    }
    assert _answers(data) == {"first": "A", "second": "B"}


def bind(root, source, record_id):
    core = open_core(root)
    version = core.index()[record_id].hash
    core.log_append(
        "events",
        "answer-bound",
        {
            "answer": source,
            "asked": {"records": [{"id": record_id, "hash": version}]},
        },
    )


def approve(root, digest, record_id):
    core = open_core(root)
    with as_worker(root, SESSION):
        core.log_append(
            "events",
            "approval",
            {
                "records": approval_items(core, [record_id]),
                "by": "auto-model",
                "prompt_digest": "sha256:x",
                "job": "judge-1",
                "answers": [digest],
                "auto": {"model": "haiku", "confidence": 0.9, "clear": True},
                "answer_lineage": 1,
            },
        )
    return [why for entry, why in checked(open_core(root)) if entry.kind == "approval"]


def test_successive_bindings_reach_selection_and_replay(world):  # noqa: F811
    source = _plain_answer(world, "other")
    for record_id in ("INT-001", "SR-001"):
        bind(world, source, record_id)
    core = open_core(world)
    for record_id in ("INT-001", "SR-001"):
        assert [
            entry.digest for entry in premise.answer_entries(core, core.index()[record_id])
        ] == [source]
    assert approve(world, source, "INT-001") == [None]
    assert approve(world, source, "SR-001") == [None, None]


def test_confirmation_seals_the_version_that_used_the_answer(world):  # noqa: F811
    record_id = "SR-001"
    source = _plain_answer(world, "other")
    bind(world, source, record_id)
    path = world / ".iaso/requirements/SR-001.md"
    original = path.read_text(encoding="utf-8")
    path.write_text(
        original.replace("within two seconds", "within three seconds"), encoding="utf-8"
    )
    core = open_core(world)
    assert [entry.digest for entry in premise.answer_entries(core, core.index()[record_id])] == [
        source
    ]
    assert approve(world, source, record_id) == [None]
    path.write_text(original.replace("within two seconds", "within four seconds"), encoding="utf-8")
    core = open_core(world)
    assert premise.answer_entries(core, core.index()[record_id]) == []
    original_problem, latest_problem = approve(world, source, record_id)
    assert original_problem is None
    assert latest_problem is not None


def test_unresolved_reply_can_be_bound_from_capture_without_copying_words(world):  # noqa: F811
    from iaso.capture.capture import capture
    from iaso.understand.lineage import evidence_for, request_evidence
    from understand.test_judge_job import log_prompt

    request = log_prompt(world, "Allow visitors to export the public report")
    core = open_core(world)
    reply = core.log_append(
        "events",
        "question-answer",
        {
            "session": SESSION,
            "via": "question-tool",
            "lineage": 1,
            "request": request,
            "point": "export scope",
            "question_id": "export-q",
            "question": "Which report?",
            "answer": "Public only. Keep drafts private.",
            "purpose": "intent",
            "asked": {"key": "export-q", "scope": "unresolved", "records": []},
        },
    )
    assert request_evidence(core, request)[0]["status"] == "unresolved"
    assert premise.answer_entries(core, core.index()["SR-001"]) == []
    result = capture(
        core,
        {
            "intent": "INT-001",
            "requirements": [{"statement": "Visitors can export public reports"}],
            "answer_links": [
                {
                    "source": reply.digest,
                    "target": "#1",
                    "passage": [0, 12],
                    "point": "export scope",
                }
            ],
        },
        prompt_digest=request,
    )
    record = core.index()[result.written[0]]
    rows = evidence_for(core, record)
    assert [(row["status"], row["source"], row["passage"]) for row in rows] == [
        ("applicable", reply.digest, [0, 12])
    ]
    assert [row["answer"] for row in premise.answers_of(core, record)] == ["Public only."]
    assert request_evidence(core, request) == []
    assert [event.digest for event in core.events() if event.kind == "question-answer"] == [
        reply.digest
    ]


def test_undo_changes_future_selection_without_rewriting_the_approval(world):  # noqa: F811
    core = open_core(world)
    record_id = "SR-001"
    source = core.log_append(
        "events",
        "question-answer",
        {
            "session": SESSION,
            "via": "question-tool",
            "answer": "Public only",
            "asked": {
                "key": "q",
                "records": [{"id": record_id, "hash": core.index()[record_id].hash}],
            },
        },
    ).digest
    assert approve(world, source, record_id) == [None]
    core = open_core(world)
    core.log_append("events", "answer-unbound", {"key": "q", "session": SESSION})
    assert premise.answer_entries(core, core.index()[record_id]) == []
    original_problem, latest_problem = approve(world, source, record_id)
    assert original_problem is None and latest_problem is not None
