"""SR-248, SR-250: with the owner's switch on, a proposed record that only repeats their words is
approved on the judge model's plain "no", without a question (``by: auto-model``; owner,
2027-01-01: "Haiku alone"). The model is a stub. What the decision model approved before stands."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "capture"))
from iaso.api import open_core  # noqa: E402
from iaso.contracts import DispatchError  # noqa: E402
from iaso.understand import judge, verdict  # noqa: E402
from understand import test_judge_cascade  # noqa: E402
from understand.fakes import FakeDispatcher, as_worker  # noqa: E402
from understand.test_judge_cascade import (  # noqa: E402
    calibrate_to,
    clear,
    configure,
    fast_track_on,
)
from understand.test_judge_job import (  # noqa: E402
    SESSION,
    approve,
    build_job,
    intent_text,
    requirement_text,
    verdict_answer,
)

world = test_judge_cascade.world   # the shared fixture


def decision_model_approval(core: Any, record_id: str, kind: str, *answers: str) -> Any:
    """An approval as the decision model gave them until 2027-01-01; those still count."""
    job = build_job(core, [record_id])
    return SimpleNamespace(entries=judge._approve(
        core, job, [record_id], job.inputs["records"][0], "auto-judge", {
            "score": 0.99, "verdict": "benign", "confidence": 0.99, "confidence_label": "high",
            "backend": "judge:jev-1", "model_version": "jev-1", "calibration": None,
            "claim_kind": kind, "judge": "judge", "threshold": 0.9,
            "min_probability": 0.9, "min_confidence": "high", "parts": 1, "fingerprints": [],
            "prompt_via": "hook"}, set(), answers))


def judged(core: Any, ids: list[str], model: FakeDispatcher | None = None
           ) -> tuple[Any, Any, Any]:
    """``(job, answered, applied)`` of one judge job over ``ids``."""
    job = build_job(core, ids)
    done = verdict.cascade(core, job, system="judge", schema={},
                           dispatcher=model or FakeDispatcher())
    return job, done, judge.apply(core, job, done.answer)


def write(repo: Path, applied: Any) -> None:
    core = open_core(repo)
    with as_worker(repo, SESSION):
        for entry in applied.entries:
            core.log_append("events", entry["kind"], entry["payload"])


def approvals(applied: Any) -> list[dict[str, Any]]:
    return [e["payload"] for e in applied.entries if e["kind"] == "approval"]


def verdict_of(applied: Any, record_id: str) -> dict[str, Any]:
    return next(e["payload"] for e in applied.entries
                if e["kind"] == "verdict" and e["payload"]["id"] == record_id)


def model_for(*ids: str) -> FakeDispatcher:
    return FakeDispatcher({"judge": verdict_answer(*((i, "supported", 0.8) for i in ids))})


def asked(model: FakeDispatcher) -> list[str]:
    return [r["id"] for job in model.ran("judge") for r in job.inputs["records"]]


# ---- SR-248 -------------------------------------------------------------------------------


def confirmation(repo: Path, record_id: str) -> tuple[str, str | None]:
    status = open_core(repo).status([record_id])[record_id]
    return status.confirmation, status.approved_by


@pytest.mark.sr("SR-248")
@pytest.mark.parametrize("record_id", ["INT-001", "SR-001"])
def test_ex1_a_record_that_repeats_the_owner_is_approved_without_a_question(
        world: Path, monkeypatch: pytest.MonkeyPatch, record_id: str) -> None:
    core = configure(world)
    fast_track_on(core, monkeypatch)
    _, _, applied = judged(core, [record_id], clear(record_id))
    [approval] = approvals(applied)
    assert approval["by"] == "auto-model" and approval["session"] == SESSION
    assert approval["auto"] == {"model": "haiku", "model_version": "fake:haiku",
                                "repeats": True, "clear": True, "prompt_via": "hook"}
    assert judge.open_questions(open_core(world), SESSION) == []
    write(world, applied)
    assert confirmation(world, record_id) == ("confirmed", "auto-model")


@pytest.mark.sr("SR-248")
@pytest.mark.parametrize("question", ["repeats", "added"])
@pytest.mark.parametrize("cases", [
    [{"case": 1, "label": "yes"}], [], [{"case": 2, "label": "no"}],
    [{"case": 1, "label": "no"}, {"case": 1, "label": "yes"}], DispatchError("run", "no answer")])
def test_ex3_without_a_plain_no_nothing_is_approved_however_sure_the_judge_is(
        world: Path, monkeypatch: pytest.MonkeyPatch, cases: Any,
        question: str) -> None:
    core = configure(world)
    fast_track_on(core, monkeypatch)
    model = clear("SR-001")
    model.script[question] = cases if isinstance(cases, Exception) else {"cases": cases}
    _, _, applied = judged(core, ["SR-001"], model)
    assert approvals(applied) == [] and len(model.ran("judge")) == 1


@pytest.mark.sr("SR-248")
def test_the_judge_cannot_say_in_passing_that_a_record_only_repeats_the_owner(
        world: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    core = configure(world)
    fast_track_on(core, monkeypatch)
    model = FakeDispatcher({"judge": clear("SR-001").script["judge"]})
    model.script["judge"]["verdicts"][0]["repeats"] = True
    assert approvals(judged(core, ["SR-001"], model)[2]) == []


@pytest.mark.sr("SR-248")
def test_a_long_list_is_asked_ten_at_a_time_and_each_answer_is_its_own(
        world: Path, monkeypatch: pytest.MonkeyPatch, write_record: Any) -> None:
    core = configure(world)
    fast_track_on(core, monkeypatch)
    for n in range(2, 13):
        write_record(world, requirement_text(n, f"Page {n} loads", f"Page {n} loads in two seconds",
                                             intent=1, examples=(("a page", "asked", "it loads"),)))
    ids = [f"SR-{n:03}" for n in range(1, 13)]
    model = clear(*ids[:6], ids[11])
    _, _, applied = judged(open_core(world), ids, model)
    assert [len(j.inputs["records"]) for j in model.ran("repeats")] == [10, 2]
    assert sorted(a["records"][0]["id"] for a in approvals(applied)) == [*ids[:6], ids[11]]


@pytest.mark.sr("SR-251")
@pytest.mark.parametrize(("case", "why"), [
    ("no verdict", "without a question round"), ("another verdict", "without a question round"),
    ("rejected since", "without a question round"), ("another version", "without a question round"),
    ("quote only", "without a question round"), ("switch off", "without the owner's config"),
    ("no prompt", "no earlier prompt"), ("its own message", "recorded itself"),
    ("approved before", "had an approval before")])
def test_an_approval_from_the_owners_words_is_checked_again_when_it_is_read(
        world: Path, monkeypatch: pytest.MonkeyPatch, case: str, why: str) -> None:
    """A worker's entry counts only with the logged verdict, the switch and the prompt behind it."""
    from iaso.confirm import checked

    core = configure(world)
    fast_track_on(core, monkeypatch)
    _, _, applied = judged(core, ["SR-001"], clear("SR-001"))
    entries = [(e["kind"], json.loads(json.dumps(e["payload"]))) for e in applied.entries]
    given = next(p for k, p in entries if k == "verdict")
    approval = next(p for k, p in entries if k == "approval")
    item = {"id": "SR-001", "hash": given["hash"]}
    if case == "no verdict":
        entries = [e for e in entries if e[0] != "verdict"]
    elif case == "another verdict":
        del given["repeats"]
    elif case == "another version":
        given["hash"] = "sha256:0"
    elif case == "quote only":
        given["premise"] = "quote-only"
    elif case == "no prompt":
        approval["prompt_digest"] = "sha256:0"
    elif case == "its own message":
        del approval["auto"]["prompt_via"]
    elif case == "switch off":
        core.log_append("events", "config", {"by": "owner", "auto_approve": {"enabled": False}})
    elif case == "approved before":
        approve(core, "SR-001")
    with as_worker(world, SESSION):
        for kind, payload in entries:
            if kind == "approval" and case == "rejected since":
                core.log_append("events", "rejection", {"records": [item], "by": "owner",
                                                        "reason": "capture-error"})
            core.log_append("events", kind, payload)
    found = [w for e, w in checked(open_core(world))
             if e.kind == "approval" and e.payload.get("by") == "auto-model"]
    assert len(found) == 1 and why in (found[0] or "")
    if case != "approved before":
        assert confirmation(world, "SR-001")[0] == "proposed"


