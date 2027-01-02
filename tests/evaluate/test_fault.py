"""SR-727: a refused proof says whether the code or one example is at fault, and iaso corrects an
example no code can meet, once, in the evaluator's words."""

# ruff: noqa: F811 - fixtures imported from the sibling test module
from __future__ import annotations

import json
from types import SimpleNamespace as NS

import pytest

from evaluate.test_proofcheck import Fake, core, go  # noqa: F401
from iaso import questions
from iaso.api import open_core
from iaso.capture import proof
from iaso.evaluate import cloud, fault, proofcheck
from iaso.understand import dispatch

pytestmark = pytest.mark.sr("SR-727")
FAULT = {"requirement": "SR-001", "example": "EX-1", "given": "a thing that is ready",
         "when": "it runs", "then": "it works", "why": "nothing works before it is ready"}


@pytest.fixture
def second(monkeypatch: pytest.MonkeyPatch):
    """The second model: what it says, where it runs, what it was asked."""
    model = NS(says="example", name="claude-code", asked=[], _served=lambda: ("x", "small"))

    def run(job, **kw):
        model.asked.append((job, kw))
        return {"fault": model.says, "why": "w"}

    model.run = run
    levels = []
    monkeypatch.setattr(dispatch, "configured",
                        lambda c, model=None, **kw: levels.append(model) or second)
    second = model
    yield model
    assert set(levels) <= {"sonnet"}


class Refuses(Fake):
    def __init__(self, code: str = "", **fault: str) -> None:
        super().__init__({"SR-001": ("not verified", "it did not work before it was ready")})
        self.fault = {"code_fault": code} if code else {"example_fault": {**FAULT, **fault}}

    def __call__(self, binary, scratch, message, **kw):
        got = super().__call__(binary, scratch, message, **kw)
        path = scratch / "verdict.json"
        path.write_text(json.dumps({**json.loads(path.read_text("utf-8")),
                                    **self.fault}), encoding="utf-8")
        return got


def test_two_yeses_for_one_requirement_both_arrive_and_each_counts_once(core, second) -> None:
    from iaso.capture.records import rewrite

    now = open_core(core.root)
    old = [{**_example(core), "id": i, "then": f"old {i}", "quote": "a thing"}
           for i in ("EX-1", "EX-2")]
    rewrite(now, now.index()["SR-001"], {"examples": old})
    for i in ("EX-1", "EX-2"):
        _check(core, Refuses(example=i, then=f"new {i}"))
    asked = questions.open_(core.root)
    assert len(asked) == 2
    for q in asked:
        open_core(core.root).log_append("events", "question-answer", {
            "question": q["question"], "answer": "Yes, change it", "via": "question-tool"})
    assert len(fault.settle(open_core(core.root), ["SR-001"])) == 2

    def thens() -> list[str]:
        return [e["then"] for e in open_core(core.root).index()["SR-001"].fields["examples"]]

    assert thens() == ["new EX-1", "new EX-2"]
    now = open_core(core.root)
    rewrite(now, now.index()["SR-001"], {"examples": old})      # the owner says the old one again
    assert not fault.settle(open_core(core.root), ["SR-001"])
    assert thens() == ["old EX-1", "old EX-2"]


def _check(core, fake) -> str:
    return proofcheck.lines(go(open_core(core.root), ["SR-001"], fake))[0]


def _example(core) -> dict:
    return open_core(core.root).index()["SR-001"].fields["examples"][0]


def test_an_example_no_code_can_meet_is_corrected_once_by_iaso(core, second) -> None:
    line = _check(core, Refuses())
    assert "at fault: SR-001 EX-1, not the code" in line and "leave its wording" in line
    assert _example(core) == {"id": "EX-1", "given": "a thing that is ready", "when": "it runs",
                              "then": "it works", "by": "evaluator"}
    assert "(worded by the evaluator)" in "\n".join(_shown(core))
    (owed,) = proof.unconfirmed_proofs(open_core(core.root), ["SR-001"])     # checked again first
    assert owed["id"] == "SR-001"
    # the same example again: the code is at fault, and this is the builder's first try
    line = _check(core, Refuses(given="nothing at all"))
    assert "at fault: the code (the evaluator held SR-001 EX-1 at fault, but that was " \
        "said once already" in line and "; repair that" in line
    assert _example(core)["given"] == FAULT["given"]
    assert len(second.asked) == 1
    assert "still not verified after the retry" in _check(core, Refuses())


def test_the_corrected_example_is_exactly_what_the_evaluator_wrote(core, second,
                                                                   monkeypatch) -> None:
    then = "it prints 'ab  ' and then\na  b"
    assert f"then {then}. Run the check" in _check(core, Refuses(then=then))
    assert _example(core)["then"] == then
    # and where the record does not hold it, iaso does not say that it does
    monkeypatch.setattr(fault, "_put", lambda *a: None)
    said = {**FAULT, "then": "something else"}
    assert "could not put its right wording in the record" in fault.correct(
        open_core(core.root), said)


