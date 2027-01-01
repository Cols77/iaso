"""SR-372: the judge approves what does not contradict the owner. A record that restates their
words or extends them harmlessly is approved ``by: auto-model``, only a contradiction or new intent
asks the owner one question, and the owner reverses an approved record by saying so. The model is a
stub."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from iaso.api import open_core
from iaso.understand import judge, read, verdict
from understand import test_judge_cascade
from understand.fakes import FakeDispatcher, as_worker
from understand.test_cascade_fast_track import decision_model_approval
from understand.test_judge_cascade import (
    clear,
    configure,
    fast_track_on,
)
from understand.test_judge_job import SESSION, build_job, requirement_text
from understand.test_judge_questions import answer, asking, written

pytestmark = pytest.mark.sr("SR-372")

world = test_judge_cascade.world   # INT-001 and SR-001 from the owner's logged message


def judged(core: Any, ids: list[str], model: FakeDispatcher) -> Any:
    job = build_job(core, ids)
    done = verdict.cascade(core, job, system="judge", schema={}, dispatcher=model)
    return judge.apply(core, job, done.answer)


def write(repo: Path, applied: Any) -> None:
    core = open_core(repo)
    with as_worker(repo, SESSION):
        for entry in applied.entries:
            core.log_append("events", entry["kind"], entry["payload"])


def approvals(applied: Any) -> list[dict[str, Any]]:
    return [e["payload"] for e in applied.entries if e["kind"] == "approval"]


def test_ex1_a_restating_requirement_is_judge_approved_with_no_question(
        world: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    core = configure(world)
    fast_track_on(core, monkeypatch)
    applied = judged(core, ["SR-001"], clear("SR-001"))
    assert [a["by"] for a in approvals(applied)] == ["auto-model"]
    assert written(world) == []                                  # no question asked
    write(world, applied)
    status = open_core(world).status(["SR-001"])["SR-001"]
    assert (status.confirmation, status.approved_by) == ("confirmed", "auto-model")


def test_ex2_a_benign_extension_is_judge_approved(
        world: Path, write_record, monkeypatch: pytest.MonkeyPatch) -> None:
    write_record(world, requirement_text(
        1, "Pages load in two seconds", "Public pages load within two seconds", intent=1,
        examples=(("a public page", "it is requested", "it loads within 2 seconds"),
                  ("a public page with a cold cache", "it is requested",
                   "it still loads within 2 seconds"))))     # an edge case the owner never named
    core = configure(world)
    fast_track_on(core, monkeypatch)
    applied = judged(core, ["SR-001"], clear("SR-001"))
    assert [a["by"] for a in approvals(applied)] == ["auto-model"]
    write(world, applied)
    assert open_core(world).status(["SR-001"])["SR-001"].approved_by == "auto-model"


def test_ex3_a_reversal_of_confirmed_behaviour_asks_one_question(
        world: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    core = configure(world)
    fast_track_on(core, monkeypatch)
    model = FakeDispatcher({"judge": answer(
        ("SR-001", "contradicts"), questions=[asking("SR-001")],
        **{"SR-001": {"contradicts": ["pages load faster"]}})})
    applied = judged(core, ["SR-001"], model)
    assert approvals(applied) == [] and len(model.ran("judge")) == 1
    (question,) = written(world)
    assert "load faster" in question["question"].lower()        # the behaviour, plain words
    assert [r["id"] for r in question["records"]] == ["SR-001"]


@pytest.mark.parametrize("level", ["block", "warn", "off"])
def test_ex9_a_contradiction_without_its_question_is_asked_by_iaso(
        world: Path, monkeypatch: pytest.MonkeyPatch, level: str) -> None:
    """The judge says ``contradicts`` and forgets the question: iaso writes it from what the
    judge found. With hints only it is a hint, and nothing where the question is off."""
    from core.test_levels import machine

    machine(f"ask.judge: {level}")
    core = configure(world)
    fast_track_on(core, monkeypatch)
    found = "exactly 50 euros is paid at once, and this makes it wait"
    model = FakeDispatcher({"judge": answer(
        ("SR-001", "contradicts"), questions=[], **{"SR-001": {"contradicts": [found]}})})
    applied = judged(core, ["SR-001"], model)
    assert approvals(applied) == []
    (question,) = written(world)
    assert found in question["question"]
    assert [r["id"] for r in question["records"]] == ["SR-001"]
    assert not any(judge.NO_QUESTION in n for n in applied.notes)
    write(world, applied)
    asked = judge.to_ask(open_core(world), SESSION)
    assert len(asked) == (1 if level == "block" else 0)


def test_ex4_a_feature_the_owner_never_asked_for_asks_whether_it_is_theirs(
        world: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    core = configure(world)
    fast_track_on(core, monkeypatch)
    model = FakeDispatcher({"judge": answer(
        ("SR-001", "beyond"), questions=[asking("SR-001")],
        **{"SR-001": {"beyond": ["a page-speed dashboard"]}})})
    applied = judged(core, ["SR-001"], model)
    assert approvals(applied) == []
    assert len(written(world)) == 1


def test_a_record_that_contradicts_nothing_is_never_asked_about(
        world: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing else asks: the judge model finds the record supported and still sends a
    question; it is not put to the owner, and the record waits."""
    core = configure(world)
    model = FakeDispatcher({"judge": answer(("SR-001", "supported"),
                                            questions=[asking("SR-001")])})
    applied = judged(core, ["SR-001"], model)
    assert approvals(applied) == [] and written(world) == []
    assert any("contradicts nothing" in n for n in applied.notes)


@pytest.mark.parametrize("by", ["auto-model", "auto-judge"])
def test_ex6_the_owner_saying_an_approved_record_is_wrong_reverses_it(
        world: Path, monkeypatch: pytest.MonkeyPatch, by: str) -> None:
    from understand.test_read_job import log_prompt, state

    core = configure(world)
    fast_track_on(core, monkeypatch)
    write(world, judged(core, ["SR-001"], clear("SR-001")) if by == "auto-model"
          else decision_model_approval(core, "SR-001", "example-restatement"))
    core = open_core(world)
    assert core.status(["SR-001"])["SR-001"].approved_by == by
    state(core, ["SR-001"])
    said = "No, the two-second rule is wrong, I never wanted a fixed limit."
    digest = log_prompt(core, said)
    job = read.build(core, SESSION, message={"digest": digest, "text": said})
    assert job is not None
    evidence = "the two-second rule is wrong"
    with as_worker(world, SESSION):
        applied = read.apply(core, job, {"entries": [{
            "id": "SR-001", "hash": core.index()["SR-001"].hash, "answer": "rejected",
            "evidence": evidence, "confidence": 0.95}]})
    write(world, applied)
    core = open_core(world)
    assert core.status(["SR-001"])["SR-001"].confirmation == "proposed"
    from iaso import words

    [entry] = [e for e in core.events() if e.kind == "revocation"]
    assert entry.payload["by"] == "owner-words"
    assert words.joined(core, entry)["reason"] == evidence   # DEC-116: the words are local
