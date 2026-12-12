"""SR-182: the verdict is a cascade. JEV first (its probability strictly above max(0.9, the
calibrated zero-false-accept threshold), with the fast track on, makes the verdict JEV's and
approves the record); below it, or without JEV, the judge model (understand.judge_model) gives a
verdict marked as the model's that never takes the fast track; with neither reachable the
verdict waits and the step says so once. JEV and the model are stubs."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import pytest

from iaso.api import open_core
from iaso.contracts import Judgment
from understand.fakes import FakeDispatcher
from understand.test_judge_job import (
    MESSAGE,
    SESSION,
    build_job,
    intent_text,
    log_prompt,
    requirement_text,
    verdict_answer,
)

pytestmark = pytest.mark.sr("SR-461")

THRESHOLD = 0.43


class StubJev:
    """A JEV backend that answers one probability for every claim."""

    name = "judge"
    version = "jev-1"

    def __init__(self, probability: float) -> None:
        self.probability = probability
        self.calls: list[tuple[str, str]] = []

    def approval(self, premise: str, hypothesis: str, *, subject: str,
                 claim_kind: str) -> Judgment:
        self.calls.append((subject, claim_kind))
        p = self.probability      # SR-372: the probability of benign
        return Judgment(action="faithfulness", subject=subject,
                        verdict="benign" if p >= 0.5 else "contradicts",
                        confidence=p, tier="accept", backend="judge:jev-1", fingerprint="f",
                        reasons=(), probability=p, confidence_label="high")


@pytest.fixture
def world(repo: Path, write_record):
    digest = log_prompt(repo, MESSAGE)
    write_record(repo, intent_text(1, "I want pages to load faster", "Make pages load faster",
                                   prompt=digest, will=("Pages load faster",)))
    write_record(repo, requirement_text(
        1, "Pages load in two seconds", "Public pages load within two seconds", intent=1,
        examples=(("a public page", "it is requested", "it loads within 2 seconds"),)))
    return repo


def calibrate_to(core: Any, threshold: float = THRESHOLD, *, model: str = "jev-1") -> None:
    kind = {"threshold": threshold, "passing": True}
    core.log_append("events", "calibration", {
        "backend": "judge", "model_version": model, "form": "contradiction",
        "per_kind": {"intent-readback": dict(kind), "example-restatement": dict(kind)}})


def fast_track_on(core: Any, monkeypatch: pytest.MonkeyPatch,
                  threshold: float = THRESHOLD) -> None:
    """JEV's key present, a passing calibration at ``threshold`` and the owner's switch on."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    calibrate_to(core, threshold)
    core.log_append("events", "config", {"by": "owner", "auto_approve": {
        "enabled": True, "backend": "judge", "min_probability": 0.9, "min_confidence": "high"}})


def configure(repo: Path, extra: str = "") -> Any:
    (repo / ".iaso" / "config.yaml").write_text(
        "judgment:\n  backend: judge\n  judge: {model: jev-1, fallback_model: ''}\n"
        + extra, encoding="utf-8")
    return open_core(repo)


def run(core: Any, ids: list[str], *, decider: Any, model: FakeDispatcher):
    from iaso.understand import verdict

    job = build_job(core, ids)
    return job, verdict.cascade(core, job, system="judge", schema={}, decider=decider,
                                dispatcher=model)


def by_id(cascaded: Any) -> dict[str, dict[str, Any]]:
    return {v["id"]: v for v in cascaded.answer["verdicts"]}