@pytest.mark.sr("SR-248")
def test_ex6_a_quote_only_premise_is_never_fast_tracked(
        repo: Path, write_record, monkeypatch: pytest.MonkeyPatch) -> None:
    """SR-248 EX-6: the premise is a message the agent recorded itself: logged quote-only."""
    said = "Keep the checkout plain, the shop is small."
    digest = "sha256:" + __import__("hashlib").sha256(said.encode("utf-8")).hexdigest()
    path = repo / ".iaso" / "session" / "prompts.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"digest": digest, "session": SESSION, "via": "turn",
                                "at": "2026-10-06T10:00:00Z", "text": said}) + "\n",
                    encoding="utf-8")
    write_record(repo, intent_text(1, "Keep the checkout plain", "A plain checkout",
                                   prompt=digest))
    core = configure(repo)
    fast_track_on(core, monkeypatch)
    _, _, applied = judged(core, ["INT-001"], clear("INT-001"))
    assert verdict_of(applied, "INT-001")["premise"] == "quote-only"
    assert approvals(applied) == []


@pytest.mark.sr("SR-248")
def test_ex9_an_edit_of_a_record_the_owner_confirmed_is_never_fast_tracked(
        world: Path, write_record, monkeypatch: pytest.MonkeyPatch) -> None:
    """SR-248 EX-9: the agent edits a requirement the owner confirmed: it stays an
    unconfirmed edit, however clear the verdict."""
    core = configure(world)
    approve(core, "SR-001")
    write_record(world, requirement_text(
        1, "Pages load in one second", "Public pages load within one second", intent=1,
        examples=(("a public page", "it is requested", "it loads within 1 second"),)))
    core = open_core(world)
    assert core.status(["SR-001"])["SR-001"].confirmation == "unconfirmed-edit"
    fast_track_on(core, monkeypatch)
    _, _, applied = judged(core, ["SR-001"], clear("SR-001"))
    assert approvals(applied) == []
    write(world, applied)
    assert open_core(world).status(["SR-001"])["SR-001"].confirmation == "unconfirmed-edit"


