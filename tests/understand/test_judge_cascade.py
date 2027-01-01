"""SR-242: the judge model (understand.judge_model) gives every verdict, marked as the model's; the
decision model is never asked about a record. With the model out of reach the verdict waits and the
step says so once. The models are stubs."""

from __future__ import annotations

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


def run(core: Any, ids: list[str], *, model: FakeDispatcher):
    from iaso.understand import verdict

    job = build_job(core, ids)
    return job, verdict.cascade(core, job, system="judge", schema={},
                                dispatcher=model)


def clear(*ids: str) -> FakeDispatcher:
    """The judge model saying of each record that it only repeats the owner (no to both short
    questions), and finding it clear when it reads it at length."""
    def no(job: Any) -> dict[str, Any]:
        return {"cases": [{"case": n, "sentence": "", "label": "no" if i in ids else "yes"}
                          for n, i in enumerate(job.inputs["records"], 1)]}

    return FakeDispatcher({"repeats": no, "added": no,
        "judge": {"verdicts": [
            {"id": i, "verdict": "supported", "confidence": 0.95, "beyond": [],
             "contradicts": [], "clear": True} for i in ids]}})


def by_id(cascaded: Any) -> dict[str, dict[str, Any]]:
    return {v["id"]: v for v in cascaded.answer["verdicts"]}


def test_ex1_the_judge_model_answers_alone_and_approves_what_repeats_the_owner(
        world: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Owner, 2027-01-01 ("Haiku alone"): the decision model, set up and with its key, is asked
    nothing; the judge model's clear verdict approves."""
    from iaso.judgment.decider import DeciderBackend
    from iaso.understand import judge

    def never(*a: Any, **k: Any) -> Any:
        raise AssertionError("the decision model was asked about a record")

    monkeypatch.setattr(DeciderBackend, "_ask", never)
    core = configure(world)
    fast_track_on(core, monkeypatch)
    model = clear("INT-001", "SR-001")
    job, cascaded = run(core, ["INT-001", "SR-001"], model=model)
    assert {i: (v["verdict"], v["by"], v["model"]) for i, v in by_id(cascaded).items()} == {
        i: ("supported", "model", "haiku") for i in ("INT-001", "SR-001")}
    assert [j.kind for j in model.jobs] == ["repeats", "added"]  # nothing left to read
    entries = judge.apply(core, job, cascaded.answer).entries
    assert [e["payload"]["by"] for e in entries if e["kind"] == "approval"] == ["auto-model"] * 2
    assert not any("decider_score" in e["payload"] for e in entries)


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
    cascaded = verdict.cascade(core, job, system="judge", schema={})
    assert asked == ["sonnet"]
    v = by_id(cascaded)["SR-001"]
    assert v["model"] == "sonnet" and v["by"] == "model"
    logged = next(e["payload"] for e in judge.apply(core, job, cascaded.answer).entries
                  if e["kind"] == "verdict")
    assert logged["model"] == "sonnet"          # logged with the model's name


def test_judge_model_is_haiku_by_default(world: Path) -> None:
    assert open_core(world).config.understand.judge_model == "haiku"


def test_ex4_neither_reachable_the_verdict_waits_and_says_so_once(world: Path) -> None:
    from iaso.understand import verdict

    core = configure(world)
    calibrate_to(core)
    model = FakeDispatcher(reason="no model answered")
    job = build_job(core, ["INT-001"])
    with pytest.raises(verdict.Waiting) as first:
        verdict.cascade(core, job, system="judge", schema={}, dispatcher=model)
    assert "is waiting" in first.value.line
    with pytest.raises(verdict.Waiting) as second:
        verdict.cascade(core, job, system="judge", schema={}, dispatcher=model)
    assert second.value.line == ""                      # said once
    assert model.jobs == []                             # nothing was decided by rule
    assert [e for e in core.events() if e.kind == "verdict"] == []


def test_the_worker_runs_the_cascade_and_logs_which_judge_answered(
        world: Path, engine_standins, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.understand import queue, worker

    core = configure(world)
    fast_track_on(core, monkeypatch)
    engine_standins.dispatcher.script = clear("INT-001", "SR-001").script
    queue.enqueue(core, build_job(core, ["INT-001", "SR-001"]))
    assert worker.run_once(open_core(world), SESSION)
    logged = {e.payload["id"]: e.payload for e in open_core(world).events()
              if e.kind == "verdict"}
    assert logged["INT-001"]["by"] == "model" and logged["SR-001"]["by"] == "model"
    statuses = open_core(world).status(["INT-001", "SR-001"])     # the worker approved them
    assert {s.confirmation for s in statuses.values()} == {"confirmed"}
