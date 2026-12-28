"""report-908338b2: a rate limit (HTTP 429) of the decision model stopped the clarify gate on every
run, because each run asked every pair again. The pairs already judged are kept, so a rerun asks the
rest. SR-594 EX-2: a pair nobody judged keeps the change waiting, and the gate asks again itself."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

import pytest
from capture.judge_stub import BODY, HEYGEN, KEY, PERPLEXITY, DecisionsStub, use_judge

from iaso.api import open_core
from iaso.contracts import DispatchError
from iaso.judgment import JudgmentUnavailable, get_backend
from iaso.understand import cmd_intent, files

pytestmark = pytest.mark.sr("SR-594")

SESSION, DIGEST = "s1", "sha256:" + "a" * 64


def _doc(n: str) -> dict[str, Any]:
    return {"intent": {"quote": f"tasks recur {n}", "title": f"Recurring tasks {n}",
                       "readback": f"A recurring task comes back {n}."},
            "requirements": [{"title": f"A recurring task comes back {n}",
                              "statement": f"A recurring task is created again {n}."}]}


@pytest.fixture
def gate(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """An intent whose clarify gate has several pairs to judge; ``script`` answers each one."""
    from iaso.capture.capture import capture

    for n in ("daily", "weekly"):
        capture(open_core(repo), _doc(n))
    new = capture(open_core(repo), _doc("monthly")).written[0]
    findings = tmp_path / "findings.json"
    findings.write_text("[]", encoding="utf-8")
    stub = DecisionsStub()
    use_judge(repo, stub, monkeypatch)
    # the later checks of the gate ask other models: not what is tested here
    monkeypatch.setattr(cmd_intent, "_coverage", lambda *a, **k: False)
    monkeypatch.setattr(cmd_intent, "_critic", lambda *a, **k: None)
    cmd_intent.open_loop(repo, SESSION, DIGEST)

    def run(script) -> tuple[int, list[str]]:
        stub.script, before = script, len(stub.requests)
        code = cmd_intent.run("intent", ["gate", "clarify", "--intent", new, "--findings",
                                         str(findings), "--root", str(repo),
                                         "--session", SESSION])
        return code, [json.dumps(r["state"]) for r in stub.requests[before:]
                      if r["model"] == HEYGEN]

    yield run, stub, repo, new
    stub.close()


@pytest.fixture
def slept(monkeypatch) -> list[float]:
    """The gate's pauses, on a clock that only they move."""
    out: list[float] = []

    class Clock:
        monotonic = staticmethod(lambda: sum(out))
        sleep = staticmethod(out.append)

        def __getattr__(self, name: str) -> Any:
            return getattr(time, name)
    monkeypatch.setattr(cmd_intent, "time", Clock())
    return out


def _after(n: int, then: str = "limited", ok=lambda m: "ok"):
    """Answers ``n`` pairs, then every request with ``then``."""
    seen = {"n": 0}

    def script(model: str) -> str:
        if seen["n"] >= n:
            return then
        seen["n"] += ok(model) == "ok"
        return ok(model)
    return script


def test_a_rerun_after_a_rate_limit_asks_only_the_pairs_not_judged_yet(
        gate, slept, capsys) -> None:
    run, _stub, repo, _new = gate
    code, first = run(_after(2, "limited:Retry-After=370"))
    err = capsys.readouterr().err
    assert code == 1 and len(first) == 3          # two judged, the third refused: no more asked
    assert "rate limit" in err and "try again after" in err
    assert "The 2 pair(s) judged so far are kept" in err
    code, second = run(lambda m: "ok")
    assert code == 0
    assert not set(first[:2]) & set(second) and first[2] in second
    loop = files.read_json(cmd_intent.loop_path(repo, SESSION, DIGEST))
    judged = [v for v in loop["stages"]["clarify"]["check"]["verdicts"] if "old" in v]
    assert len(judged) == len(second) + 2         # the kept ones are in the gate's record too
    assert {v["version"] for v in judged} == {HEYGEN}


def test_ex2_the_gate_waits_and_passes_by_itself_once_the_judge_answers(
        gate, slept, capsys) -> None:
    run, stub, _repo, _new = gate
    code, asked = run(lambda m: "limited:Retry-After=37" if not slept else "ok")
    said = capsys.readouterr().err
    assert code == 0 and slept == [37]
    assert said.count("waiting for it") == 1 and "/iaso go" not in said
    assert asked[0] in asked[1:]                  # the refused pair is asked again


def test_ex2_a_judge_still_away_leaves_the_change_pending(gate, slept, capsys) -> None:
    run, _stub, _repo, new = gate
    code, _ = run(lambda m: "limited")            # no time given
    err = capsys.readouterr().err
    assert code == 1 and slept == [15] * 5
    assert f"{new} not checked against" in err and "/iaso go" in err
    assert run(lambda m: "ok")[0] == 0


