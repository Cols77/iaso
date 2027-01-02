"""Approval after a question round, and sets approved whole (task 4 of the judge-approval plan).
A record whose premise holds the owner's question-tool answers at its version is approved citing
them, ``by: auto-model``, when the judge model says the intent is clear, its confidence logged and
never compared. An escalated set is one approval, written when every record of it is clear. The
model is a stub."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest

from iaso.api import open_core
from iaso.approvals import approval_items
from iaso.confirm import checked
from iaso.contracts import Target
from iaso.understand import judge, verdict
from understand import test_judge_cascade
from understand.fakes import FakeDispatcher, as_worker
from understand.test_cascade_fast_track import (
    approvals,
    asked,
    build_job,
    judged,
    verdict_of,
    write,
)
from understand.test_judge_cascade import calibrate_to, configure, fast_track_on
from understand.test_judge_job import (
    MESSAGE,
    SESSION,
    intent_text,
    log_prompt,
    requirement_text,
)

world = test_judge_cascade.world   # INT-001 and SR-001 from the owner's logged MESSAGE

ASK = "Should every page load faster, or only the public ones?"
OPTIONS = [{"label": "Public pages (Recommended)", "description": "Only those."},
           {"label": "Every page", "description": "All of them."}]


def owner_answers(root: Path, ids: list[str], answer: str = "Public pages") -> str:
    """The owner answers the judge's question about ``ids`` with the question tool, as the
    PostToolUse hook logs it; returns the entry's digest."""
    core = open_core(root)
    index = core.index()
    return core.log_append("events", "question-answer", {
        "session": SESSION, "question": ASK, "options": OPTIONS, "answer": answer,
        "via": "question-tool", "asked": {
            "job": "judge-0000000000000000", "key": judge.question_key(ASK),
            "records": [{"id": i, "hash": index[i].hash} for i in ids]}}).digest


def model_says(*items: tuple[str, float, bool]) -> FakeDispatcher:
    """The judge model: ``(id, confidence, clear)`` per record, each supported."""
    return FakeDispatcher({"judge": {"verdicts": [
        {"id": i, "verdict": "supported", "confidence": c, "beyond": [], "contradicts": [],
         "clear": clear} for i, c, clear in items]}})


def state(root: Path, record_id: str) -> tuple[str, str | None]:
    status = open_core(root).status([record_id])[record_id]
    return status.confirmation, status.approved_by


def problems(root: Path) -> list[str]:
    return [why for entry, why in checked(open_core(root))
            if entry.kind == "approval" and why]


def reported(root: Path, record_id: str) -> list[Any]:
    from iaso.validate import validate

    return [f for f in validate(open_core(root)) if f.subject == record_id
            or record_id in f.message]


# ---- SR-248 -------------------------------------------------------------------------------