def test_ex1_jev_above_the_threshold_gives_the_verdict_and_the_model_is_not_asked(
        world: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    core = configure(world)
    fast_track_on(core, monkeypatch)
    jev, model = StubJev(0.95), FakeDispatcher()
    job, cascaded = run(core, ["INT-001"], decider=jev, model=model)
    v = by_id(cascaded)["INT-001"]
    assert (v["verdict"], v["by"], v["confidence"]) == ("supported", "judge", 0.95)
    assert v["judge"].startswith("judge:")
    assert model.jobs == []                                  # the model was not called
    from iaso.judgment.verdict import refusal

    assert refusal(v["by"], v["verdict"]) is None            # the fast track may use it
    from iaso.understand import judge

    approvals = [e["payload"] for e in judge.apply(core, job, cascaded.answer).entries
                 if e["kind"] == "approval"]
    assert [(a["by"], a["auto"]["score"]) for a in approvals] == [("auto-judge", 0.95)]


def test_ex2_jev_below_the_threshold_sends_the_record_to_the_model(world: Path) -> None:
    core = configure(world)
    calibrate_to(core)
    core.log_append("events", "config", {"by": "owner", "auto_approve": {   # the owner's switch
        "enabled": True, "backend": "judge", "min_probability": 0.9, "min_confidence": "high"}})
    model = FakeDispatcher({"judge": verdict_answer(("SR-001", "supported", 0.97))})
    job, cascaded = run(core, ["SR-001"], decider=StubJev(0.3), model=model)
    v = by_id(cascaded)["SR-001"]
    assert (v["verdict"], v["by"]) == ("supported", "model")
    assert len(model.jobs) == 1
    assert v["decider"]["score"] == 0.3 and not v["decider"]["clears"]
    # the verdict is logged with who gave it, and cards and the tidy job get it as before
    from iaso.understand import judge

    applied = judge.apply(core, job, cascaded.answer)
    logged = next(e["payload"] for e in applied.entries if e["kind"] == "verdict")
    assert logged["by"] == "model" and logged["verdict"] == "supported"
    assert logged["decider_score"] == 0.3                       # JEV's score is logged
    assert [e for e in applied.entries if e["kind"] == "approval"] == []   # a question first
    # and auto-approval refuses it in code, however sure the model was
    from iaso.capture.autoapprove import verdict_refusal

    assert "never takes the fast track" in (verdict_refusal(logged) or "")


def test_a_jev_verdict_in_the_log_is_not_refused_by_auto_approval(
        world: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    core = configure(world)
    fast_track_on(core, monkeypatch)
    job, cascaded = run(core, ["INT-001"], decider=StubJev(0.95), model=FakeDispatcher())
    from iaso.capture.autoapprove import verdict_refusal
    from iaso.understand import judge

    applied = judge.apply(core, job, cascaded.answer)
    logged = next(e["payload"] for e in applied.entries if e["kind"] == "verdict")
    assert logged["by"] == "judge" and verdict_refusal(logged) is None


def test_a_verdict_with_no_marker_is_not_taken_as_jevs() -> None:
    from iaso.capture.autoapprove import verdict_refusal

    assert verdict_refusal({"verdict": "supported"}) is not None
    assert verdict_refusal({"verdict": "beyond", "by": "judge"}) is not None


def test_ex3_judge_model_setting_picks_the_model_that_judges(
        world: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    core = configure(world, "understand:\n  judge_model: sonnet\n")
    assert core.config.understand.judge_model == "sonnet"
    calibrate_to(core)
    asked: list[str | None] = []
    fake = FakeDispatcher({"judge": verdict_answer(("SR-001", "supported", 0.9))})

    def configured(core: Any, *, model: str | None = None, **kw: Any) -> FakeDispatcher:
        asked.append(model)
        return fake

    monkeypatch.setattr("iaso.understand.dispatch.configured", configured)
    from iaso.understand import judge, verdict

    job = build_job(core, ["SR-001"])
    cascaded = verdict.cascade(core, job, system="judge", schema={}, decider=StubJev(0.1))
    assert asked == ["sonnet"]
    v = by_id(cascaded)["SR-001"]
    assert v["model"] == "sonnet" and v["by"] == "model"
    logged = next(e["payload"] for e in judge.apply(core, job, cascaded.answer).entries
                  if e["kind"] == "verdict")
    assert logged["model"] == "sonnet"          # logged with the model's name


def test_judge_model_is_haiku_by_default(world: Path) -> None:
    assert open_core(world).config.understand.judge_model == "haiku"


def test_without_jev_the_model_judges(world: Path) -> None:
    core = configure(world)
    model = FakeDispatcher({"judge": verdict_answer(("INT-001", "beyond", 0.8))})
    _, cascaded = run(core, ["INT-001"], decider=None, model=model)
    assert by_id(cascaded)["INT-001"]["by"] == "model"


def test_a_jev_that_cannot_answer_sends_the_record_to_the_model(world: Path) -> None:
    from iaso.judgment import JudgmentUnavailable

    class Down(StubJev):
        def approval(self, *a: Any, **k: Any) -> Judgment:
            raise JudgmentUnavailable("judge", "timeout")

    core = configure(world)
    calibrate_to(core)
    model = FakeDispatcher({"judge": verdict_answer(("INT-001", "supported", 0.9))})
    _, cascaded = run(core, ["INT-001"], decider=Down(0), model=model)
    assert by_id(cascaded)["INT-001"]["by"] == "model"


def test_without_a_calibration_jev_clears_on_the_floor_but_the_switch_is_off(
        world: Path) -> None:
    """DEC-143: no calibration: JEV clears above 0.9; the owner never switched the fast
    track on, so the model still gives the verdict."""
    core = configure(world)
    model = FakeDispatcher({"judge": verdict_answer(("INT-001", "supported", 0.9))})
    jev = StubJev(0.99)
    _, cascaded = run(core, ["INT-001"], decider=jev, model=model)
    v = by_id(cascaded)["INT-001"]
    assert v["by"] == "model" and jev.calls == [("INT-001", "intent-readback")]
    scores = v["decider"]
    assert scores["score"] == 0.99 and scores["clears"] and scores["threshold"] == 0.9


def test_ex4_neither_reachable_the_verdict_waits_and_says_so_once(world: Path) -> None:
    from iaso.understand import verdict

    core = configure(world)
    calibrate_to(core)
    model = FakeDispatcher(reason="no model answered")
    job = build_job(core, ["INT-001"])
    with pytest.raises(verdict.Waiting) as first:
        verdict.cascade(core, job, system="judge", schema={}, decider=None, dispatcher=model)
    assert "is waiting" in first.value.line
    with pytest.raises(verdict.Waiting) as second:
        verdict.cascade(core, job, system="judge", schema={}, decider=None, dispatcher=model)
    assert second.value.line == ""                      # said once
    assert model.jobs == []                             # nothing was decided by rule
    assert [e for e in core.events() if e.kind == "verdict"] == []


def test_the_worker_runs_the_cascade_and_logs_which_judge_answered(
        world: Path, engine_standins, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.understand import queue, verdict, worker

    core = configure(world)
    fast_track_on(core, monkeypatch)
    monkeypatch.setattr(verdict, "open_decider", lambda core: StubJev(0.95))
    engine_standins.dispatcher.script = {"judge": verdict_answer(("SR-001", "supported", 0.9))}
    queue.enqueue(core, build_job(core, ["INT-001", "SR-001"]))
    assert worker.run_once(open_core(world), SESSION)
    logged = {e.payload["id"]: e.payload for e in open_core(world).events()
              if e.kind == "verdict"}
    assert logged["INT-001"]["by"] == "judge" and logged["SR-001"]["by"] == "judge"
    statuses = open_core(world).status(["INT-001", "SR-001"])     # the worker approved them
    assert {s.confirmation for s in statuses.values()} == {"confirmed"}


class TwoModels(StubJev):
    """JEV whose parts come from two model versions: ``answers`` per call, in order."""

    def __init__(self, answers: list[tuple[str, float]]) -> None:
        super().__init__(0.0)
        self.answers = list(answers)

    def approval(self, premise: str, hypothesis: str, *, subject: str,
                 claim_kind: str) -> Judgment:
        version, self.probability = self.answers.pop(0)
        found = super().approval(premise, hypothesis, subject=subject, claim_kind=claim_kind)
        return dataclasses.replace(found, backend=f"judge:{version}")


@pytest.mark.parametrize("answers", [[("jev-2", 0.93), ("jev-1", 0.99)],
                                     [("jev-1", 0.99), ("jev-2", 0.93)]])
def test_parts_judged_by_two_models_take_the_highest_floor_and_name_the_weakest(
        world: Path, answers: list[tuple[str, float]]) -> None:
    """The first part no longer decides: jev-1's calibration (0.95) is the floor whichever
    part it judged, and the verdict names the model of its weakest part."""
    from iaso.capture.calibrate import calibrations_by_model
    from iaso.understand import verdict

    core = configure(world)
    calibrate_to(core, 0.95)
    entry = build_job(core, ["SR-001"]).inputs["records"][0]
    found = verdict.decider_verdict(core, entry, TwoModels(answers),
                                    calibrations_by_model(core))
    assert found is not None and found["parts"] == 2
    assert (found["threshold"], found["clears"]) == (0.95, False)
    assert (found["judge"], found["model_version"]) == ("judge:jev-2", "jev-2")
