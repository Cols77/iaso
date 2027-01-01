"""SR-237: a new requirement is read against every live one in the background, and the agent hears
of the likeliest few with its next message."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from capture_helpers import record_text

from iaso import judgment
from iaso.api import open_core
from iaso.judgment import JudgmentUnavailable, decider
from iaso.judgment.model import JudgmentAnswer, make_record
from iaso.judgment.tiers import Thresholds
from iaso.understand import clash, jobs, queue
from iaso.understand.worker import run_once

pytestmark = pytest.mark.sr("SR-237")


@pytest.fixture
def rules(repo: Path, write_record, monkeypatch) -> Path:
    """Thirty live rules that share no word with the new one, SR-099."""
    monkeypatch.setenv("IASO_SESSION_ID", "s1")
    monkeypatch.setattr(queue.worker, "start_detached", lambda *a, **kw: None)
    for n in range(1, 31):
        write_record(repo, record_text(f"SR-{n:03}", f"rule {n}", statement=f"Statement {n}."))
    write_record(repo, record_text("SR-099", "fees have no cap", statement="Fees are unlimited."))
    return repo


def _model(monkeypatch, likely: dict[str, float]) -> list[Any]:
    """The decision model, sure of the clashes in ``likely``; returns the questions it got."""
    asked: list[Any] = []

    def judge(request: Any) -> Any:
        asked.append(request)
        return make_record(request, outcome="ok", resolved_version="m",
                           timestamp="2027-01-02T00:00:00Z", answers={
                               name: JudgmentAnswer("noul", likely.get(name, 0.1),
                                                    {"true": likely.get(name, 0.1)}, 0.9, "native")
                               for name, _ in request.questions})

    monkeypatch.setattr(judgment, "get_backend", lambda core, *, hook: decider.DeciderBackend(
        core, SimpleNamespace(judge=judge, last_error="", wait_s=None), model="m",
        validated_against=None, thresholds=Thresholds()))
    return asked


def _told(repo: Path) -> list[str]:
    path = repo / ".iaso" / "session" / "s1" / "agent_notes.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def _check(repo: Path, *ids: str) -> None:
    clash.queue_for_capture(open_core(repo), ids)
    run_once(open_core(repo), "s1")


def test_every_live_rule_is_read_and_the_likeliest_three_are_told(rules: Path,
                                                                  monkeypatch) -> None:
    asked = _model(monkeypatch, {"SR-004": .75, "SR-011": .99, "SR-020": .8, "SR-029": .9,
                                 "SR-030": .69})
    _check(rules, "SR-099")
    assert sorted(name for r in asked for name, _ in r.questions) == [
        f"SR-{n:03}" for n in range(1, 31)]
    assert all("Fees are unlimited." in r.state for r in asked)
    (line,) = _told(rules)
    assert line.startswith("iaso: only a hint: SR-099 may clash with SR-011 (rule 11); "
                           "SR-029 (rule 29); SR-020 (rule 20). ")
    assert "SR-004" not in line and "ask" not in line


def test_nothing_likely_or_no_model_says_nothing_and_leaves_no_failure(rules: Path,
                                                                       monkeypatch) -> None:
    _model(monkeypatch, {"SR-004": .69})
    _check(rules, "SR-099")

    def gone(core: Any, *, hook: bool) -> Any:
        raise JudgmentUnavailable("decision", "HTTP 402")

    monkeypatch.setattr(judgment, "get_backend", gone)
    _check(rules, "SR-001")
    assert _told(rules) == [] and queue.failures(open_core(rules), "s1") == []
    assert jobs.pending(rules, "s1") == []


def test_a_settled_or_replaced_rule_is_not_named(rules: Path, write_record, monkeypatch) -> None:
    def link(kind: str, to: str) -> dict[str, str]:
        return {"kind": kind, "to": to}

    write_record(rules, record_text("INT-001", "fees", quote="no cap on fees"))
    write_record(rules, record_text("SR-099", "fees have no cap", statement="Fees are unlimited.",
                                    links=[link("derives_from", "INT-001"),
                                           link("supersedes", "SR-011")]))
    write_record(rules, record_text("DEC-001", "both stay", question="q", chosen="both", links=[
        link("derives_from", "INT-001"), link("decides", "SR-029")]))
    asked = _model(monkeypatch, {"SR-011": .99, "SR-029": .9})
    _check(rules, "SR-099", "SR-011", "INT-001")     # a replaced rule or an intent is not read
    names = {name for r in asked for name, _ in r.questions}
    assert len(names) == 28 and not names & {"SR-011", "SR-029", "SR-099"}
    assert _told(rules) == []


def test_a_capture_queues_the_reading_and_does_not_wait_for_it(repo: Path, monkeypatch) -> None:
    from iaso.capture.capture import capture

    monkeypatch.setenv("IASO_SESSION_ID", "s1")
    monkeypatch.setattr(queue.worker, "start_detached", lambda *a, **kw: None)
    asked = _model(monkeypatch, {})
    capture(open_core(repo), {"intent": {"title": "fees", "quote": "no cap on fees"},
                              "requirements": [{"title": "fees have no cap",
                                                "statement": "Fees are unlimited.",
                                                "examples": [{"given": "a fee of 900",
                                                              "when": "it is billed",
                                                              "then": "900 is billed"}]}]})
    waiting = [j for j in jobs.pending(repo, "s1") if j.kind == "clash"]
    assert [j.inputs["record"] for j in waiting] == ["SR-001"]
    assert not any("cannot both be followed" in q.instructions
                   for r in asked for _, q in r.questions)