def _shown(core) -> list[str]:
    from iaso import explain

    record = open_core(core.root).index()["SR-001"]
    return [explain._example_text(e) for e in record.examples]


@pytest.mark.parametrize("says, name, fault, why", [
    ("code", "claude-code", {}, "a second model did not agree: w"),
    ("example", "openrouter", {}, "a free model is not enough"),        # it is no Sonnet
    ("example", "claude-code", {"then": ""}, ""),       # no right wording given
    ("example", "claude-code", {"example": "EX-9"}, ""),
    ("example", "claude-code", {"requirement": "SR-002"}, "")])      # not what was checked
def test_whatever_is_unsure_is_the_codes_fault(
        core, second, says, name, fault, why) -> None:
    second.says, second.name = says, name
    before = _example(core)
    line = _check(core, Refuses(**fault))
    assert ("at fault: the code (" in line) is bool(why) and why in line and "; repair that" in line
    assert ("the evaluator named no fault" in line) is not bool(why)
    assert _example(core) == before


def test_with_no_second_model_the_code_is_at_fault(core, monkeypatch) -> None:
    def away(*a, **kw):
        raise RuntimeError("no model")

    monkeypatch.setattr(dispatch, "configured", away)
    assert "no second model could confirm it); repair that" in _check(core, Refuses())


def test_an_example_in_the_owners_words_is_asked_about(core, second) -> None:
    from iaso.capture.records import rewrite

    now = open_core(core.root)
    rewrite(now, now.index()["SR-001"], {"examples": [{**_example(core), "quote": "a thing"}]})
    before = _example(core)
    line = _check(core, Refuses())
    assert "in the owner's words" in line and "ask nothing of your own about it" in line
    assert _example(core) == before
    (asked,) = questions.open_(core.root)
    assert "a thing that is ready" in asked["question"] and "in your words" in asked["question"]
    assert "no program can meet it" in asked["options"][0]["description"]
    assert "said once already" in _check(core, Refuses())       # checked again before the answer
    assert _example(core) == before and len(questions.open_(core.root)) == 1

    proof.set_plan(open_core(core.root), "SR-003", "run it", "command", evaluator=True)

    def settled(answer: str) -> list[str]:
        now = open_core(core.root)
        if answer:
            now.log_append("events", "question-answer", {
                "question": asked["question"], "answer": answer, "via": "question-tool"})
        return fault.settle(open_core(core.root), ["INT-001"])      # as the skill types it

    assert not settled("") and not settled("No, keep it") and _example(core) == before
    (line,) = settled("Yes, change it (Recommended)")
    after = _example(core)
    assert "SR-001 EX-1 now has the wording the owner said yes to" in line
    assert after["given"] == FAULT["given"] and after["by"] == "evaluator" and "quote" not in after
    assert not settled("")


def test_the_fault_comes_back_from_the_cloud_and_an_older_machine_names_none() -> None:
    said = {"name": "SR-001", "verdict": "not verified", "summary": "s", "checked": "",
            "limit": False, "check": "", "expect": "", "failure": ""}
    job = {"run": "r", "commit": "c", "members": {"SR-001": ["SR-001"]}}

    def back(row: dict) -> dict:
        (v,) = cloud._answers(job, json.dumps({**job, "verdicts": [row]}).encode())
        return v.fault

    assert back({**said, "fault": FAULT}) == FAULT
    assert back(said) == {} == back({**said, "fault": {"example": "EX-1"}})


def test_a_refusal_for_an_example_is_kept_with_its_name(core, second) -> None:
    _check(core, Refuses())
    events = [e.payload for e in open_core(core.root).events() if e.kind == proof.NOT_VERIFIED]
    assert [e.get("example") for e in events] == ["SR-001 EX-1"]


def test_broken_code_is_named_as_at_fault_and_no_example_changes(core) -> None:
    before = _example(core)
    line = _check(core, Refuses("greet.py prints no comma"))
    assert "at fault: the code (greet.py prints no comma); repair that" in line
    assert _example(core) == before


def test_a_refusal_that_names_no_fault_says_so(core) -> None:
    """SR-568, 2027-01-02: the trial was wrong, the line said the code was, and it works."""
    line = _check(core, Fake({"SR-001": ("not verified", "no gap was left open")}))
    assert "the evaluator named no fault" in line and "at fault: the code" not in line


def test_what_the_evaluator_says_of_the_code_is_read(tmp_path) -> None:
    def said(**more: object) -> dict:
        (tmp_path / "verdict.json").write_text(json.dumps({"verdict": "not verified", **more}))
        return fault.read(tmp_path)

    assert said(code_fault="it prints\n no comma") == {"code": "it prints no comma"}
    assert said(code_fault="c", example_fault=FAULT) == FAULT and said(code_fault="") == {}


def test_the_evaluator_is_told_that_the_landing_is_still_to_come() -> None:
    assert "the work is never in the main branch yet" in proofcheck.BRIEF
    assert 'never a reason for "not verified"' in proofcheck.BRIEF
