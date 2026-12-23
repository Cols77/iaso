"""INT-170 plan item P15 (SR-609): each judge question is kept once, whole, in the one shared
store (iaso.questions) under one identity; a session only points to it. An answer closes the
identity whatever wording the owner saw; a rewording is checked by the judge for meaning before
it is shown; a question an ended session left is asked by the live session working on its
records. Acceptance tests: they fail until the store keeps identities."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from core.test_stage_wiring import _low, _run, loop  # noqa: F401  loop: fixture
from host.test_answer_closes_copies import OPTIONS
from host.test_answer_rejudge import SESSION, answer, world  # noqa: F401  world: fixture
from understand.fakes import FakeDispatcher

from iaso import questions
from iaso.api import open_core
from iaso.understand import files, jobs, judge

pytestmark = pytest.mark.sr("SR-609")

FIRST = "Should every page load faster, or only the public ones?"
AGAIN = "Which pages should get faster: the public ones or all of them?"
OFFLINE = "Should the faster pages also work offline?"


def _ask(root: Path, session: str, text: str, principle: str, job: str,
         record: str = "SR-001", rejudged: bool = False) -> None:
    """The judge raises ``text`` about ``record`` in ``session`` (its own job each time);
    ``rejudged``: as a judge job that judged ``record`` again (it replaces what it asked)."""
    from types import SimpleNamespace

    core = open_core(root)
    question = {
        "key": judge.question_key(text), "job": job, "principle": principle,
        "records": [{"id": record, "hash": core.index()[record].hash}],
        "question": text, "header": "Which pages", "options": OPTIONS}
    if rejudged:
        judge._write_questions(core, SimpleNamespace(session=session), {record}, [question])
    else:
        judge.add_question(core, session, question)


def _answer_saying(root: Path, hook_input: Any, question: str, picked: str) -> str:
    """``answer`` through the question-answer hook; what it tells the agent."""
    from host.test_answer_rejudge import question_answer

    shown = [{"label": "Public pages (Recommended)", "description": "Only those."},
             {"label": "Every page", "description": "All of them."}]
    payload = hook_input("PostToolUse", tool_name="AskUserQuestion", tool_input={
        "questions": [{"question": question, "header": "Pages", "options": shown,
                       "multiSelect": False}]},
        tool_response={"answers": {question: picked}}, session_id=SESSION)
    out = io.StringIO()
    assert question_answer.main(stdin=io.StringIO(payload), stdout=out, root=root) == 0
    return out.getvalue()


def _on(root: Path, record: str) -> list[dict[str, Any]]:
    return [q for q in questions.open_(root) if record in json.dumps(q.get("records"))]


@pytest.mark.sr("SR-609")
def test_609_ex1_a_point_re_raised_in_other_words_is_one_question_one_answer_closes(
        world: Path, hook_input: Any) -> None:  # noqa: F811
    """The case seen on 2026-12-14: the judge asked a point, re-raised it in other words, and
    the answer to the later wording left the first one open in the shared store, holding the
    loop."""
    _ask(world, SESSION, FIRST, "pages", "judge-0000000000000001")
    _ask(world, SESSION, AGAIN, "pages", "judge-0000000000000002", rejudged=True)
    kept = _on(world, "SR-001")
    assert len(kept) == 1, f"the same point is kept {len(kept)} times: {kept}"
    one = kept[0]
    hash_001 = open_core(world).index()["SR-001"].hash
    assert one.get("id") and one.get("options") and hash_001 in json.dumps(one), \
        f"the store does not keep the question whole (identity, options, versions): {one}"
    answer(world, hook_input, AGAIN, "Every page")
    assert _on(world, "SR-001") == [], "the answer to the later wording left the point open"
    assert judge.open_anywhere(open_core(world)) == []


@pytest.mark.sr("SR-609")
def test_609_a_session_points_to_its_questions_and_holds_no_copy(world: Path) -> None:  # noqa: F811
    _ask(world, SESSION, FIRST, "pages", "judge-0000000000000001")
    held = files.read_json(judge.questions_path(world, SESSION))
    held = held if isinstance(held, list) else []
    assert held and all("question" not in q and "options" not in q for q in held
                        if isinstance(q, dict)), \
        f"the session keeps a copy of the question, not a pointer: {held}"
    (stored,) = questions.open_(world)
    assert json.dumps(held).count(str(stored.get("id"))) == 1, \
        "the session's pointer does not name the stored question's identity"


@pytest.mark.sr("SR-609")
def test_609_ex2_a_rewording_that_asks_something_else_gives_back_the_originals(
        world: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from iaso.understand import cmd_question, worker

    _ask(world, SESSION, FIRST, "pages", "judge-0000000000000001")
    _ask(world, SESSION, OFFLINE, "offline", "judge-0000000000000002")
    merged = "Should the site be faster offline?"
    assert cmd_question.run("question", [
        "--root", str(world), "--session", SESSION, "reword", "--covers", FIRST,
        "--covers", OFFLINE, "--question", merged, "--header", "Pages",
        "--options", json.dumps(OPTIONS)]) == 0
    checks = [j for j in jobs.queued(world, SESSION) if merged in json.dumps(j.inputs)]
    assert checks, "no judge check of the new wording's meaning was queued"
    fake = FakeDispatcher(script=lambda job: {"same": False,
                                              "why": "it asks one thing; the two asked two"})
    monkeypatch.setattr("iaso.understand.dispatch.configured", lambda *a, **k: fake)
    for job in checks:
        worker.run_once(open_core(world), SESSION, job.id)
    shown = [str(w.get("question")) for w in judge.reworded(world, SESSION)]
    assert merged not in shown, "a wording the judge found asks something else is still shown"
    waiting = sorted(str(q["question"]) for q in judge.open_questions(open_core(world), SESSION))
    assert waiting == sorted([FIRST, OFFLINE]), f"the originals are not asked: {waiting}"


@pytest.mark.sr("SR-609")
def test_609_reword_finds_a_question_held_only_in_the_shared_store(
        world: Path, capsys: pytest.CaptureFixture[str]) -> None:  # noqa: F811
    from iaso.understand import cmd_question

    questions.raise_(world, "s-ended", FIRST, ["SR-001"])
    capsys.readouterr()
    code = cmd_question.run("question", [
        "--root", str(world), "--session", SESSION, "reword", "--covers", FIRST,
        "--question", "Which pages should get faster?", "--header", "Pages",
        "--options", json.dumps(OPTIONS)])
    assert code == 0, f"reword did not find the shared store's question: " \
        f"{capsys.readouterr().err}"


@pytest.mark.sr("SR-609")
def test_609_ex3_an_ended_sessions_question_is_asked_at_this_loops_stage_change_and_closed(
        loop: Path, tmp_path: Path, hook_input: Any,  # noqa: F811
        capsys: pytest.CaptureFixture[str]) -> None:
    from iaso import stages
    from iaso.hosts.claude_code import question_answer

    _ask(loop, "s-ended", FIRST, "pages", "judge-0000000000000003", record="SR-040")
    questions.end_session(loop, "s-ended")
    capsys.readouterr()
    assert _run(loop, "gate", "clarify", "--intent", "INT-001", "--findings", _low(tmp_path)) == 1
    said = capsys.readouterr()
    assert FIRST in said.out + said.err, \
        f"the stage change did not ask the ended session's question here: {said.err}"
    mine = questions.for_session(loop, "s1", {"SR-040"})
    assert [q.get("question") for q in mine] == [FIRST], \
        f"the question did not pass to this loop's session: {mine}"
    asked = {"questions": [{"question": FIRST, "header": "Pages", "options": OPTIONS,
                            "multiSelect": False}]}
    payload = hook_input("PostToolUse", tool_name="AskUserQuestion", tool_input=asked,
                         tool_response={"answers": {FIRST: "Every page"}}, session_id="s1")
    assert question_answer.main(stdin=io.StringIO(payload), stdout=io.StringIO(),
                                root=loop) == 0
    assert _on(loop, "SR-040") == [], "the answer here did not close the ended session's question"
    assert _run(loop, "gate", "clarify", "--intent", "INT-001", "--findings", _low(tmp_path)) == 0
    assert stages.active(loop) == ("INT-001", "plan")


@pytest.mark.sr("SR-609")
def test_609_ex2_a_rewording_is_not_shown_before_the_judge_found_it_asks_the_same(
        world: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """P15b (b): the meaning check comes before the wording can be shown, not after it is
    registered."""
    from iaso.understand import cmd_question, worker

    fake = FakeDispatcher(script=lambda job: {"same": True, "why": "the same point"})
    monkeypatch.setattr("iaso.understand.dispatch.configured", lambda *a, **k: fake)
    _ask(world, SESSION, FIRST, "pages", "judge-0000000000000001")
    worded = "Which pages should get faster?"
    assert cmd_question.run("question", [
        "--root", str(world), "--session", SESSION, "reword", "--covers", FIRST,
        "--question", worded, "--header", "Pages", "--options", json.dumps(OPTIONS)]) == 0
    shown = [str(w.get("question")) for w in judge.reworded(world, SESSION)]
    checked = [j for j in fake.jobs if j.kind == "rewordcheck"]
    assert worded not in shown or checked, \
        "the rewording can be shown before the judge checked its meaning"
    for job in [j for j in jobs.queued(world, SESSION) if j.kind == "rewordcheck"]:
        worker.run_once(open_core(world), SESSION, job.id)
    assert worded in [str(w.get("question")) for w in judge.reworded(world, SESSION)], \
        "a rewording the judge found asks the same thing is not shown"


@pytest.mark.sr("SR-609")
def test_609_a_changed_record_rechecks_its_stored_question_without_the_judge_raising_it(
        world: Path) -> None:  # noqa: F811
    """P15b (c): the record a question asks about changes: its stored question is checked again
    (closed, or replaced by one naming it) without waiting for the judge to raise it again."""
    from iaso.capture.capture import capture
    from iaso.understand import files as ufiles

    _ask(world, SESSION, FIRST, "pages", "judge-0000000000000001")
    (stored,) = _on(world, "SR-001")
    capture(open_core(world), {"intent": "INT-001", "updates": [
        {"id": "SR-001", "statement": "Every page loads within two seconds"}]})
    assert open_core(world).index()["SR-001"].hash not in json.dumps(stored["records"]), \
        "the capture did not change SR-001"
    left = _on(world, "SR-001")
    replaced = [q for q in left if q.get("id") != stored["id"]
                and FIRST in json.dumps(q.get("earlier") or [])]
    queued = [j for s in (SESSION, ufiles.CLI_SESSION) for j in jobs.queued(world, s)]
    rechecks = [j for j in queued if str(stored["id"]) in json.dumps(j.inputs)]
    assert stored not in left or replaced or rechecks, \
        f"SR-001 changed and its stored question stands unchecked: {left}"
    for job in rechecks:   # the worker runs the re-check; the judge raises nothing again
        judge._close_rechecked(open_core(world), job)
    assert judge.unanswered(open_core(world), SESSION) == [], \
        "the closed question is still asked in the session that raised it"


@pytest.mark.sr("SR-609")
@pytest.mark.parametrize("principle", ["narrowing assumption",
                                       "unsure reading of a large request"])
def test_609_a_generic_principle_does_not_merge_unrelated_questions(
        world: Path, principle: str) -> None:  # noqa: F811
    """P15b (d): the built-in principles name no point of their own: two of their questions on
    one record are one question only at the same record version and the same wording."""
    one = 'Your words cover more than this reading of them: "public pages". Which do you mean?'
    two = 'Your words cover more than this reading of them: "two seconds". Which do you mean?'
    _ask(world, SESSION, one, principle, "judge-0000000000000001")
    _ask(world, SESSION, two, principle, "judge-0000000000000002")
    kept = sorted(str(q.get("question")) for q in _on(world, "SR-001"))
    assert kept == sorted([one, two]), \
        f"two unrelated {principle!r} questions were merged into one: {kept}"


@pytest.mark.sr("SR-362")
def test_362_an_answer_to_the_replaced_version_closes_the_new_one(
        world: Path, hook_input: Any) -> None:  # noqa: F811
    """The owner's answer 2026-12-23: the judge judged the record again and asked the same
    principle in new words; the owner's answer to the earlier version closes the new one."""
    _ask(world, SESSION, FIRST, "pages", "judge-0000000000000001")
    _ask(world, SESSION, AGAIN, "pages", "judge-0000000000000002", rejudged=True)
    [kept] = _on(world, "SR-001")
    assert kept["question"] == AGAIN and judge.question_key(FIRST) in kept.get("earlier", [])
    said = _answer_saying(world, hook_input, FIRST, "Every page")
    assert _on(world, "SR-001") == [], "the answer to the earlier version left the new one open"
    assert "earlier version was applied" in said and AGAIN in said, said
    assert judge.open_anywhere(open_core(world)) == []


