"""I-25: a decision model is asked the same thing once a week, and what it answered can be measured:
the other choices' probabilities, a link it did not clear, and a calibration of the model in use."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from capture.test_calibrate_jev_only import log_verdict, one_labelled
from capture_helpers import JevStub, use_jev

from iaso.api import open_core
from iaso.capture import judgecmd
from iaso.capture.calibrate import calibrate, labelled_set, logged_scores
from iaso.judgment import get_backend, reuse
from iaso.judgment.model import JudgmentAnswer, make_record
from iaso.understand import repin


@pytest.fixture
def stub(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    made = JevStub()
    use_jev(repo, made, monkeypatch)
    yield made
    made.close()


def _approve(repo: Path, words: str = "add two numbers") -> Any:
    return get_backend(open_core(repo), hook=False).approval(
        words, "it adds", subject="SR-001", claim_kind="example-restatement")


def _hint(repo: Path, words: str = "add two numbers") -> Any:
    return get_backend(open_core(repo), hook=False).ask(
        "Does this test check this example?", words, subject="SR-001", action="alignment")


def _plant(monkeypatch: pytest.MonkeyPatch, answer: JudgmentAnswer) -> None:
    """A row an agent wrote: whatever is asked, the file says ``answer``."""
    monkeypatch.setattr(reuse, "get", lambda root, request: make_record(
        request, outcome="ok", resolved_version=request.model, timestamp="2027-01-01T00:00:00Z",
        answers={name: answer for name, _ in request.questions}))


@pytest.mark.sr("SR-239")
def test_the_same_question_is_asked_once_a_week(
        repo: Path, stub: JevStub, monkeypatch: pytest.MonkeyPatch) -> None:
    first, second = _hint(repo), _hint(repo)
    assert len(stub.requests) == 1
    assert (second.verdict, second.probability, second.fingerprint, second.backend) == (
        first.verdict, first.probability, first.fingerprint, first.backend)
    _hint(repo, "multiply two numbers")
    assert len(stub.requests) == 2
    now = reuse.time.time
    monkeypatch.setattr(reuse.time, "time", lambda: now() + reuse.KEEP_S + 1)
    _hint(repo)
    assert len(stub.requests) == 3


@pytest.mark.sr("SR-239")
def test_a_planted_answer_approves_nothing(
        repo: Path, stub: JevStub, monkeypatch: pytest.MonkeyPatch) -> None:
    stub.noul = lambda state: 0.05
    _plant(monkeypatch, JudgmentAnswer("choice", "benign", {"benign": 0.99}, 0.99, "native"))
    assert _approve(repo).verdict != "benign" and len(stub.requests) == 1


@pytest.mark.sr("SR-198")
def test_a_planted_answer_renews_no_link(
        repo: Path, stub: JevStub, monkeypatch: pytest.MonkeyPatch) -> None:
    stub.noul = lambda state: 0.1
    _plant(monkeypatch, JudgmentAnswer.from_noul(0.99))
    tier = repin.DeciderTier(get_backend(open_core(repo), hook=False), 0.9)
    assert tier.clears(requirement="adds", link_id="SR-001#0", link_kind="implemented_by",
                       path="a.py", before="x = 1\n", after="x = 2\n") is None
    assert len(stub.requests) == 1


@pytest.mark.sr("SR-239")
def test_whether_the_judge_answers_now_is_always_asked(repo: Path, stub: JevStub) -> None:
    for asked in (1, 2):
        assert judgecmd._probe(open_core(repo))[0] and len(stub.requests) == asked


@pytest.mark.sr("SR-239")
def test_a_store_that_cannot_be_read_only_costs_the_call(repo: Path, stub: JevStub) -> None:
    (repo / ".git" / reuse.FILE).write_text("no database", encoding="utf-8")
    assert _hint(repo).verdict == _hint(repo).verdict == "yes"
    assert len(stub.requests) == 2


@pytest.mark.sr("SR-239")
def test_the_other_choices_are_logged_too(repo: Path, stub: JevStub) -> None:
    _approve(repo)
    (entry,) = open_core(repo).log_read("events", ["judgment"])
    assert entry.payload["probabilities"] == {"benign": 0.95, "contradicts": 0.05}


@pytest.mark.sr("SR-198")
def test_a_link_the_judge_did_not_clear_is_logged_with_its_score(
        repo: Path, stub: JevStub) -> None:
    stub.noul = lambda state: 0.4
    tier = repin.DeciderTier(get_backend(open_core(repo), hook=False), 0.9)
    assert tier.clears(requirement="adds", link_id="SR-001#0", link_kind="implemented_by",
                       path="a.py", before="x = 1\n", after="x = 2\n") is None
    (entry,) = open_core(repo).log_read("events", ["judgment"])
    assert (entry.payload["action"], entry.payload["verdict"], entry.payload["probability"]) == (
        "repin", "not-cleared", 0.4)


@pytest.mark.sr("SR-239")
def test_another_models_scores_do_not_stop_the_calibration_of_the_one_in_use(
        repo: Path, write_record, monkeypatch: pytest.MonkeyPatch) -> None:
    made, core, _item = one_labelled(repo, write_record, monkeypatch)
    real = [i for i in labelled_set(core) if not i.source.startswith("gen")]
    for i in real:
        log_verdict(core, i.record, i.hash, 0.9 if i.label == "yes" else 0.2, by="judge",
                    judge="judge:x", model="heygen/heygen-decision-1-turbo-20261112")
    log_verdict(core, real[0].record, real[0].hash, 0.5, by="judge", judge="judge:y",
                model="perplexity/pplx-decider-v1.3:free")       # the later one, by the fallback
    scores, version = logged_scores(open_core(repo))
    assert version == "heygen/heygen-decision-1-turbo-20261112" and len(scores) == len(real)
    asked = len(made.requests)
    entry, results = calibrate(open_core(repo))
    assert entry.payload["source"] == "logged" and len(made.requests) == asked
    assert sum(r.positives for r in results.values()) == sum(i.label == "yes" for i in real) > 0
    made.close()


@pytest.mark.sr("SR-239")
def test_a_pinned_score_counts_only_for_the_model_that_gave_it(
        monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.capture import calibrate as mod

    pin = mod.Item("SR-001", "example-restatement", "no", "answer", "p", ("h",), "sha256:1",
                   score=0.8, version="perplexity/pplx-decider-v1.3")
    other = mod.Item("SR-002", "example-restatement", "yes", "answer", "p", ("h",), "sha256:2")
    monkeypatch.setattr(mod, "labelled_set", lambda core: [pin, other])
    monkeypatch.setattr(mod, "logged_scores",
                        lambda core: ({("SR-002", "sha256:2"): 0.9}, "heygen/heygen-1"))
    monkeypatch.setattr(mod, "fingerprint", lambda core: {})
    seen: list[Any] = []
    monkeypatch.setattr(mod, "measure", lambda core, items, scores: seen.append(
        [(i.record, s) for i, s in zip(items, scores, strict=True)]) or {})
    mod.calibrate(SimpleNamespace(log_append=lambda *a: None))
    assert seen == [[("SR-002", 0.9)]]