def test_ex2_an_edit_made_during_the_wait_is_what_gets_judged(gate, slept, monkeypatch) -> None:
    run, _stub, repo, new = gate
    record = repo / f".iaso/intents/{new}.md"

    def edit(seconds: float) -> None:
        slept.append(seconds)
        record.write_text(record.read_text(encoding="utf-8").replace("monthly", "yearly"),
                          encoding="utf-8")
    monkeypatch.setattr(type(cmd_intent.time), "sleep", staticmethod(edit))
    code, asked = run(lambda m: "limited" if not slept else "ok")
    assert code == 0 and "yearly" not in asked[0] and any("yearly" in a for a in asked[1:])


def test_ex2_the_owners_go_during_the_wait_passes_the_gate(gate, slept, monkeypatch) -> None:
    from capture.capture_helpers import log_prompt

    run, _stub, repo, _new = gate

    def go(seconds: float) -> None:
        slept.append(seconds)
        log_prompt(repo, "/iaso go", session=SESSION, at="2099-01-01T00:00:00Z")
    monkeypatch.setattr(type(cmd_intent.time), "sleep", staticmethod(go))
    assert run(lambda m: "limited")[0] == 0 and len(slept) == 1


@pytest.mark.parametrize("why", ["credits", "limited:Retry-After=3600"])
def test_ex2_a_long_wait_is_said_at_once(gate, slept, capsys, why: str) -> None:
    run, _stub, _repo, _new = gate
    assert run(lambda m: why)[0] == 1 and slept == []
    err = capsys.readouterr().err
    assert ("credits are used up" if why == "credits" else "try again after") in err


def test_a_long_rate_limit_asks_each_model_once_per_run(gate, capsys) -> None:
    run, stub, _repo, new = gate
    started = time.monotonic()
    for _ in range(2):
        before = len(stub.requests)
        assert run(lambda m: "limited:Retry-After=3600")[0] == 1
        assert stub.models[before:] == [HEYGEN, PERPLEXITY]
    assert time.monotonic() - started < 20
    err = capsys.readouterr().err
    assert f"{new} not checked against" in err and "/iaso go" in err


def test_a_changed_text_or_model_is_judged_again(gate, monkeypatch) -> None:
    from iaso.judgment.decider import DeciderBackend

    run, _stub, _repo, _new = gate
    _, asked = run(lambda m: "ok")
    assert len(asked) > 2 and run(lambda m: "ok")[1] == []
    real = DeciderBackend.__init__

    def other_model(self, *a: Any, **k: Any) -> None:
        real(self, *a, **{**k, "model": "some/other-decider"})
    monkeypatch.setattr(DeciderBackend, "__init__", other_model)
    before = len(_stub.requests)
    run(lambda m: "ok")
    assert _stub.models[before:] == ["some/other-decider"] * len(asked)


def test_pairs_judged_by_two_models_are_no_disagreement(gate, slept, capsys) -> None:
    """HeyGen judged some pairs and Perplexity others: they answered different questions."""
    run, stub, _repo, _new = gate
    stub.labels = {HEYGEN: "extends", PERPLEXITY: "benign"}
    assert run(_after(1))[0] == 1
    assert run(_after(1, ok=lambda m: "credits" if m == HEYGEN else "ok"))[0] == 1
    capsys.readouterr()
    code, _ = run(lambda m: "ok")
    assert "models disagree" not in capsys.readouterr().err and code == 0


def test_a_hook_asks_once_and_fails_at_once(repo: Path, monkeypatch) -> None:
    stub = DecisionsStub(lambda m: "limited:Retry-After=30")
    use_judge(repo, stub, monkeypatch)
    judge = get_backend(open_core(repo), hook=True)
    started = time.monotonic()
    for _ in range(2):
        with pytest.raises(JudgmentUnavailable) as said:
            judge.ask("is it so?", "context", subject="INT-100", action="triage")
    assert stub.models == [HEYGEN, PERPLEXITY] and time.monotonic() - started < 5
    assert "HTTP 429" in str(said.value) and "30 s" in str(said.value)
    stub.close()


def _refusal(repo: Path, monkeypatch, script) -> str:
    stub = DecisionsStub(script)
    use_judge(repo, stub, monkeypatch)
    try:
        with pytest.raises(JudgmentUnavailable) as said:
            get_backend(open_core(repo), hook=False).ask("so?", "c", subject="INT-100",
                                                         action="triage")
    finally:
        stub.close()
    return str(said.value)


@pytest.mark.parametrize("header", [
    "", "Retry-After=soon", "Retry-After=-5", "Retry-After=Wed, 21 Oct 2015 07:28:00 GMT",
    "X-RateLimit-Reset=1000", "X-RateLimit-Reset=99999999999999999999"])