@pytest.mark.sr("SR-609")
def test_609_a_replaced_question_on_another_point_is_not_linked(
        world: Path, hook_input: Any) -> None:  # noqa: F811
    """A replaced question on another principle is no earlier version: an answer to it closes
    nothing now asked, and is said."""
    _ask(world, SESSION, FIRST, "pages", "judge-0000000000000001")
    _ask(world, SESSION, OFFLINE, "offline", "judge-0000000000000002", rejudged=True)
    answer(world, hook_input, FIRST, "Every page")
    [kept] = _on(world, "SR-001")
    assert kept["question"] == OFFLINE and not kept.get("earlier")
    from iaso.hosts.claude_code.question_answer import _say_replaced

    lines: list[str] = []
    _say_replaced(open_core(world), [{"question": FIRST, "answer": "Every page"}], set(),
                  judge.question_key, lines)
    assert len(lines) == 1 and "not counted" in lines[0] and OFFLINE in lines[0], lines


@pytest.mark.sr("SR-609")
def test_609_a_re_raised_question_archives_and_triages_in_its_stored_format(
        world: Path) -> None:  # noqa: F811
    """Review 2026-12-22: {id, hash} records and a key other than the file's name."""
    from iaso import questiontriage

    _ask(world, SESSION, FIRST, "pages", "judge-0000000000000001")
    _ask(world, SESSION, AGAIN, "pages", "judge-0000000000000002", rejudged=True)
    rows = questiontriage.triage(world)
    assert [r.records for r in rows if "SR-001" in r.records] == [["SR-001"]]
    assert questions.archive_keys(world, [judge.question_key(AGAIN)], "test") \
        == [judge.question_key(AGAIN)]
    assert _on(world, "SR-001") == []