# ---- SR-242 -------------------------------------------------------------------------------


@pytest.mark.sr("SR-461")
def test_ex5_an_old_approval_at_its_threshold_still_fails_its_recheck(
        world: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An auto-judge approval whose score equals its calibrated 0.93 never stood."""
    core = configure(world)
    fast_track_on(core, monkeypatch, 0.93)
    from iaso.capture.autoapprove import recheck

    calibration = [e for e in core.events() if e.kind == "calibration"][-1]
    entry = type("E", (), {"payload": {
        "records": [{"id": "INT-001"}], "by": "auto-judge", "prompt_digest": "p",
        "auto": {"score": 0.93, "calibration": calibration.digest, "model_version": "jev-1",
                 "claim_kind": "intent-readback", "judge": "judge", "prompt_via": "hook",
                 "confidence_label": "high"}}})()
    problem = recheck(entry, {"enabled": True, "min_probability": 0.9},
                      {calibration.digest: calibration}, {"p"}, set())
    assert problem is not None and "not above the threshold 0.930" in problem


# ---- SR-250 -------------------------------------------------------------------------------


@pytest.mark.sr("SR-250")
def test_ex4_config_yaml_on_without_the_owners_event_is_not_the_fast_track(
        world: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """SR-250 EX-4: config.yaml says enabled, no owner switch event: not fast-tracked,
    validate warns about the mismatch."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    core = configure(world, "auto_approve: {enabled: true}\n")
    calibrate_to(core, 0.5)
    _, _, applied = judged(core, ["INT-001"], clear("INT-001"))
    assert approvals(applied) == []
    from iaso.validate import validate

    assert any(f.code == "auto-approve-mirror" and f.severity == "warning"
               for f in validate(open_core(world)))


@pytest.mark.sr("SR-250")
def test_ex7_the_agent_editing_config_yaml_never_switches_the_fast_track_on(
        world: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """SR-250 EX-7: the owner switched it off; the agent writes enabled true in config.yaml:
    the next record judged does not take the fast track."""
    core = configure(world)
    fast_track_on(core, monkeypatch)
    core.log_append("events", "config", {"by": "owner", "auto_approve": {"enabled": False}})
    config = world / ".iaso" / "config.yaml"
    config.write_text(config.read_text(encoding="utf-8") + "auto_approve: {enabled: true}\n",
                      encoding="utf-8")
    core = open_core(world)
    _, _, applied = judged(core, ["INT-001"], clear("INT-001"))
    assert approvals(applied) == []


# ---- the rest of the task ------------------------------------------------------------------


@pytest.mark.sr("SR-461")
def test_old_automatic_approval_still_confirms_the_record(world: Path, monkeypatch) -> None:
    from dataclasses import replace

    from iaso import log
    from iaso.confirm import entry_problem
    from iaso.normalize import canonical_json

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    core = configure(world)
    core.log_append("events", "config", {"by": "owner", "auto_approve": {"enabled": True}})
    write(world, decision_model_approval(core, "INT-001", "intent-readback"))
    core = open_core(world)
    [entry] = core.log_read("events", kinds=["approval"])
    path = core.paths.log_dir / entry.name
    raw = json.loads(path.read_bytes())
    raw["payload"]["by"] = "auto-jev"
    raw["payload"]["auto"]["judge"] = "jev"
    raw["digest"] = log.entry_digest(raw)
    original = canonical_json(raw) + b"\n"
    path.write_bytes(original)

    core = open_core(world)
    status = core.status(["INT-001"])["INT-001"]
    assert (status.confirmation, status.approved_by) == ("confirmed", "auto-judge")
    assert path.read_bytes() == original
    [loaded] = core.log_read("events", kinds=["approval"])
    assert loaded.digest == raw["digest"]
    modified = replace(loaded, payload={**loaded.payload, "records": []})
    assert "modified" in (entry_problem(modified, set(), ()) or "")


@pytest.mark.sr("SR-210")
@pytest.mark.parametrize("kind,payload", [
    ("approval", {"by": "auto-judge", "records": [{"id": "INT-001", "hash": "sha256:0"}]}),
    ("pre-intent", {"source": "sha256:0", "text": "yes"}),
])
def test_an_auto_jev_or_pre_intent_entry_needs_the_workers_token(
        world: Path, monkeypatch: pytest.MonkeyPatch, kind: str,
        payload: dict[str, Any]) -> None:
    """An ``auto-judge`` approval or a ``pre-intent`` written without the worker token is
    refused; the worker writes it."""
    from iaso.log import LogError

    monkeypatch.delenv("IASO_WORKER", raising=False)
    core = open_core(world)
    with pytest.raises(LogError, match="worker only"):
        core.log_append("events", kind, {**payload, "session": SESSION})
    with as_worker(world, SESSION):
        core.log_append("events", kind, {**payload, "session": SESSION})
    assert [e.kind for e in open_core(world).events()].count(kind) == 1


@pytest.mark.sr("SR-747")
def test_the_judge_reads_what_a_record_replaces_and_again_when_that_changes(
        world: Path, write_record) -> None:  # noqa: F811
    from iaso.contracts import Target
    from iaso.understand import backlog
    from understand.test_judge_job import requirement_text

    write_record(world, requirement_text(2, "Pages load in five seconds",
                                         "Public pages load within five seconds", intent=1))
    answer = FakeDispatcher({"judge": {"verdicts": [{
        "id": "SR-001", "verdict": "supported", "confidence": 0.95, "clear": True,
        "beyond": [], "contradicts": []}]}})
    job, done, applied = judged(open_core(world), ["SR-001"], answer)
    assert "It replaces" not in job.inputs["records"][0]["text"]
    write(world, applied)
    core = open_core(world)
    record = core.index()["SR-001"]
    assert backlog.judged_ids(core, [record]) == {"SR-001"}
    core.add_link("SR-001", "supersedes", Target(record="SR-002"))
    core = open_core(world)
    assert backlog.judged_ids(core, [core.index()["SR-001"]]) == set()
    again = build_job(core, ["SR-001"])
    assert again.id != job.id
    assert "It replaces SR-002: " in again.inputs["records"][0]["text"]
    assert "within five seconds" in again.inputs["records"][0]["text"]
    late = judge.apply(core, job, done.answer)      # the link came while the judge read
    assert approvals(late) == [] and "changed while it was judged" in "\n".join(late.notes)