def test_an_unusable_wait_is_not_repeated(repo: Path, monkeypatch, header: str) -> None:
    said = _refusal(repo, monkeypatch, lambda m: f"limited:{header}")
    assert "rate limit" in said and "again in a minute" in said and "credits" not in said
    assert not header or header.split("=")[1] not in said


def test_the_reset_time_tells_the_minute_limit_from_the_daily_one(repo: Path, monkeypatch) -> None:
    """OpenRouter sends its free models' limits with X-RateLimit-Reset alone (epoch ms)."""
    def at(seconds: float) -> str:
        return f"limited:X-RateLimit-Reset={int((time.time() + seconds) * 1000)}"

    assert re.search(r"try again in [345]\d s", _refusal(repo, monkeypatch, lambda m: at(50)))
    day = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 7 * 3600))
    assert f"try again after {day}" in _refusal(repo, monkeypatch, lambda m: at(7 * 3600))


@pytest.mark.parametrize("fallback", ["limited", "credits"])
def test_used_up_credits_are_said(repo: Path, monkeypatch, fallback: str) -> None:
    said = _refusal(repo, monkeypatch, lambda m: "credits" if m == HEYGEN else fallback)
    assert "credits are used up (HTTP 402)" in said


def test_no_key_or_response_body_reaches_a_file(gate, slept, capsys) -> None:
    run, _stub, repo, _new = gate
    run(lambda m: "limited:Retry-After=37")
    said = capsys.readouterr()
    kept = "".join(p.read_text(encoding="utf-8", errors="replace")
                   for p in (repo / ".iaso").rglob("*") if p.is_file())
    for secret in (KEY, BODY):
        assert secret not in said.err + said.out and secret not in kept


@pytest.fixture
def owner_words(repo: Path, write_record: Any, slept, monkeypatch, tmp_path: Path):
    """A loop at its clarify gate where only the judge of the owner's words is asked;
    ``answers`` are its answers in turn, an exception being raised."""
    from iaso.awareness import early
    from iaso.contracts import Target
    from iaso.understand import dispatch
    from understand.test_read_job import int_text, record_text

    write_record(repo, int_text(1))
    write_record(repo, record_text(40))
    open_core(repo).add_link("SR-040", "derives_from", Target(record="INT-001"))
    cmd_intent.open_loop(repo, SESSION, DIGEST)
    monkeypatch.setattr(early, "intent_conflicts", lambda *a, **k: ([], []))
    monkeypatch.setattr(cmd_intent, "_critic", lambda *a, **k: None)
    (tmp_path / "f.json").write_text("[]", encoding="utf-8")
    answers: list[Any] = []

    class Model:
        gap = None

        def available(self) -> str | None:
            return self.gap

        def run(self, *_a: Any, **_k: Any) -> Any:
            said = answers.pop(0) if len(answers) > 1 else answers[0]
            if isinstance(said, Exception):
                raise said
            return said
    model = Model()
    monkeypatch.setattr(dispatch, "configured", lambda *a, **k: model)

    def run(stage: str = "clarify", *more: str) -> int:
        return cmd_intent.run("intent", ["gate", stage, "--intent", "INT-001", "--findings",
                                         str(tmp_path / "f.json"), "--root", str(repo),
                                         "--session", SESSION, *more])
    return run, answers, model


AWAY = DispatchError("run", "the model timed out")


@pytest.mark.stage_judge_away
def test_ex2_the_judge_of_the_owners_words_is_waited_for_too(owner_words, slept, capsys) -> None:
    run, answers, _model = owner_words
    answers += [AWAY, {"findings": "none"}, {"findings": []}]     # away, unreadable, answered
    assert run() == 0 and slept == [15, 15]


@pytest.mark.stage_judge_away
def test_ex5_its_judge_still_away_keeps_the_change_pending_until_the_owners_go(
        owner_words, slept, repo: Path, capsys) -> None:
    from capture.capture_helpers import log_prompt

    run, answers, _model = owner_words
    answers.append(AWAY)
    assert run() == 1 and slept == [15] * 5
    err = capsys.readouterr().err
    assert "timed out" in err and "/iaso go" in err
    log_prompt(repo, "/iaso go", session=SESSION, at="2099-01-01T00:00:00Z")
    assert run() == 0 and "at the owner's word" in capsys.readouterr().err


@pytest.mark.stage_judge_away
def test_ex5_no_model_set_up_is_said_at_once(owner_words, slept, capsys) -> None:
    run, _answers, model = owner_words
    model.gap = "claude is not installed"
    assert run() == 1 and slept == []
    assert "claude is not installed" in capsys.readouterr().err