@pytest.mark.sr("SR-609")
def test_609_ex2_with_the_judge_down_an_earlier_answer_binds_only_after_the_check(
        world: Path, hook_input: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from iaso.understand import cmd_question, worker

    _ask(world, SESSION, FIRST, "pages", "judge-0000000000000001")
    merged = "Should every page get faster?"
    answer(world, hook_input, merged, "Every page")      # asked before it was registered
    assert cmd_question.run("question", [
        "--root", str(world), "--session", SESSION, "reword", "--covers", FIRST,
        "--question", merged, "--header", "Pages", "--options", json.dumps(OPTIONS)]) == 0

    def bound() -> list[Any]:
        return [e for e in open_core(world).events() if e.kind == "answer-bound"]

    assert bound() == [], "an unchecked wording bound the owner's answer"
    fake = FakeDispatcher(script=lambda job: {"same": True, "why": "the same point"})
    monkeypatch.setattr("iaso.understand.dispatch.configured", lambda *a, **k: fake)
    for job in [j for j in jobs.queued(world, SESSION) if merged in json.dumps(j.inputs)]:
        worker.run_once(open_core(world), SESSION, job.id)
    assert bound(), "the checked wording did not bind the earlier answer"


@pytest.mark.sr("SR-609")
def test_609_two_points_under_one_principle_stay_two_questions(
        world: Path, hook_input: Any) -> None:  # noqa: F811
    """Review 2026-12-22: nothing merges questions by a guess at their point; only the judge
    judging the records again replaces what it asked."""
    _ask(world, SESSION, FIRST, "pages", "judge-0000000000000001")
    _ask(world, SESSION, OFFLINE, "pages", "judge-0000000000000002")
    assert sorted(q["question"] for q in _on(world, "SR-001")) == sorted([FIRST, OFFLINE])
    assert not any(q.get("earlier") for q in _on(world, "SR-001"))
    said = _answer_saying(world, hook_input, FIRST, "Every page")
    assert [q["question"] for q in _on(world, "SR-001")] == [OFFLINE], \
        "an answer to one question closed the other on the same principle"
    assert "earlier version" not in said


@pytest.mark.sr("SR-362")
def test_362_an_answer_to_a_question_split_in_two_is_said_not_counted(
        world: Path, hook_input: Any) -> None:  # noqa: F811
    """Review 2026-12-23: the judge split one question into two on the same principle; the
    answer to the old wording matches neither, and is said, naming both."""
    from types import SimpleNamespace

    _ask(world, SESSION, FIRST, "pages", "judge-0000000000000001")
    core = open_core(world)
    two = [{"key": judge.question_key(t), "job": "judge-0000000000000002", "principle": "pages",
            "records": [{"id": "SR-001", "hash": core.index()["SR-001"].hash}],
            "question": t, "header": "Which pages", "options": OPTIONS} for t in (AGAIN, OFFLINE)]
    judge._write_questions(core, SimpleNamespace(session=SESSION), {"SR-001"}, two)
    said = _answer_saying(world, hook_input, FIRST, "Every page")
    assert sorted(q["question"] for q in _on(world, "SR-001")) == sorted([AGAIN, OFFLINE])
    assert "not counted" in said and AGAIN in said and OFFLINE in said, said


@pytest.mark.sr("SR-362")
def test_362_a_question_its_earlier_answer_closed_at_filing_is_told(
        world: Path, hook_input: Any) -> None:  # noqa: F811
    """Review 2026-12-23: the owner answered Q1, the record was reworded, and the judge asked
    Q2 on the same principle: Q2 is not asked, and the turn end says which answer applied."""
    from iaso.hosts.claude_code import stop

    _ask(world, SESSION, FIRST, "pages", "judge-0000000000000001")
    _answer_saying(world, hook_input, FIRST, "Every page")
    path = world / ".iaso" / "requirements" / "SR-001.md"
    path.chmod(0o644)
    assert "Public pages load within two seconds" in path.read_text(encoding="utf-8")
    path.write_text(path.read_text(encoding="utf-8").replace(
        "Public pages load within two seconds", "Public pages load within two seconds, cached"),
        encoding="utf-8")
    _ask(world, SESSION, AGAIN, "pages", "judge-0000000000000002", rejudged=True)
    assert AGAIN not in [q["question"] for q in judge.to_ask(open_core(world), SESSION)]
    told = "\n".join(line.text for line in stop._questions_line(open_core(world), SESSION))
    assert "earlier version was applied" in told and AGAIN in told and "Every page" in told, told


@pytest.mark.sr("SR-612")
@pytest.mark.parametrize("confirm", [False, True])
def test_612_an_earlier_answer_carries_only_until_a_newer_version_is_confirmed(
        world: Path, hook_input: Any, confirm: bool) -> None:  # noqa: F811
    """The owner's answer 2026-12-23: Q1 answered at version 1; the record is reworded. While
    version 2 is a draft the answer carries to Q2; once version 2 is confirmed, Q2 is asked."""
    from understand.test_judge_job import approve

    _ask(world, SESSION, FIRST, "pages", "judge-0000000000000001")
    _answer_saying(world, hook_input, FIRST, "Every page")
    path = world / ".iaso" / "requirements" / "SR-001.md"
    path.chmod(0o644)
    assert "Public pages load within two seconds" in path.read_text(encoding="utf-8")
    path.write_text(path.read_text(encoding="utf-8").replace(
        "Public pages load within two seconds", "Public pages load within two seconds, cached"),
        encoding="utf-8")
    if confirm:
        approve(open_core(world), "SR-001")
        assert open_core(world).status(["SR-001"])["SR-001"].confirmation == "confirmed"
    _ask(world, SESSION, AGAIN, "pages", "judge-0000000000000002", rejudged=True)
    [kept] = [q for q in questions.open_(world) + questions.archived(world)
              if q.get("question") == AGAIN] or [{}]
    assert bool(kept.get("earlier")) is not confirm, kept