@pytest.mark.sr("SR-248")
def test_ex4_after_the_answers_the_judge_approves_with_both_verdicts_and_the_answers(
        world: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """SR-248 EX-4: the judge model is not sure; the owner
    answers and it then finds the intent clear: approved by auto-model, both verdicts logged and the
    answer kept with the question it answered."""
    core = configure(world)
    fast_track_on(core, monkeypatch, 0.93)
    first = model_says(("SR-001", 0.6, False))
    _, _, applied = judged(core, ["SR-001"], first)
    assert approvals(applied) == [] and asked(first) == ["SR-001"]
    write(world, applied)
    digest = owner_answers(world, ["SR-001"])
    again = model_says(("SR-001", 0.8, True))
    _, _, applied = judged(open_core(world), ["SR-001"], again)
    [approval] = approvals(applied)
    assert approval["by"] == "auto-model" and approval["auto"]["confidence"] == 0.8
    assert approval["answers"] == [digest]
    write(world, applied)
    assert state(world, "SR-001") == ("confirmed", "auto-model")
    core = open_core(world)
    assert [e.payload["score"] for e in core.events()
            if e.kind == "verdict" and e.payload["id"] == "SR-001"] == [0.6, 0.8]
    [answer] = [e.payload for e in core.events() if e.digest == digest]
    assert answer["question"] == ASK and answer["answer"] == "Public pages"


@pytest.mark.sr("SR-209")
def test_ex4_a_typed_answer_still_counts_once_the_record_is_reworded_to_agree(
        world: Path, monkeypatch: pytest.MonkeyPatch, write_record: Any) -> None:
    """SR-209 EX-4: the owner types their own answer (not an option) to the judge's question;
    the agent rewords the requirement to agree, so its hash changes; the judge's next round
    is shown that answer with the reworded record and approves citing it, instead of asking
    the same question again."""
    from iaso.understand import premise

    core = configure(world)
    fast_track_on(core, monkeypatch, 0.93)
    before = core.index()["SR-001"].hash
    digest = owner_answers(world, ["SR-001"], answer="Every page, the admin ones too")
    write_record(world, requirement_text(
        1, "Pages load in two seconds", "Every page loads within two seconds", intent=1,
        examples=(("any page", "it is requested", "it loads within 2 seconds"),)))
    core = open_core(world)
    record = core.index()["SR-001"]
    assert record.hash != before
    assert [e.digest for e in premise.answer_entries(core, record)] == [digest]
    assert premise.premise_of(core, record).answers[0]["answer"] == \
        "Every page, the admin ones too"
    _, _, applied = judged(core, ["SR-001"], model_says(("SR-001", 0.8, True)))
    [approval] = approvals(applied)
    assert approval["by"] == "auto-model" and approval["answers"] == [digest]
    write(world, applied)
    assert state(world, "SR-001") == ("confirmed", "auto-model")


@pytest.mark.sr("SR-248")
def test_ex9_an_answer_the_record_was_confirmed_on_does_not_carry_a_later_edit(
        world: Path, monkeypatch: pytest.MonkeyPatch, write_record: Any) -> None:
    """SR-248 EX-9 beside SR-209 EX-4: once the record is confirmed on the owner's answer, an
    edit of it is a new version the answer was never about: the judge's premise holds no
    answer, nothing is approved on it, and a forged approval citing it is refused."""
    from iaso.understand import premise

    core = configure(world)
    fast_track_on(core, monkeypatch, 0.93)
    digest = owner_answers(world, ["SR-001"])
    _, _, applied = judged(open_core(world), ["SR-001"],
                           model_says(("SR-001", 0.8, True)))
    write(world, applied)
    assert state(world, "SR-001") == ("confirmed", "auto-model")
    write_record(world, requirement_text(
        1, "Pages load in two seconds", "Every page loads within two seconds", intent=1,
        examples=(("any page", "it is requested", "it loads within 2 seconds"),)))
    core = open_core(world)
    record = core.index()["SR-001"]
    assert premise.answer_entries(core, record) == []
    _, _, applied = judged(core, ["SR-001"], model_says(("SR-001", 0.8, True)))
    assert approvals(applied) == []
    with as_worker(world, SESSION):
        core.log_append("events", "approval", {
            "records": approval_items(core, ["SR-001"]), "by": "auto-model",
            "prompt_digest": "sha256:x", "job": "judge-2", "answers": [digest],
            "auto": {"model": "haiku", "confidence": 0.9, "clear": True}})
    assert any("unconfirmed earlier one" in why for why in problems(world))
    assert state(world, "SR-001")[0] == "unconfirmed-edit"     # the forged entry changed nothing


@pytest.mark.sr("SR-248")
def test_ex5_haiku_clear_at_0_8_approves_by_auto_model(
        world: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """SR-248 EX-5: after the answers the judge model (haiku) says the
    intent is clear at 0.8: approved by auto-model (haiku, 0.8), no further question."""
    core = configure(world)
    fast_track_on(core, monkeypatch, 0.93)
    owner_answers(world, ["SR-001"])
    _, _, applied = judged(open_core(world), ["SR-001"],
                           model_says(("SR-001", 0.8, True)))
    [approval] = approvals(applied)
    assert approval["by"] == "auto-model"
    assert (approval["auto"]["model"], approval["auto"]["confidence"],
            approval["auto"]["clear"]) == ("haiku", 0.8, True)
    write(world, applied)
    assert state(world, "SR-001") == ("confirmed", "auto-model")
    assert judge.open_questions(open_core(world), SESSION) == []


@pytest.mark.sr("SR-248")
@pytest.mark.parametrize("by", ["model", "judge"])
def test_a_contradicts_verdict_that_calls_itself_clear_approves_nothing(
        world: Path, monkeypatch: pytest.MonkeyPatch, by: str) -> None:
    """After a round, a verdict that is not supported (the model's, or one
    marked as the decision model's) approves nothing, even when it says the intent is clear."""
    core = configure(world)
    fast_track_on(core, monkeypatch, 0.93)
    owner_answers(world, ["SR-001"])
    job, done, _ = judged(open_core(world), ["SR-001"], model_says(("SR-001", 0.95, True)))
    [raw] = done.answer["verdicts"]
    forged = {**done.answer, "verdicts": [{**raw, "by": by, "verdict": "contradicts",
                                           "contradicts": ["every page, not public ones"],
                                           "clear": True}]}
    applied = judge.apply(open_core(world), job, forged)
    assert approvals(applied) == []


@pytest.mark.sr("SR-248")
def test_an_answer_logged_after_the_job_was_built_approves_nothing(world: Path) -> None:
    """The judge was shown answer A; answer B about the same version is logged before the
    verdict is applied: the verdict cites A only and approves nothing (B is judged next)."""
    first = owner_answers(world, ["SR-001"])
    model = model_says(("SR-001", 0.9, True))
    core = open_core(world)
    job = build_job(core, ["SR-001"])
    done = verdict.cascade(core, job, system="judge", schema={}, dispatcher=model)
    owner_answers(world, ["SR-001"], answer="Every page")
    applied = judge.apply(open_core(world), job, done.answer)
    assert approvals(applied) == []
    assert verdict_of(applied, "SR-001")["answers"] == [first]
    assert any("not shown" in n for n in applied.notes)


# ---- SR-209 -------------------------------------------------------------------------------


@pytest.mark.sr("SR-209")
def test_ex1_the_validated_requirement_is_approved_citing_the_owners_words(
        world: Path) -> None:
    """SR-209 EX-1: the owner's message is in the prompt log and the judge validates the
    requirement against it after the owner's answer: approved on the owner's behalf, citing
    the owner's message and their answer (the pre-intent entry comes with task 6)."""
    digest = owner_answers(world, ["SR-001"])
    core = open_core(world)
    _, _, applied = judged(core, ["SR-001"], model_says(("SR-001", 0.9, True)))
    [approval] = approvals(applied)
    message = hashlib.sha256(MESSAGE.encode("utf-8")).hexdigest()
    assert approval["prompt_digest"] == f"sha256:{message}"
    assert approval["answers"] == [digest] and approval["session"] == SESSION
    write(world, applied)
    assert state(world, "SR-001") == ("confirmed", "auto-model")
    assert problems(world) == []


# ---- SR-251 -------------------------------------------------------------------------------


@pytest.mark.sr("SR-251")
def test_ex2_an_auto_jev_approval_at_0_6_is_refused_and_the_record_stays_proposed(
        world: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """SR-251 EX-2: a worker wrote a by: auto-judge approval at 0.6, under the 0.9 floor: it is
    refused, SR-001 counts as proposed and iaso validate reports the inert entry."""
    core = configure(world)
    calibrate_to(core, 0.43)
    digest = owner_answers(world, ["SR-001"])
    core = open_core(world)
    calibration = next(e for e in core.events() if e.kind == "calibration")
    with as_worker(world, SESSION):
        core.log_append("events", "approval", {
            "records": approval_items(core, ["SR-001"]), "by": "auto-judge",
            "prompt_digest": digest, "answers": [digest], "session": SESSION, "job": "j",
            "auto": {"score": 0.6, "confidence_label": "high", "judge": "judge",
                     "model_version": "jev-1", "calibration": calibration.digest,
                     "claim_kind": "example-restatement", "threshold": 0.43}})
    [why] = problems(world)
    assert "not above" in why
    assert state(world, "SR-001") == ("proposed", None)
    assert reported(world, "SR-001")


# ---- SR-210 -------------------------------------------------------------------------------


@pytest.mark.sr("SR-210")
def test_ex3_an_owner_quoted_approval_written_by_hand_is_not_accepted(
        world: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """SR-210 EX-3: the agent writes an approval by hand with an owner quote (on a host that
    cannot mark its session): it is not accepted and validation reports it."""
    monkeypatch.delenv("IASO_AGENT_SESSION", raising=False)
    core = open_core(world)
    core.log_append("events", "approval", {
        "records": approval_items(core, ["SR-001"]), "by": "owner",
        "prompt_digest": None, "quote": "yes, approve the two-second rule", "quote_digest": None})
    [why] = problems(world)
    assert "by hand" in why
    assert state(world, "SR-001") == ("proposed", None)
    assert reported(world, "SR-001")


@pytest.mark.sr("SR-210")
@pytest.mark.parametrize("source", [{"by": "study-room"}, {"by": "owner", "via": "study-room"}])
def test_ex3_a_study_room_approval_with_no_question_at_that_version_is_not_accepted(
        world: Path, monkeypatch: pytest.MonkeyPatch, source: dict[str, str]) -> None:
    """SR-210 EX-3: an entry saying the owner answered in the study room, with no question
    put at that version: not accepted, and validation reports it."""
    monkeypatch.delenv("IASO_AGENT_SESSION", raising=False)
    core = open_core(world)
    core.log_append("events", "approval", {
        "records": approval_items(core, ["SR-001"]), **source,
        "prompt_digest": None, "quote": None})
    [why] = problems(world)
    assert "no question put at that version" in why
    assert state(world, "SR-001") == ("proposed", None)
    assert reported(world, "SR-001")


# ---- sets ---------------------------------------------------------------------------------


@pytest.fixture
def escalated(repo: Path, write_record) -> Path:
    """INT-001 is an escalated spec; SR-001 and SR-002 derive from it (its set)."""
    digest = log_prompt(repo, MESSAGE)
    write_record(repo, intent_text(1, "I want pages to load faster", "Make pages load faster",
                                   prompt=digest).replace("mode: incremental",
                                                          "mode: escalated"))
    for n in (1, 2):
        write_record(repo, requirement_text(
            n, f"Pages rule {n}", f"Public pages follow rule {n}", intent=1,
            examples=((f"page {n}", "it is requested", f"rule {n} holds"),)))
    return repo


@pytest.mark.sr("SR-248")
def test_ex10_a_clear_member_is_approved_while_its_set_waits(escalated: Path) -> None:
    """The owner, 2026-12-25: "Approve each item alone". With SR-002 unclear the two clear
    records are approved and SR-002 waits; the set is approved once SR-002 is clear too."""
    from iaso.capture.spec import set_state

    ids = ["INT-001", "SR-001", "SR-002"]
    owner_answers(escalated, ids)
    _, _, applied = judged(open_core(escalated), ids, model_says(
        ("INT-001", 0.9, True), ("SR-001", 0.8, True), ("SR-002", 0.9, False)))
    [approval] = approvals(applied)
    assert approval["by"] == "auto-model" and approval["auto"]["confidence"] == 0.8
    assert {r["id"] for r in approval["records"]} == {"INT-001", "SR-001"}
    assert approval["set"]["anchor"] == "INT-001"
    write(escalated, applied)
    assert state(escalated, "SR-001") == ("confirmed", "auto-model")
    assert state(escalated, "SR-002")[0] == "proposed"
    assert set_state(open_core(escalated), "INT-001") == "unconfirmed"
    _, _, applied = judged(open_core(escalated), ["SR-002"],
                           model_says(("SR-002", 0.7, True)))
    [approval] = approvals(applied)
    assert [r["id"] for r in approval["records"]] == ["SR-002"]
    write(escalated, applied)
    assert {state(escalated, i) for i in ids} == {("confirmed", "auto-model")}
    assert set_state(open_core(escalated), "INT-001") == "approved"
    assert problems(escalated) == []


@pytest.mark.sr("SR-248", "SR-612")
def test_judging_one_member_never_approves_another_on_an_earlier_pass(escalated: Path) -> None:
    """The owner, 2026-12-25: never reuse an earlier pass after a later correction. A judge
    round approves only the records it judged."""
    ids = ["INT-001", "SR-001", "SR-002"]
    owner_answers(escalated, ids)
    _, _, applied = judged(open_core(escalated), ids, model_says(
        ("INT-001", 0.9, True), ("SR-001", 0.9, True), ("SR-002", 0.9, False)))
    _logged(escalated, *[e for e in applied.entries if e["kind"] == "verdict"])  # passed only
    owner_answers(escalated, ["SR-001"], "Every page")     # then the owner corrected it
    _, _, applied = judged(open_core(escalated), ["SR-002"],
                           model_says(("SR-002", 0.9, True)))
    assert [r["id"] for a in approvals(applied) for r in a["records"]] == ["SR-002"]


def test_an_answer_to_the_agents_own_question_reaches_the_judge_of_the_same_session(
        world: Path) -> None:
    """Case report-4c7b844d: the owner answered the agent's own question (no judge question,
    so no ``asked``) in the session that spoke the record's message; the judge of the record,
    wherever it runs, is shown that answer instead of asking it again."""
    from iaso.understand import premise

    digest = open_core(world).log_append("events", "question-answer", {
        "session": SESSION, "question": "Build it now or only review it?",
        "options": OPTIONS, "answer": "Build it now", "via": "question-tool"}).digest
    core = open_core(world)
    record = core.index()["SR-001"]
    assert [e.digest for e in premise.answer_entries(core, record)] == [digest]


@pytest.mark.sr("SR-450")
def test_a_decisions_own_answers_are_found_in_the_one_scan_of_the_log() -> None:
    """SR-450 EX-3: a decision is judged with the answer it was written from, and finding it
    reads the event log once for the job, not once more for each decision."""
    from types import SimpleNamespace as NS

    from iaso.understand import premise

    class Counted(list):
        scans = 0

        def __iter__(self):  # type: ignore[no-untyped-def]
            Counted.scans += 1
            return super().__iter__()

    events = Counted([NS(kind="question-answer", digest=f"sha256:{n}", payload={
        "question": f"Question {n}?", "answer": "Yes", "via": "question-tool"}) for n in range(3)])
    core = NS(events=lambda: events)
    for n in range(3):
        fields = {"question": f"question  {n}?", "chosen": "Yes (kept)"}
        decision = NS(kind="decision", fields=fields)
        assert [e.digest for e in premise.decided_by(core, decision)] == [f"sha256:{n}"]
    assert Counted.scans == 1


@pytest.mark.sr("SR-372")
def test_a_quiet_set_at_the_accept_bar_is_approved_whole_from_the_request(
        escalated: Path) -> None:
    """Owner, 2026-12-12 ("Request at 0.90, else ask"): no answer on file, every record of the
    set supported and clear at 0.90 or more: one approval of the whole set, citing no answer."""
    ids = ["INT-001", "SR-001", "SR-002"]
    _, _, applied = judged(open_core(escalated), ids, model_says(
        ("INT-001", 0.92, True), ("SR-001", 0.9, True), ("SR-002", 0.95, True)))
    [approval] = approvals(applied)
    assert {r["id"] for r in approval["records"]} == set(ids)
    assert approval["by"] == "auto-model" and approval["auto"]["confidence"] == 0.9
    assert approval["set"]["anchor"] == "INT-001" and "answers" not in approval
    assert approval["prompt_digest"]
    write(escalated, applied)
    assert problems(escalated) == []
    assert {state(escalated, i) for i in ids} == {("confirmed", "auto-model")}


@pytest.mark.sr("SR-372")
def test_a_quiet_set_record_below_the_bar_goes_back_to_the_agent_first(
        escalated: Path) -> None:
    """Owner, 2026-12-12 ("Agent investigates first"): 0.80 is too low to approve without an
    answer; the first time, the record goes back to the agent to reread the request, and no
    question reaches the owner. The clear records of its set are approved (SR-248 EX-10)."""
    ids = ["INT-001", "SR-001", "SR-002"]
    _, _, applied = judged(open_core(escalated), ids, model_says(
        ("INT-001", 0.92, True), ("SR-001", 0.8, True), ("SR-002", 0.95, True)))
    [approval] = approvals(applied)
    assert [r["id"] for r in approval["records"]] == ["INT-001", "SR-002"]
    assert judge.open_questions(open_core(escalated), SESSION) == []
    assert any("cannot approve SR-001" in n and "reword, narrow or split" in n
               for n in applied.notes)
    # never silent: the job's waiting note names it and why (the job-note the worker logs)
    assert any("SR-001: waits for the agent to reword it: the judge's confidence 0.80 is "
               "below 0.90" in n for n in applied.notes)


@pytest.mark.sr("SR-372")
def test_a_reworded_set_record_still_below_the_bar_asks_the_owner(
        escalated: Path, write_record: Any) -> None:
    """Owner, 2026-12-12: once the agent changed the record and the judge still reads it
    below the bar, one question names it; nothing is approved."""
    ids = ["INT-001", "SR-001", "SR-002"]
    _, _, applied = judged(open_core(escalated), ids, model_says(
        ("INT-001", 0.92, True), ("SR-001", 0.8, True), ("SR-002", 0.95, True)))
    write(escalated, applied)
    write_record(escalated, requirement_text(
        1, "Pages rule 1", "Public pages follow rule 1 on every request", intent=1,
        examples=(("page 1", "it is requested", "rule 1 holds"),)))
    _, _, again = judged(open_core(escalated), ["SR-001"],
                         model_says(("SR-001", 0.85, True)))
    assert approvals(again) == []
    [question] = judge.open_questions(open_core(escalated), SESSION)
    assert [r["id"] for r in question["records"]] == ["SR-001"]
    assert not any("cannot approve" in n for n in again.notes)


def _yes_to(root: Path, question: dict[str, Any]) -> None:
    """The owner's yes to that stored judge question, as the answer hook logs it."""
    open_core(root).log_append("events", "question-answer", {
        "session": SESSION, "question": question["question"], "options": question["options"],
        "answer": question["options"][0]["label"], "via": "question-tool", "asked": {
            k: question[k] for k in ("job", "key", "principle", "records")}})


def _judge_asks(root: Path, *says: tuple[str, float, bool]) -> tuple[Any, list[dict[str, Any]]]:
    _, _, applied = judged(open_core(root), [says[0][0]], model_says(*says))
    write(root, applied)
    return applied, judge.open_questions(open_core(root), SESSION)


def _replaces(root: Path) -> None:
    open_core(root).add_link("SR-001", "supersedes", Target(record="SR-009"))


@pytest.mark.sr("SR-747")
def test_attempt_a_link_added_after_the_judges_own_question_is_not_approved(
        world: Path, write_record: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """The judge's "as it is worded now" says what the record replaces; a yes given before it
    said so approves nothing, and is asked about once more."""
    write_record(world, requirement_text(9, "Older rule", "Pages load some day", intent=1))
    fast_track_on(configure(world), monkeypatch, 0.93)
    owner_answers(world, ["SR-001"])
    _, [question] = _judge_asks(world, ("SR-001", 0.6, False))
    assert "as it is worded now" in question["question"]
    assert "replaces" not in question["question"]
    _yes_to(world, question)
    _replaces(world)
    applied, [again] = _judge_asks(world, ("SR-001", 0.9, True))
    assert approvals(applied) == [] and state(world, "SR-001")[0] == "proposed"
    assert "also replaces Older rule." in again["question"] and again["key"] != question["key"]
    _yes_to(world, again)
    applied, _ = _judge_asks(world, ("SR-001", 0.9, True))
    assert approvals(applied) and state(world, "SR-001") == ("confirmed", "auto-model")


@pytest.mark.sr("SR-747")
def test_attempt_the_question_about_a_large_requests_reading_says_it_too(
        escalated: Path, write_record: Any) -> None:
    write_record(escalated, requirement_text(9, "Older rule", "Pages load some day", intent=1))
    ids = ["INT-001", "SR-001", "SR-002"]
    write(escalated, judged(open_core(escalated), ids, model_says(
        ("INT-001", 0.92, True), ("SR-001", 0.8, True), ("SR-002", 0.95, True)))[2])
    write_record(escalated, requirement_text(
        1, "Pages rule 1", "Public pages follow rule 1 on every request", intent=1,
        examples=(("page 1", "it is requested", "rule 1 holds"),)))
    _, [question] = _judge_asks(escalated, ("SR-001", 0.85, True))
    assert "does not say clearly enough" in question["question"]
    _yes_to(escalated, question)
    _replaces(escalated)
    applied, [again] = _judge_asks(escalated, ("SR-001", 0.95, True))
    assert approvals(applied) == []
    assert "also replaces Older rule." in again["question"]
    _yes_to(escalated, again)
    assert approvals(_judge_asks(escalated, ("SR-001", 0.95, True))[0])


NO_ROUND = "auto-model approval without a question round (it cites no answer)"


def _logged(repo: Path, *entries: dict[str, Any]) -> None:
    from types import SimpleNamespace

    write(repo, SimpleNamespace(entries=list(entries)))


@pytest.mark.sr("SR-372")
def test_an_approval_citing_no_answer_with_an_empty_set_is_refused(escalated: Path) -> None:
    """A hand-made auto-model approval with ``set: {}`` and its own high confidence confirms
    nothing: the set must be a real escalated set."""
    ids = ["INT-001", "SR-001", "SR-002"]
    _, _, applied = judged(open_core(escalated), ids, model_says(
        ("INT-001", 0.95, True), ("SR-001", 0.95, True), ("SR-002", 0.95, True)))
    verdicts = [e for e in applied.entries if e["kind"] == "verdict"]
    [approval] = approvals(applied)
    _logged(escalated, *verdicts, {"kind": "approval", "payload": {**approval, "set": {}}})
    assert problems(escalated) == [NO_ROUND]
    assert {state(escalated, i)[0] for i in ids} == {"proposed"}


@pytest.mark.sr("SR-372")
def test_an_approval_citing_no_answer_over_a_below_bar_verdict_is_refused(
        escalated: Path) -> None:
    """The approval's own confidence is never trusted: the logged verdict of SR-001 at 0.80
    refuses an approval of the set that claims 0.95."""
    ids = ["INT-001", "SR-001", "SR-002"]
    _, _, high = judged(open_core(escalated), ids, model_says(
        ("INT-001", 0.95, True), ("SR-001", 0.95, True), ("SR-002", 0.95, True)))
    [approval] = approvals(high)
    _, _, low = judged(open_core(escalated), ids, model_says(
        ("INT-001", 0.95, True), ("SR-001", 0.8, True), ("SR-002", 0.95, True)))
    _logged(escalated, *[e for e in low.entries if e["kind"] == "verdict"],
            {"kind": "approval", "payload": approval})
    assert problems(escalated) == [NO_ROUND]
    assert {state(escalated, i)[0] for i in ids} == {"proposed"}


@pytest.mark.sr("SR-372")
def test_a_high_score_that_contradicts_or_is_unclear_is_never_approved_from_the_request(
        escalated: Path) -> None:
    """A set record at 0.95 that carries ``contradicts``, or that the judge does not read as
    clear, is not approved from the request; the agent is told why, not "below the bar"."""
    ids = ["INT-001", "SR-001", "SR-002"]
    model = FakeDispatcher({"judge": {"verdicts": [
        {"id": "INT-001", "verdict": "supported", "confidence": 0.95, "beyond": [],
         "contradicts": [], "clear": True},
        {"id": "SR-001", "verdict": "supported", "confidence": 0.95, "beyond": [],
         "contradicts": ["the owner wants every page"], "clear": True},
        {"id": "SR-002", "verdict": "supported", "confidence": 0.95, "beyond": [],
         "contradicts": [], "clear": False}]}})
    _, _, applied = judged(open_core(escalated), ids, model)
    [approval] = approvals(applied)
    assert [r["id"] for r in approval["records"]] == ["INT-001"]
    assert any("SR-001 (it contradicts the request)" in n for n in applied.notes)
    assert any("SR-002 (the judge does not read it as clear)" in n for n in applied.notes)
    assert not any("0.95 is below" in n for n in applied.notes)


def _high_set(repo: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The verdict entries and the (unwritten) set approval of an all-0.95 quiet set."""
    _, _, applied = judged(open_core(repo), ["INT-001", "SR-001", "SR-002"], model_says(
        ("INT-001", 0.95, True), ("SR-001", 0.95, True), ("SR-002", 0.95, True)))
    [approval] = approvals(applied)
    return [e for e in applied.entries if e["kind"] == "verdict"], approval


def _refused(repo: Path, *entries: dict[str, Any]) -> None:
    _logged(repo, *entries)
    assert problems(repo) == [NO_ROUND]
    assert {state(repo, i)[0] for i in ("INT-001", "SR-001", "SR-002")} == {"proposed"}


@pytest.mark.sr("SR-372")
@pytest.mark.parametrize("change", ["superset", "stale hash", "not an anchor"])
def test_a_request_approval_naming_anything_but_set_records_as_judged_is_refused(
        escalated: Path, change: str) -> None:
    """The re-check of an approval from the request: the anchor is a real escalated set, the
    approval names only its records, each at the hash its verdict was given at."""
    verdicts, approval = _high_set(escalated)
    records = list(approval["records"])
    edited = {"superset": {"records": [*records, {"id": "SR-099", "hash": "sha256:" + "0" * 64}]},
              "stale hash": {"records": [*records[:-1], {**records[-1],
                                                         "hash": "sha256:" + "0" * 64}]},
              "not an anchor": {"set": {**approval["set"], "anchor": "SR-001"}}}[change]
    _refused(escalated, *verdicts, {"kind": "approval", "payload": {**approval, **edited}})


@pytest.mark.sr("SR-372")
def test_a_request_approval_logged_before_its_verdicts_is_refused(escalated: Path) -> None:
    verdicts, approval = _high_set(escalated)
    _refused(escalated, {"kind": "approval", "payload": approval}, *verdicts)


@pytest.mark.sr("SR-372")
def test_a_verdict_is_written_by_the_judge_job_worker_only(escalated: Path) -> None:
    """A verdict can carry a set approval from the request, so the log refuses one written
    outside the worker."""
    from iaso.log import LogError

    verdicts, _ = _high_set(escalated)
    with pytest.raises(LogError, match="worker only"):
        open_core(escalated).log_append("events", "verdict", verdicts[0]["payload"])


@pytest.mark.sr("SR-372")
@pytest.mark.parametrize("owner", ["answer", "rejection"])
def test_owner_words_after_the_verdict_refuse_a_request_approval(
        escalated: Path, owner: str) -> None:
    """The owner answered about SR-001, or rejected it, after its verdict: the approval from
    the request text no longer stands."""
    verdicts, approval = _high_set(escalated)
    _logged(escalated, *verdicts)
    if owner == "answer":
        owner_answers(escalated, ["SR-001"])
    else:
        record = open_core(escalated).index()["SR-001"]
        open_core(escalated).log_append("events", "rejection", {
            "by": "owner-answer", "session": SESSION, "job": "judge-0000000000000000",
            "records": [{"id": "SR-001", "hash": record.hash}], "reason": "intent-change"})
    _refused(escalated, {"kind": "approval", "payload": approval})
