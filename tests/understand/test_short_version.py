"""SR-614 EX-2: words too long for the judge become one question with a shorter version of them;
the owner's confirmation or correction is what the judge reads, and nothing before it."""

from __future__ import annotations

import pytest
from host.test_answer_rejudge import answer

from iaso.api import open_core
from iaso.contracts import DispatchError
from iaso.present import owner_text
from iaso.understand import judge, lineage, premise, queue, short, verdict
from understand.fakes import FakeDispatcher
from understand.test_judge_cascade import StubJev, configure, fast_track_on
from understand.test_judge_cascade import world as world
from understand.test_judge_job import SESSION, intent_text, log_prompt

pytestmark = pytest.mark.sr("SR-614")

SHORT = "On 9 Oct 2025 you said public pages only, within two seconds."
LONG = "Public pages only. " + "log line\n" * 8_000


def say(core, rid, text, at=1760000000.0):
    record = core.index()[rid]
    core.log_append_many("events", [("question-answer", {
        "session": SESSION, "via": "question-tool", "question": f"Which pages ({at})?",
        "answer": text, "asked": {"key": f"k{at}", "records": [
            {"id": rid, "hash": record.hash}]}})], at=at)


def model(first=SHORT, after_a_no=""):
    return FakeDispatcher({
        "short": lambda job: {"short": after_a_no if job.inputs["refused"] else first},
        "judge": lambda job: {"verdicts": [
            {"id": r["id"], "verdict": "supported", "confidence": .95, "clear": True}
            for r in job.inputs["records"]]}})


def judged(root, dispatcher, decider=None, ids=("SR-001",)):
    core = open_core(root)
    job = judge.build(core, SESSION, records=list(ids))
    return core, job, verdict.cascade(core, job, system="judge", schema={}, decider=decider,
                                      dispatcher=dispatcher)


def held(root, dispatcher, **kw):
    with pytest.raises(verdict.Waiting) as wait:
        judged(root, dispatcher, **kw)
    return wait.value


def asked(root):
    return judge.open_questions(open_core(root), SESSION)


def reply(root, hook_input, monkeypatch, picked, read=None):
    monkeypatch.setattr("iaso.understand.dispatch.configured", lambda core, **kw: FakeDispatcher(
        {"read": read or {}}))
    q = asked(root)[0]
    answer(root, hook_input, q["question"], picked, options=q["options"])


def seen(dispatcher):
    return [c["user"] for c in dispatcher.calls if c["kind"] == "judge"]


@pytest.fixture
def long(world):  # noqa: F811
    say(configure(world), "SR-001", LONG)
    return world


def test_too_long_asks_the_owner_once_and_holds_the_record_until_they_answer(long):
    ai, decision = model(), StubJev(.99)
    wait = held(long, ai, decider=decision)
    assert "SR-001" in wait.line and "60,000" in wait.line
    assert "until the owner answers" in wait.line
    q, = asked(long)
    assert SHORT in q["question"] and len(q["question"]) < 2_000
    assert [o["label"] for o in q["options"]] == [owner_text.SHORT_YES, owner_text.SHORT_NO]
    assert [r["id"] for r in q["records"]] == ["SR-001"]
    calls = len(ai.calls)
    held(long, ai, decider=decision)                    # still held, not written or asked again
    assert len(ai.calls) == calls and len(asked(long)) == 1
    assert not decision.calls and not seen(ai)          # neither model reviewed the record


def test_the_confirmed_short_version_is_judged_in_place_of_the_long_words(
        long, hook_input, monkeypatch):
    say(open_core(long), "SR-001", "Every page from now on.", at=1770000000.0)
    ai = model()
    held(long, ai)
    reply(long, hook_input, monkeypatch, owner_text.SHORT_YES)
    assert not asked(long)
    core, job, result = judged(long, ai)
    text, = seen(ai)
    assert SHORT in text and owner_text.SHORT_YES in text and "log line" not in text
    entry = short.fold(core, job.inputs["records"][0])["premise"]
    first = entry["messages"][0]
    # no newer than the words it stands for: what the owner said later stays later, whole
    assert first["short"] and first["date"] == "2025-10-09T08:53:20Z"
    assert [a["answer"] for a in entry["answers"]] == ["Every page from now on."]
    # the approval rests on the owner's own answers, never on their yes to the short version
    approval, = [e["payload"] for e in judge.apply(core, job, result.answer).entries
                 if e["kind"] == "approval"]
    record = core.index()["SR-001"]
    whole = [e.digest for e in premise.answer_entries(core, record, verified_only=True)]
    assert approval["answers"] == whole and len(whole) == 2
    assert LONG.strip() in {str(e.payload.get("answer")).strip() for e in core.events()}
    row = next(r for r in lineage.evidence_for(core, record) if SHORT in str(r["question"]))
    assert row["status"] == "excluded" and "short version" in row["reason"]


def test_a_yes_to_the_short_version_alone_approves_nothing(world, hook_input, monkeypatch):  # noqa: F811
    digest = log_prompt(world, LONG)
    (world / ".iaso/intents/INT-001.md").write_text(
        intent_text(1, "Public pages only.", "Make pages load faster", prompt=digest))
    configure(world)
    ai = model()
    held(world, ai)
    reply(world, hook_input, monkeypatch, owner_text.SHORT_YES)
    core, job, result = judged(world, ai)
    assert SHORT in seen(ai)[0]
    entries = judge.apply(core, job, result.answer).entries
    assert "verdict" in {e["kind"] for e in entries}
    assert "approval" not in {e["kind"] for e in entries}


