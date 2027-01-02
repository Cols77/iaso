"""The intent loop's commands and state (SR-193, SR-194, SR-197): ``iaso intent open``, ``gate``,
``done`` and ``status``."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from capture.capture_helpers import log_prompt

from iaso import log
from iaso.api import open_core
from iaso.capture import proof
from iaso.capture.capture import capture
from iaso.contracts import Target
from iaso.understand import clarify, cmd_intent, files, gate, hooks, typed, worker
from understand.fakes import agree_plan, no_design
from understand.test_read_job import int_text, record_text

pytestmark = pytest.mark.sr("SR-222")

SESSION = "s1"
WORDS = "add multiply next to add"
NO_GAP = {"intent": "yes", "topic": "multiply", "gap": False, "gaps": []}
DIGEST = "sha256:" + "a" * 64


def _say(repo: Path, text: str) -> str:
    core = open_core(repo)
    digest = log_prompt(repo, text, session=SESSION)
    hooks.on_prompt(SimpleNamespace(session_id=SESSION), core, {"digest": digest, "text": text})
    return digest


def _jobs(repo: Path) -> list[str]:
    return sorted(p.stem for p in files.jobs_dir(repo, SESSION).glob("*.json"))


def _run(repo: Path, *argv: str) -> int:
    return cmd_intent.run("intent", [*argv, "--root", str(repo), "--session", SESSION])


@pytest.mark.sr("SR-223")
@pytest.mark.parametrize("words", ["claude plugin update iaso@iaso",
                                   "are there anything to merge on main?"])
def test_sr223_ex7_words_that_change_nothing_open_no_loop_and_ask_nothing(
        repo: Path, engine_standins: Any, capsys: pytest.CaptureFixture, words: str,
        monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.understand import worker

    monkeypatch.setenv("CLAUDE_CODE_SESSION_ATTENDED", "1")     # nor how strictly to check it
    engine_standins.dispatcher.script = {"clarify": {"intent": "no", "gap": False, "gaps": []}}
    _say(repo, "/iaso intent " + words)
    worker.run_once(open_core(repo), SESSION)
    capsys.readouterr()
    assert _run(repo, "open", "--wait", "--timeout", "5") == 0
    said = capsys.readouterr().out
    assert cmd_intent.NO_CHANGE in said
    assert "question tool" not in said and "How strictly" not in said
    assert not list(cmd_intent.loops(repo, SESSION))


def _findings(tmp_path: Path, *levels: str) -> str:
    path = tmp_path / "findings.json"
    path.write_text(json.dumps([{"level": lv, "what": f"a {lv} finding"} for lv in levels]))
    return str(path)


@pytest.fixture
def intent(repo: Path, write_record: Any) -> Path:
    """INT-001 with the requirement SR-040 deriving from it, and an open loop."""
    write_record(repo, int_text(1))
    write_record(repo, record_text(40))
    open_core(repo).add_link("SR-040", "derives_from", Target(record="INT-001"))
    cmd_intent.open_loop(repo, SESSION, DIGEST)
    return repo


def _loop(repo: Path) -> dict[str, Any]:
    return files.read_json(cmd_intent.loop_path(repo, SESSION, DIGEST))


def test_ex1_the_typed_command_is_checked_and_opens_the_loop(repo: Path, engine_standins: Any,
                                                             capsys: pytest.CaptureFixture) -> None:
    text = "/iaso intent " + WORDS
    assert typed.parse(text) == typed.Typed("intent", words=WORDS)
    assert clarify.commanded_words(text) == WORDS
    engine_standins.dispatcher.script = {"clarify": NO_GAP}
    digest = _say(repo, text)
    assert [j for j in _jobs(repo) if j.startswith("clarify-")] and gate.is_closed(repo, SESSION)
    worker.run_once(open_core(repo), SESSION)
    assert _run(repo, "open", "--wait", "--timeout", "5") == 0
    loop = files.read_json(cmd_intent.loop_path(repo, SESSION, digest))
    assert loop["digest"] == digest and loop["intent"] is None
    assert {s: v["state"] for s, v in loop["stages"].items()} == {
        "clarify": "open", "plan": "open", "build": "open"}
    assert "intent loop open" in capsys.readouterr().out
    assert not list((repo / ".iaso" / "intents").glob("*.md"))   # no record until it is clear


def test_a_ready_check_of_an_open_loop_hands_over_to_capture_not_building(
        repo: Path, engine_standins: Any, capsys: pytest.CaptureFixture) -> None:
    """report-26082d0f: the loop's gates are still open, so the next action is capture and the
    judge; the ordinary check keeps its own wording."""
    from iaso.understand import cmd_clarify

    engine_standins.dispatcher.script = {"clarify": NO_GAP}
    _say(repo, "/iaso intent " + WORDS)
    core = open_core(repo)
    worker.run_once(core, SESSION)
    assert cmd_clarify.wait(core, SESSION, timeout=5).lines[0] == cmd_clarify.READY
    assert _run(repo, "open", "--wait", "--timeout", "5") == 0
    out = capsys.readouterr().out
    assert "intent loop open" in out
    assert "start building" not in out
    assert "capture the intent and its requirements" in out
    assert "iaso intent gate clarify" in out and "Build nothing yet" in out


def test_a_later_ready_check_names_the_next_gate_until_both_pass(
        repo: Path, engine_standins: Any, capsys: pytest.CaptureFixture) -> None:
    """report-26082d0f: the rerun after answers (clarify --wait) hands over too; then the
    plan gate is named, and only once it passed may building start."""
    from iaso.understand import cmd_clarify

    engine_standins.dispatcher.script = {"clarify": NO_GAP}
    _say(repo, "/iaso intent " + WORDS)
    worker.run_once(open_core(repo), SESSION)
    assert _run(repo, "open", "--wait", "--timeout", "5") == 0
    capsys.readouterr()

    def again() -> list[str]:
        args = ["--wait", "--json", "--root", str(repo), "--session", SESSION, "--timeout", "5"]
        assert cmd_clarify.run("clarify", args) == 0
        clarified = capsys.readouterr().out
        assert _run(repo, "open", "--wait", "--timeout", "5") == 0
        return [clarified, capsys.readouterr().out]

    for out in again():
        assert "Build nothing yet" in out and "start building" not in out
    (path, data), = cmd_intent.loops(repo, SESSION)
    data["stages"]["clarify"]["state"] = "passed"
    cmd_intent.save(path, data)
    for out in again():
        assert "iaso intent gate plan" in out and "start building" not in out
        assert "gate clarify" not in out
    data["stages"]["plan"]["state"] = "passed"
    cmd_intent.save(path, data)
    for out in again():
        assert "start building" in out and "Build nothing yet" not in out


def test_a_failed_check_in_an_open_loop_names_the_next_gate_never_work_on(
        repo: Path, engine_standins: Any, capsys: pytest.CaptureFixture) -> None:
    """report-b04c212a: the check could not be made, yet the loop's gates still hold building;
    the first call and every rerun name the next gate."""
    from iaso.understand import cmd_clarify

    engine_standins.dispatcher.failing("run", "the model could not be reached")
    _say(repo, "/iaso intent " + WORDS)
    worker.run_once(open_core(repo), SESSION)

    def told() -> list[str]:
        assert _run(repo, "open", "--wait", "--timeout", "5") == 0
        opened = capsys.readouterr().out
        assert cmd_clarify.run("clarify", ["--wait", "--root", str(repo), "--session", SESSION,
                                           "--timeout", "5"]) == 0
        return [opened, capsys.readouterr().out]

    for out in [*told(), *told()]:
        assert "could not be made" in out and "work on" not in out
        assert "Build nothing yet" in out and "iaso intent gate clarify" in out
        assert "needs asking" not in out          # nothing was checked
    (path, data), = cmd_intent.loops(repo, SESSION)
    data["stages"]["clarify"]["state"] = "passed"
    cmd_intent.save(path, data)
    for out in told():
        assert "iaso intent gate plan" in out and "work on" not in out
    data["stages"]["plan"]["state"] = "passed"
    cmd_intent.save(path, data)
    for out in told():
        assert "work on; nothing is held" in out and "Build nothing yet" not in out


def test_an_ordinary_message_beside_an_open_loop_keeps_the_plain_ready_line(
        repo: Path, engine_standins: Any, capsys: pytest.CaptureFixture) -> None:
    """report-26082d0f, SR-193 EX-4: only the loop's own message is handed over."""
    from iaso.understand import cmd_clarify

    engine_standins.dispatcher.script = {"clarify": NO_GAP}
    _say(repo, "/iaso intent " + WORDS)
    worker.run_once(open_core(repo), SESSION)
    assert _run(repo, "open", "--wait", "--timeout", "5") == 0
    _say(repo, "also fix the typo in the README")
    capsys.readouterr()
    assert cmd_clarify.run(
        "clarify", ["--wait", "--root", str(repo), "--session", SESSION, "--timeout", "5"]) == 0
    out = capsys.readouterr().out
    assert "start building" in out and "Build nothing yet" not in out


