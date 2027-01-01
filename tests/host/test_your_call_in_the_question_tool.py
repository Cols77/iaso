"""SR-468: "your call" typed in the question tool's own text field is read like the same words in
a message: iaso takes the recommended option as its own choice, never as the owner's pick."""

from __future__ import annotations

import pytest
from conftest import git
from host.test_question_non_answer import _answers
from host.test_unsure_reply import reply
from understand.fakes import FakeDispatcher
from understand.test_read_job import make_core, record_text

from iaso.api import open_core
from iaso.present import owner_text
from iaso.understand import cmd_clarify, cmd_question, files, judge

pytestmark = pytest.mark.sr("SR-468")

SESSION = "test-session"
CALL = "Your call"
BEST, OTHER = "All refunds of an order together", "Each refund on its own"
LIMIT = "Does the 50 euro limit count each refund, or all refunds of an order?"


def question(text=LIMIT, best=f"{BEST} (Recommended)"):
    return {"question": text, "header": "Refunds", "multiSelect": False, "options": [
        {"label": best, "description": "a"}, {"label": OTHER, "description": "b"}]}


def ask(core, text=LIMIT, best=f"{BEST} (Recommended)"):
    q = question(text, best)
    judge.add_question(core, SESSION, {
        **q, "key": judge.question_key(text), "job": f"judge-{text[:4]}", "principle": text[:20],
        "blocking": True, "diagram": False, "reword": False,
        "records": [{"id": "SR-001", "hash": core.index()["SR-001"].hash}]})
    return q


@pytest.fixture
def core(repo, write_record):
    return make_core(repo, write_record, [record_text(1)])


@pytest.fixture
def reader(monkeypatch):
    """The reader as it answers "your call": the recommended option, left to iaso."""
    def script(job):
        q, = job.inputs["questions"]
        best = q.get("recommended")
        return {"entries": [{"id": q["id"], "hash": "", "answer": "change" if best else "open",
                             "option": best, "delegated": True, "change": None,
                             "evidence": job.inputs["message"]["text"], "confidence": .95}]}
    fake = FakeDispatcher(script=script)
    monkeypatch.setattr("iaso.understand.dispatch.configured", lambda *a, **k: fake)


@pytest.mark.parametrize("where", ["here", "work copy"])
def test_your_call_closes_the_question_as_iasos_choice(
        repo, hook_input, core, reader, tmp_path, where):
    there = core
    if where == "work copy":        # its judge asked there; the owner answers in main
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "records")
        git(repo, "worktree", "add", "-q", "-b", "impl/refunds", str(tmp_path / "wt"))
        there = open_core(tmp_path / "wt")
    q = ask(there)
    line = reply(repo, hook_input, CALL, q)
    assert LIMIT in line and BEST in line and "iaso's choice" in line and "again" not in line
    assert cmd_clarify.ONE_OF_THEM not in line       # one question contradicts nothing
    after = open_core(there.root)
    assert judge.open_questions(after, SESSION) == []
    assert not [e for e in after.events() if e.kind in ("approval", "pre-intent")]
    assert list(_answers(repo))[-1].payload["non_answer"] is True, "no pick of the owner's"
    # the owner can take it back
    assert cmd_question.run("question", ["--root", str(there.root), "--session", SESSION,
                                         "reopen", LIMIT[:30]]) == 0
    assert len(judge.open_questions(open_core(there.root), SESSION)) == 1


def test_a_question_of_the_judges_with_nothing_recommended_stays_open(
        repo, hook_input, core, reader):
    q = ask(core, best=BEST)
    line = reply(repo, hook_input, CALL, q)
    assert line == owner_text.NOT_AN_ANSWER.format(question=LIMIT, said=CALL)
    assert len(judge.open_questions(open_core(repo), SESSION)) == 1


@pytest.mark.parametrize("best", [BEST, f"{BEST} (Recommended)"])
def test_the_agents_own_question_is_decided_and_never_asked_again(
        repo, hook_input, core, reader, best):
    line = reply(repo, hook_input, CALL, question("Which name should the button have?", best))
    assert "Decide it now" in line and "never ask it again" in line and "your choice" in line
    assert ("taking what you recommended" in line and BEST in line) is ("(Rec" in best)
    logged, = _answers(repo)
    assert logged.payload["non_answer"] is True, "nothing is logged as the owner's choice"