def test_a_correction_is_read_as_the_owner_wrote_it(long, hook_input, monkeypatch):
    ai, fix = model(), "Almost: three seconds, not two."
    held(long, ai)
    reply(long, hook_input, monkeypatch, fix, read={"entries": [{
        "id": "reply", "answer": "change", "option": None, "confidence": .99, "evidence": fix}]})
    judged(long, ai)
    text, = seen(ai)
    assert SHORT in text and fix in text and "log line" not in text


def test_a_refused_short_version_is_never_read_and_another_is_asked(
        long, hook_input, monkeypatch):
    ai = model(SHORT, "You said public pages only.")
    held(long, ai)
    reply(long, hook_input, monkeypatch, owner_text.SHORT_NO)
    held(long, ai)
    assert not seen(ai)
    assert SHORT in ai.jobs[-1].inputs["refused"][0]    # told what was wrong
    q, = asked(long)
    assert "You said public pages only." in q["question"]
    reply(long, hook_input, monkeypatch, owner_text.SHORT_YES)
    judged(long, ai)
    assert SHORT not in seen(ai)[0] and "You said public pages only." in seen(ai)[0]


def test_a_typed_no_refuses_the_version_like_the_option(long, hook_input, monkeypatch):
    ai = model(after_a_no="You said public pages only.")
    held(long, ai)
    reply(long, hook_input, monkeypatch, "no", read={"entries": [{
        "id": "reply", "answer": "change", "option": owner_text.SHORT_NO, "confidence": .99,
        "evidence": "no"}]})
    held(long, ai)
    assert not seen(ai) and "You said public pages only." in asked(long)[0]["question"]


@pytest.mark.parametrize("last", ["typed", owner_text.SHORT_TYPE, owner_text.SHORT_LEAVE])
def test_after_two_refused_versions_the_owner_says_it_and_no_third_is_offered(
        long, hook_input, monkeypatch, last):
    ai = model(after_a_no="You said public pages only.")
    for _ in range(2):
        held(long, ai)
        reply(long, hook_input, monkeypatch, owner_text.SHORT_NO)
    drafts = len(ai.calls)
    held(long, ai)
    q, = asked(long)
    assert len(ai.calls) == drafts
    assert "in your own words" in q["question"] and len(q["question"]) < 2_000
    assert "You said public pages only." in q["question"] and SHORT not in q["question"]
    if last == "typed":
        own = "Public pages, three seconds."
        reply(long, hook_input, monkeypatch, own, read={"entries": [{
            "id": "reply", "answer": "change", "option": None, "confidence": .99,
            "evidence": own}]})
        judged(long, ai)
        assert own in seen(ai)[0] and "log line" not in seen(ai)[0]
    else:
        reply(long, hook_input, monkeypatch, last)
        held(long, ai)
        assert not asked(long) and not seen(ai) and len(ai.calls) == drafts


def test_an_answer_taken_back_holds_the_record_again(long, hook_input, monkeypatch):
    held(long, model())
    reply(long, hook_input, monkeypatch, owner_text.SHORT_YES)
    core = open_core(long)
    key = next(e.payload["asked"]["key"] for e in core.events() if short.is_short(
        e.payload.get("asked")))
    core.log_append("events", "answer-unbound", {"key": key, "session": SESSION})
    ai = model()
    held(long, ai)
    assert not seen(ai)


@pytest.mark.parametrize("said", ["", "x" * (short.SHORT_MAX + 1)])
def test_a_missing_or_overlong_short_version_is_not_asked_and_never_cut(long, said):
    wait = held(long, model(said))
    assert not asked(long) and "until the whole record fits" in wait.line


@pytest.mark.parametrize("ai", [FakeDispatcher(reason="offline"), FakeDispatcher(
    {"short": DispatchError("run", "offline")})])
def test_with_no_model_to_shorten_the_job_is_tried_again_later(long, ai):
    wait = held(long, ai)
    assert "offline" in wait.cause and not queue.PERMANENT.search(wait.cause)
    assert not asked(long)
    assert queue.PERMANENT.search(held(long, model()).cause)    # asked: the answer runs it


def test_the_whole_of_a_very_long_text_is_read_in_parts(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(short, "PART_MAX", 50_000)
    say(configure(world), "SR-001", LONG * 2 + "THE LAST WORD")
    ai = model()
    held(world, ai)
    words = [j.inputs["words"] for j in ai.jobs]
    assert len(words) > 2 and max(map(len, words)) <= short.PART_MAX
    assert "THE LAST WORD" in "".join(words) and "".join(words).count("log line") == 16_000


def test_only_the_longest_words_are_shortened_and_records_that_fit_are_judged(
        long, monkeypatch):
    say(open_core(long), "SR-001", "Every page.", at=1770000000.0)
    fast_track_on(open_core(long), monkeypatch)
    ai = model()
    _, _, result = judged(long, ai, ids=("INT-001", "SR-001"))
    assert [v["id"] for v in result.answer["verdicts"]] == ["INT-001"]
    assert [r["id"] for r in result.left] == ["SR-001"]
    assert "Every page." not in ai.jobs[0].inputs["words"]


def test_words_that_fit_are_read_whole_even_after_a_short_version(
        long, hook_input, monkeypatch):
    held(long, model())
    reply(long, hook_input, monkeypatch, owner_text.SHORT_YES)
    monkeypatch.setattr(verdict, "INPUT_MAX", 200_000)
    ai = model()
    judged(long, ai)
    assert "log line" in seen(ai)[0] and SHORT not in seen(ai)[0]
