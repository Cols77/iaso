from __future__ import annotations

import json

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


def approve(root, digest, record_id, by="auto-model"):
    core = open_core(root)
    evidence = {"model": "haiku", "confidence": 0.9, "clear": True}
    if by == "auto-judge":
        evidence = {"score": 0.98, "confidence_label": "high",
                    "claim_kind": "example-restatement"}
    with as_worker(root, SESSION):
        core.log_append(
            "events",
            "approval",
            {
                "records": approval_items(core, [record_id]),
                "by": by,
                "prompt_digest": "sha256:x",
                "job": "judge-1",
                "answers": [digest],
                "auto": evidence,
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


@pytest.mark.parametrize("by", ["auto-model", "auto-judge"])
def test_confirmation_seals_the_version_that_used_the_answer(world, by):  # noqa: F811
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
    assert approve(world, source, record_id, by) == [None]
    path.write_text(original.replace("within two seconds", "within four seconds"), encoding="utf-8")
    core = open_core(world)
    assert premise.answer_entries(core, core.index()[record_id]) == []
    original_problem, latest_problem = approve(world, source, record_id, by)
    assert original_problem is None
    assert latest_problem is not None


def test_an_answer_linked_again_after_an_approval_counts_until_the_next_one(world):  # noqa: F811
    record_id = "SR-001"
    source = _plain_answer(world, "other")
    path = world / ".iaso/requirements/SR-001.md"
    original = path.read_text(encoding="utf-8")

    def counts(words):
        path.write_text(original.replace("within two seconds", words), encoding="utf-8")
        core = open_core(world)
        return [e.digest for e in premise.answer_entries(core, core.index()[record_id])] == [source]

    bind(world, source, record_id)
    counts("within three seconds")
    assert approve(world, source, record_id) == [None]
    bind(world, source, record_id)      # the approved wording itself: opens nothing
    assert not counts("within four seconds")
    bind(world, source, record_id)
    assert counts("within four seconds")
    assert counts("within five seconds")        # still a draft (SR-209 EX-4)
    assert approve(world, source, record_id) == [None, None]
    assert counts("within five seconds")
    assert not counts("within six seconds")     # approved since: asked about again (SR-248 EX-9)
    *earlier, latest = approve(world, source, record_id)
    assert earlier == [None, None] and latest is not None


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
    unlinked = capture(core, {"intent": "INT-001", "requirements": [
        {"statement": "Drafts stay private"}]}, prompt_digest=request)
    (named,) = [line for line in unlinked.lines if reply.digest in line]   # report-e51a19e5
    assert "Which report?" in named and "Public only" in named
    assert premise.answers_of(core, core.index()[unlinked.written[0]]) == ()   # named, not linked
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
    assert not any(reply.digest in line for line in result.lines)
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


def test_parallel_worktrees_keep_the_same_id_from_sharing_different_records(tmp_path):
    from ids.gitrepo import add_worktree, make_repo, write

    main = make_repo(tmp_path / "main")
    parallel = add_worktree(main, tmp_path / "parallel", "parallel")
    rid = "SR-001"
    write(main, rid, "Main record", statement="Only public pages use the main cache.")
    write(parallel, rid, "Parallel record", statement="The export defaults to CSV.")
    core = open_core(main)
    answer = _plain_answer(main, "main conversation")
    core = open_core(main)
    core.log_append(
        "events",
        "answer-bound",
        {
            "answer": answer,
            "asked": {"records": [{"id": rid, "hash": core.index()[rid].hash, "branch": "main"}]},
        },
    )
    core = open_core(parallel)
    assert any(event.digest == answer for event in core.events())
    assert premise.answer_entries(core, core.index()[rid], verified_only=True) == []
    core = open_core(main)
    assert [e.digest for e in premise.answer_entries(core, core.index()[rid])] == [answer]


@pytest.mark.parametrize("linked_again", [False, True])
def test_replay_before_and_after_a_renumber_uses_the_same_binding(world, linked_again):  # noqa: F811
    from iaso.understand.lineage import evidence_for

    old_id, new_id = "SR-001", "SR-073"
    source = _plain_answer(world, "other")
    bind(world, source, old_id)
    core = open_core(world)
    old_path = world / core.index()[old_id].path
    earlier = approve(world, source, old_id) if linked_again else []
    if linked_again:    # approved, reworded and linked again before the merge renumbers it
        old_path.write_text(old_path.read_text(encoding="utf-8").replace(
            "within two seconds", "within four seconds"), encoding="utf-8")
        bind(world, source, old_id)
    original = open_core(world).index()[old_id]
    path = old_path.with_name(f"{new_id}.md")
    path.write_text(old_path.read_text(encoding="utf-8").replace(old_id, new_id), encoding="utf-8")
    old_path.unlink()
    core = open_core(world)
    renamed = core.index()[new_id]
    core.log_append(
        "events",
        "renumber",
        {
            "from": old_id,
            "to": new_id,
            "old_hash": original.hash,
            "new_hash": renamed.hash,
        },
    )
    assert [(row["source"], row["reason"]) for row in evidence_for(core, renamed)] == [
        (source, "same record before renumbering"),
    ]
    assert approve(world, source, new_id) == [*earlier, None]

    words = "within four seconds" if linked_again else "within two seconds"
    path.write_text(
        path.read_text(encoding="utf-8").replace(words, "within three seconds"), encoding="utf-8",
    )
    core = open_core(world)
    assert premise.answer_entries(core, core.index()[new_id]) == []
    *accepted, refused = approve(world, source, new_id)
    assert accepted == [*earlier, None] and refused is not None


def test_delayed_answer_stays_on_the_original_when_a_record_splits(world):  # noqa: F811
    from ids.gitrepo import write

    from iaso.contracts import Target
    from iaso.hosts.claude_code.question_answer import _carried

    original = "SR-001"
    successors = ("SR-003", "SR-004")
    core = open_core(world)
    question_target = {"id": original, "hash": core.index()[original].hash}
    for rid in successors:
        write(world, rid, f"Requirement {rid}", statement="A part of the original requirement.")
        core = open_core(world)
        core.add_link(rid, "supersedes", Target(record=original))
    assert _carried(core, [question_target]) == [question_target]


def test_typed_clarification_before_capture_uses_the_original_prompt(world):  # noqa: F811
    from iaso.capture.capture import capture
    from iaso.contracts import Choice, ClarifyQuestion
    from iaso.understand import clarify, files
    from understand.test_judge_job import log_prompt

    request = log_prompt(world, "Add report exports")
    question = "Which reports?"
    clarify.store_gap_questions(
        world,
        SESSION,
        request,
        [
            ClarifyQuestion(
                text=question,
                choices=(
                    Choice("Public", "change", "Publish only public reports"),
                    Choice("All", "change", "Publish all reports"),
                ),
            )
        ],
    )
    text = "Public reports only. Keep drafts private too."
    reply = log_prompt(world, text)
    core = open_core(world)
    job = files.make_job(
        clarify.kind,
        SESSION,
        clarify.SCHEMA_ID,
        {
            "message": {"text": text, "digest": reply},
        },
    )
    result = clarify.apply(
        core,
        job,
        {
            "answers": {"question": question, "evidence": "Public reports only."},
        },
    )
    [entry] = core.log_append_many(
        "events", [(item["kind"], item["payload"]) for item in result.entries]
    )
    assert entry.payload["request"] == request
    assert entry.payload["message_digest"] == reply
    assert {option["label"] for option in entry.payload["options"]} == {"Public", "All"}
    outcome = capture(
        core,
        {
            "intent": "INT-001",
            "decisions": [
                {
                    "question": question,
                    "chosen": "Public reports only",
                    "alternatives": ["All reports"],
                }
            ],
            "answer_links": [
                {
                    "source": entry.digest,
                    "target": "decision:1",
                    "point": question,
                    "passage": [21, 44],
                }
            ],
        },
        prompt_digest=request,
    )
    record = core.index()[outcome.written[0]]
    [answer] = premise.answers_of(core, record, verified_only=True)
    assert answer["answer"] == "Keep drafts private too"


def test_a_refused_link_is_named_with_what_is_wrong(world):  # noqa: F811
    from types import SimpleNamespace

    from iaso.capture.records import CaptureError
    from iaso.understand.lineage import checked_links

    source = _plain_answer(world, "other")
    core = open_core(world)
    prompt = next(e["digest"] for e in map(json.loads, core.paths.prompt_lines()))
    plan = SimpleNamespace(updates=[("SR-001", {})], requirements=[], decisions=[],
                           intent=None, intent_ref=None)
    good = {"source": source, "target": "SR-001", "point": "p"}
    for bad, said in (({**good, "target": "SR-009"}, "link 1: .*the target SR-009"),
                      ({**good, "source": "sha256:none"}, "link 1: no reply .*sha256:none")):
        with pytest.raises(CaptureError, match=said):
            checked_links(core, [bad], plan, prompt)


def test_a_loops_capture_links_an_answer_given_after_a_later_message_in_it(world):  # noqa: F811
    from types import SimpleNamespace

    from iaso.capture.records import CaptureError
    from iaso.understand import cmd_intent, files
    from iaso.understand.lineage import checked_links, unlinked_lines

    core = open_core(world)
    request = next(e["digest"] for e in map(json.loads, core.paths.prompt_lines()))
    loop = cmd_intent.open_loop(world, SESSION, request)

    def stamp(path, opened, built=None):
        data = files.read_json(path)
        data["opened_at"] = opened
        data["stages"]["build"] = {"state": "passed", "at": built} if built else {"state": "open"}
        cmd_intent.save(path, data)

    def answer(session=SESSION):
        return core.log_append("events", "question-answer", {
            "session": session, "question": "Which format?", "options": ["CSV", "JSON"],
            "answer": "CSV", "via": "question-tool", "request": "sha256:go-on"}).digest

    def link(source):
        plan = SimpleNamespace(updates=[("SR-001", {})], requirements=[], decisions=[],
                               intent=None, intent_ref=None)
        raw = [{"source": source, "target": "SR-001", "point": "the format"}]
        return checked_links(open_core(world), raw, plan, request)

    mine, other = answer(), answer("another-session")
    past, later, future = "2020-01-01T00:00:00Z", "2020-01-02T00:00:00Z", "2999-01-01T00:00:00Z"
    stamp(loop, past)
    assert [e.digest for e, *_ in link(mine)] == [mine]
    said = "\n".join(unlinked_lines(open_core(world), request))
    assert mine in said and other not in said
    with pytest.raises(CaptureError, match="must belong to this request"):
        link(other)
    for opened, built in ((future, None), (past, later)):       # before the loop, and after it
        stamp(loop, opened, built)
        with pytest.raises(CaptureError, match="must belong to this request"):
            link(mine)
    stamp(loop, past)
    stamp(cmd_intent.open_loop(world, SESSION, "sha256:" + "b" * 64), later)
    with pytest.raises(CaptureError, match="must belong to this request"):
        link(mine)      # a newer loop's answer