@pytest.mark.parametrize(("name", "why"), [
    ("proof_questions.json", owner_text.SEEN_WORKING),
    ("conflict_questions.json", owner_text.WHICH_HOLDS),
    ("early_questions.json", owner_text.WHICH_HOLDS),
    ("waiver_questions.json", owner_text.LET_THROUGH)])
def test_what_only_the_owner_can_say_stays_open_with_the_reason(
        repo, hook_input, core, reader, name, why):
    q = question("Did you see SR-001 working?" if "proof" in name else "Which one should hold?")
    path = files.session_dir(repo, SESSION) / name
    filed = [{"key": judge.question_key(q["question"]), "record": "SR-001"}]
    files.write_json_atomic(path, filed)
    line = reply(repo, hook_input, CALL, q)
    assert line == owner_text.LEFT_NEEDS_THEM.format(question=q["question"], said=CALL, why=why)
    assert files.read_json(path) == filed


def test_a_larger_model_waits_for_the_owners_own_pick(
        repo, hook_input, core, reader, monkeypatch):
    q = question("Which model should try this next?")
    monkeypatch.setattr("iaso.debug.open_cases", lambda *a, **k: [{"id": "x", "question": q}])
    monkeypatch.setattr("iaso.understand.selfdebug.resume_picked", lambda *a, **k: [])
    assert owner_text.LARGER_MODEL in reply(repo, hook_input, CALL, q)


def test_two_left_at_once_are_not_both_taken_when_they_contradict():
    lines = cmd_clarify.left_lines([(LIMIT, BEST), ("May each refund be approved?", OTHER)])
    assert len(lines) == 3 and lines[-1] == cmd_clarify.ONE_OF_THEM


@pytest.mark.sr("SR-223")
@pytest.mark.parametrize("said", ["whatever works", "either is fine"])
@pytest.mark.parametrize("best", [f"{BEST} (Recommended)", BEST])
def test_sr223_ex17_a_gap_left_to_iaso_is_asked_again_only_with_nothing_recommended(
        repo, hook_input, core, reader, said, best):
    from iaso.understand import clarify

    files.write_json_atomic(files.session_dir(repo, SESSION) / clarify.GAP_FILE, [
        {**question(best=BEST), "key": " ".join(LIMIT.lower().split())}])
    reply(repo, hook_input, said, question(best=best))
    after = open_core(repo)
    assert list(_answers(repo))[-1].payload["non_answer"] is True, "no pick of the owner's"
    assert not [e for e in after.events() if e.kind == "approval"]
    assert bool(clarify.gap_questions(after, SESSION)) is (best == BEST)


@pytest.mark.sr("SR-223")
@pytest.mark.parametrize("said", ["whatever works", "either is fine"])
@pytest.mark.parametrize("recommended", [1, None])
def test_sr223_ex17_the_clarifiers_question_asked_as_it_comes_can_be_left_to_iaso(
        repo, hook_input, core, reader, said, recommended):
    """The evaluator on Codex: the clarifier's own labels never said which one it recommended."""
    from iaso.understand import clarify

    gap = {"id": "limit", "question": LIMIT, "suggestions": [OTHER, BEST],
           "consequences": ["a", "b"], "recommended": recommended}
    clarify.store_gap_questions(repo, SESSION, "sha256:" + "a" * 64,
                                [clarify._gap_question(gap, 1)])
    row, = clarify.gap_questions(core, SESSION)
    reply(repo, hook_input, said, {**{k: row[k] for k in ("question", "header", "options")},
                                   "multiSelect": False})
    after = open_core(repo)
    assert list(_answers(repo))[-1].payload["non_answer"] is True, "no pick of the owner's"
    assert not [e for e in after.events() if e.kind == "approval"]
    assert bool(clarify.gap_questions(after, SESSION)) is (recommended is None)