def test_a_loop_opens_with_its_levels_and_another_message_leaves_them(
        repo: Path, engine_standins: Any) -> None:
    from iaso import levels

    engine_standins.dispatcher.script = {"clarify": NO_GAP}
    digest = _say(repo, "/iaso intent " + WORDS)
    worker.run_once(open_core(repo), SESSION)
    assert _run(repo, "open", "--wait", "--timeout", "5", "--levels", "trial",
                "--models", "claude-opus-5-6") == 0
    path = cmd_intent.loop_path(repo, SESSION, digest)
    assert files.read_json(path)["levels"] == {"preset": "trial", "models": "claude-opus-5-6"}
    assert levels.OPENING == {}
    _say(repo, "also fix the typo in the README")
    assert _run(repo, "open", "--wait", "--timeout", "5", "--levels", "off") == 0
    assert files.read_json(path)["levels"]["preset"] == "trial"
    levels.forget()


def test_the_same_words_retyped_get_a_new_check_and_a_fresh_loop(
        repo: Path, engine_standins: Any) -> None:
    """A retyped /iaso intent is a new request: its check runs under its own job id, so the
    loop starts over instead of carrying the first send's stages."""
    text = "/iaso intent " + WORDS
    engine_standins.dispatcher.script = {"clarify": NO_GAP}
    digest = _say(repo, text)
    worker.run_once(open_core(repo), SESSION)
    assert _run(repo, "open", "--wait", "--timeout", "5") == 0
    path = cmd_intent.loop_path(repo, SESSION, digest)
    files.write_json_atomic(path, {**files.read_json(path), "intent": "INT-001",
                                   "stages": {s: {"state": "passed"} for s in ("clarify", "plan")}
                                   | {"build": {"state": "open"}}})
    first = _jobs(repo)
    log_prompt(repo, text, session=SESSION, at="2999-01-01T00:00:00Z")   # after the loop opened
    hooks.on_prompt(SimpleNamespace(session_id=SESSION), open_core(repo),
                    {"digest": digest, "text": text})
    assert [j for j in _jobs(repo) if j not in first and j.startswith("clarify-")]
    worker.run_once(open_core(repo), SESSION)
    assert _run(repo, "open", "--wait", "--timeout", "5") == 0
    loop = files.read_json(path)
    assert loop["intent"] is None and loop["step"] == "clarify"


def test_a_later_bare_slash_command_does_not_lose_the_loop(repo: Path,
                                                           engine_standins: Any) -> None:
    engine_standins.dispatcher.script = {"clarify": NO_GAP}
    digest = _say(repo, "/iaso:iaso-intent " + WORDS)
    worker.run_once(open_core(repo), SESSION)
    log_prompt(repo, "/reload-plugins", session=SESSION)
    assert _run(repo, "open", "--wait", "--timeout", "5") == 0
    assert cmd_intent.loop_path(repo, SESSION, digest).exists()


def test_ex4_an_ordinary_message_opens_no_loop_and_runs_no_model(repo: Path,
                                                                  engine_standins: Any) -> None:
    _say(repo, "make the status line show the branch name")
    assert _jobs(repo) == [] and not gate.is_closed(repo, SESSION)
    assert _run(repo, "open") == 0
    assert not list((files.session_dir(repo, SESSION) / "intent").glob("*.json"))
    assert engine_standins.dispatcher.ran("clarify") == []


@pytest.mark.sr("SR-222")
def test_sr194_ex1_the_plan_gate_refuses_while_clarify_has_not_passed(
        intent: Path, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    none = _findings(tmp_path)
    assert _run(intent, "gate", "plan", "--intent", "INT-001", "--findings", none) == 1
    assert "the clarify gate has not passed" in capsys.readouterr().err
    assert _loop(intent)["stages"]["plan"] == {"state": "open"}


@pytest.mark.sr("SR-222")
def test_sr194_ex2_a_passed_clarify_gate_lets_the_plan_stage_run_and_records_it(
        intent: Path, tmp_path: Path) -> None:
    high = _findings(tmp_path, "high", "low")
    assert _run(intent, "gate", "clarify", "--intent", "INT-001", "--findings", high) == 1
    assert _loop(intent)["stages"]["clarify"] == {"state": "open"}
    low = _findings(tmp_path, "low")
    assert _run(intent, "gate", "clarify", "--intent", "INT-001", "--findings", low) == 0
    loop = _loop(intent)
    assert loop["intent"] == "INT-001" and loop["stages"]["clarify"]["state"] == "passed"
    assert loop["stages"]["clarify"]["findings"] == 1
    agree_plan(intent, SESSION)
    no_design(intent)
    assert _run(intent, "gate", "plan", "--intent", "INT-001", "--findings", low) == 0
    assert _loop(intent)["stages"]["plan"]["state"] == "passed"
    events = [e.payload for e in open_core(intent).events() if e.kind == "intent-gate"]
    assert [e["stage"] for e in events] == ["clarify", "plan"]
    assert events[0] == {"intent": "INT-001", "digest": DIGEST, "stage": "clarify", "findings": 1}
    assert open_core(intent).status(["SR-040"])["SR-040"].confirmation == "proposed"


@pytest.mark.sr("SR-225")
@pytest.mark.parametrize("reason", [clarify.GATE_REASON_COULDNT, clarify.GATE_REASON_CHECKING])
def test_a_passed_clarify_gate_leaves_a_hold_only_the_owner_or_the_check_opens(
        intent: Path, tmp_path: Path, reason: str) -> None:
    gate.close(intent, SESSION, DIGEST, reason)
    low = _findings(tmp_path, "low")
    assert _run(intent, "gate", "clarify", "--intent", "INT-001", "--findings", low) == 0
    assert gate.is_closed(intent, SESSION) and gate.closed_reason(intent, SESSION) == reason


def test_without_a_session_no_loop_is_claimed(intent: Path, tmp_path: Path,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.stale import SESSION_ENV

    for name in SESSION_ENV:
        monkeypatch.delenv(name, raising=False)
    gate.close(intent, SESSION, DIGEST, clarify.GATE_REASON_CHECKING)
    argv = ["gate", "clarify", "--intent", "INT-001", "--findings", _findings(tmp_path, "low"),
            "--root", str(intent)]
    assert cmd_intent.run("intent", argv) == 1
    assert _loop(intent)["intent"] is None and gate.is_closed(intent, SESSION)


@pytest.mark.sr("SR-253")
def test_sr197_ex2_an_intent_no_requirement_derives_from_is_not_done(
        repo: Path, write_record: Any, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    write_record(repo, int_text(1))
    cmd_intent.open_loop(repo, SESSION, DIGEST)
    low = _findings(tmp_path, "low")
    _run(repo, "gate", "clarify", "--intent", "INT-001", "--findings", low)
    agree_plan(repo, SESSION)
    no_design(repo)
    _run(repo, "gate", "plan", "--intent", "INT-001", "--findings", low)
    assert _run(repo, "done", "--intent", "INT-001") == 1
    assert "no requirement derives from INT-001" in capsys.readouterr().err
    assert _loop(repo)["stages"]["build"] == {"state": "open"}


@pytest.mark.sr("SR-222")
def test_sr194_ex3_done_refuses_while_the_proof_is_not_shown(
        intent: Path, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    assert _run(intent, "done", "--intent", "INT-001") == 1
    assert "the plan gate has not passed" in capsys.readouterr().err
    low = _findings(tmp_path, "low")
    _run(intent, "gate", "clarify", "--intent", "INT-001", "--findings", low)
    agree_plan(intent, SESSION)
    no_design(intent)
    _run(intent, "gate", "plan", "--intent", "INT-001", "--findings", low)
    assert _run(intent, "done", "--intent", "INT-001") == 1
    err = capsys.readouterr().err
    assert "SR-040" in err and "no proof" in err
    assert _loop(intent)["stages"]["build"] == {"state": "open"}


@pytest.mark.sr("SR-341", "SR-222")
def test_sr341_a_post_merge_proof_does_not_keep_the_intent_open(
        intent: Path, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """It can only be shown once the branch has landed, and the loop closes before the landing."""
    low = _findings(tmp_path, "low")
    _run(intent, "gate", "clarify", "--intent", "INT-001", "--findings", low)
    agree_plan(intent, SESSION)
    no_design(intent)
    _run(intent, "gate", "plan", "--intent", "INT-001", "--findings", low)
    proof.set_plan(open_core(intent), "SR-040", "see it once main has it", "command")
    assert _run(intent, "done", "--intent", "INT-001") == 1     # SR-341 EX-3: not agreed
    assert "SR-040" in capsys.readouterr().err
    proof.set_plan(open_core(intent), "SR-040", "see it once main has it", "command", True,
                   post_reason="only main's plugin can show it")
    assert _run(intent, "done", "--intent", "INT-001") == 0
    said = capsys.readouterr().out
    assert "still to show after it: SR-040" in said and "every proof shown" not in said


@pytest.mark.sr("SR-253")
def test_sr197_ex2_a_stated_proof_not_shown_keeps_the_intent_open(
        intent: Path, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    low = _findings(tmp_path, "low")
    _run(intent, "gate", "clarify", "--intent", "INT-001", "--findings", low)
    agree_plan(intent, SESSION)
    no_design(intent)
    _run(intent, "gate", "plan", "--intent", "INT-001", "--findings", low)
    proof.set_plan(open_core(intent), "SR-040", "run the command and see it", "command")
    assert _run(intent, "done", "--intent", "INT-001") == 1
    assert "SR-040" in capsys.readouterr().err
    assert _run(intent, "status") == 0
    assert capsys.readouterr().out.strip() == "INT-001: clarify passed, plan passed, build open"
    (intent / "out.txt").write_text("it worked\n", encoding="utf-8")
    proof.set_evidence(open_core(intent), "SR-040", "out.txt", "the command printed it", True)
    assert _run(intent, "done", "--intent", "INT-001") == 0
    assert not cmd_intent.loop_path(intent, SESSION, DIGEST).exists()   # SR-308: ended loop
    assert len([e for e in open_core(intent).events() if e.kind == "intent-done"]) == 1
    assert _run(intent, "status") == 0
    assert "no intent loop is open" in capsys.readouterr().out


def test_without_a_loop_verb_the_command_captures_an_intent(
        monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.capture import cli as capture_cli

    seen: list[list[str]] = []
    monkeypatch.setattr(capture_cli, "run", lambda command, argv: seen.append(argv) or 0)
    assert cmd_intent.run("intent", ["--quote", "q", "--readback", "r"]) == 0
    assert seen == [["--quote", "q", "--readback", "r"]]


def test_a_superseded_requirement_no_longer_counts_and_its_heir_does(
        intent: Path, write_record: Any, tmp_path: Path,
        capsys: pytest.CaptureFixture) -> None:
    """The owner reversed SR-040 in a second capture (new intent, SR-041 supersedes SR-040):
    the first loop's done check asks for SR-041's proof, not the retired SR-040's."""
    write_record(intent, int_text(2))
    write_record(intent, record_text(41))
    core = open_core(intent)
    core.add_link("SR-041", "derives_from", Target(record="INT-002"))
    core.add_link("SR-041", "supersedes", Target(record="SR-040"))
    assert cmd_intent.requirements_of(open_core(intent), "INT-001") == ["SR-041"]
    low = _findings(tmp_path, "low")
    _run(intent, "gate", "clarify", "--intent", "INT-001", "--findings", low)
    agree_plan(intent, SESSION)
    no_design(intent)
    _run(intent, "gate", "plan", "--intent", "INT-001", "--findings", low)
    capsys.readouterr()
    assert _run(intent, "done", "--intent", "INT-001") == 1
    err = capsys.readouterr().err.split("is not done", 1)[1]
    assert "SR-041" in err and "SR-040" not in err


def test_supersession_is_followed_along_the_whole_chain(
        intent: Path, write_record: Any) -> None:
    write_record(intent, record_text(41))
    write_record(intent, record_text(42))
    core = open_core(intent)
    core.add_link("SR-041", "supersedes", Target(record="SR-040"))
    core.add_link("SR-042", "supersedes", Target(record="SR-041"))
    assert cmd_intent.requirements_of(open_core(intent), "INT-001") == ["SR-042"]


def test_open_on_an_ordinary_message_says_no_loop_not_start_building(
        repo: Path, engine_standins: Any, capsys: pytest.CaptureFixture) -> None:
    """report-b04c212a: a changed mind is an ordinary message; no loop opens, so no "start
    building"."""
    _say(repo, "actually, weekly only")
    assert _run(repo, "open", "--wait", "--timeout", "5") == 0
    out = capsys.readouterr().out
    assert "No intent loop opened" in out and "start building" not in out


def test_open_beside_an_open_loop_says_to_go_on_with_it(
        repo: Path, engine_standins: Any, capsys: pytest.CaptureFixture) -> None:
    """Benchmark dbgf-j: told that no loop opened, the agent built outside the open one."""
    cmd_intent.open_loop(repo, SESSION, "sha256:" + "b" * 64)
    _say(repo, "and use tabs, please")
    assert _run(repo, "open", "--wait", "--timeout", "5") == 0
    out = capsys.readouterr().out
    assert "already open" in out and "clarify step" in out and "No intent loop" not in out


@pytest.mark.parametrize("ident", ["INT-001", "SR-040"])
def test_ex5_a_record_that_contradicts_the_owners_words_holds_the_gate_until_reworded(
        intent: Path, tmp_path: Path, monkeypatch: Any, capsys: Any, ident: str) -> None:
    """report-092e2947: the judge's ruling was one note to the agent and the gate passed."""
    monkeypatch.setattr(log, "worker_token_problem", lambda *a: None)   # a ruling is the worker's
    core = open_core(intent)
    why = "its assumption says promised date; the owner answered two working days"
    core.log_append("events", "verdict", {"id": ident, "hash": core.index()[ident].hash,
                                          "verdict": "contradicts", "contradicts": [why]})
    gate_it = ("gate", "clarify", "--intent", "INT-001", "--findings", _findings(tmp_path, "low"))
    assert _run(intent, *gate_it) == 1
    said = capsys.readouterr().err
    assert ident in said and why in said and "Reword" in said
    path = next((intent / ".iaso").glob(f"*/{ident}.md"))
    path.write_text(path.read_text(encoding="utf-8").replace("statement: ", "statement: now ", 1)
                    if ident == "SR-040" else
                    path.read_text(encoding="utf-8").replace("title: ", "title: now ", 1),
                    encoding="utf-8")
    assert open_core(intent).index()[ident].hash != core.index()[ident].hash
    assert _run(intent, *gate_it) == 0


@pytest.mark.parametrize("tried", [False, True])
def test_a_loop_follows_the_intent_that_replaces_its_own(
        intent: Path, tmp_path: Path, write_record: Any, capsys: Any, tried: bool) -> None:
    """Live, 2026-12-30: the agent captured the intent anew after a refused gate, and the loop
    knew only the old one, so no gate ran again."""
    if tried:
        assert _run(intent, "gate", "clarify", "--intent", "INT-001", "--findings",
                    _findings(tmp_path, "high")) == 1
    write_record(intent, int_text(2))
    write_record(intent, record_text(41))
    core = open_core(intent)
    core.add_link("SR-041", "derives_from", Target(record="INT-002"))
    gate_it = ("gate", "clarify", "--intent", "INT-002", "--findings", _findings(tmp_path, "low"))
    capsys.readouterr()
    if tried:       # nothing says yet that it replaces the first: the way on is named
        assert _run(intent, *gate_it) != 0
        said = capsys.readouterr().err
        assert "INT-001" in said and '"updates"' in said and "supersedes INT-001" in said
    core.add_link("INT-002", "supersedes", Target(record="INT-001"))
    assert _run(intent, *gate_it) == 0
    [(_, data)] = cmd_intent.loops(intent, SESSION)
    assert data["intent"] == "INT-002" and data["stages"]["clarify"]["state"] == "passed"


def test_the_stage_of_a_work_copy_follows_too(tmp_path: Path) -> None:
    from iaso import stages

    (tmp_path / ".git").mkdir()
    stages._file(tmp_path).write_text('{"intent": "INT-001", "stage": "clarify"}', "utf-8")
    stages.rename(tmp_path, "INT-007", "INT-002")
    assert stages.current(tmp_path, "INT-001") == "clarify"
    stages.rename(tmp_path, "INT-001", "INT-002")
    assert stages.current(tmp_path, "INT-002") == "clarify"


@pytest.mark.sr("SR-630")
def test_a_problem_topic_without_an_answer_is_named_by_the_gate(
        intent: Path, tmp_path: Path, write_record: Any, capsys: Any) -> None:
    """A plain check: the model that reads the records found nothing."""
    write_record(intent, int_text(1, problem="problem: {who: shop staff, hurts: it is slow}\n"))
    gate_it = ("gate", "clarify", "--intent", "INT-001", "--findings", _findings(tmp_path, "low"))
    assert _run(intent, *gate_it) == 1
    said = capsys.readouterr().err
    assert "situation they are in" in said and "success look" in said and "stays out" in said
    assert "Who is this for" not in said and "What hurts" not in said
    # an answer the agent did not keep was asked again, all five of them (2027-01-01)
    assert "ask nothing: write their answer" in said and "Ask only those they never" in said
    assert "Ask the owner these" not in said
    core, doc = open_core(intent), said[said.index('"updates": ['):].split("]", 1)[0] + "]"
    capture(core, json.loads("{" + doc.replace("...", "kept") + "}"))
    assert open_core(intent).index()["INT-001"].fields["problem"] == {
        "who": "shop staff", "hurts": "it is slow", "situation": "kept", "success": "kept",
        "out_of_scope": "kept"}
    write_record(intent, int_text(1))
    assert _run(intent, *gate_it) == 0
