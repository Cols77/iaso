"""SR-719: a check of the evaluator that failed or was lost is said once, as the level says: off
says nothing, a warning warns, a stop says what is held (and the loop's own gate holds it)."""

# ruff: noqa: F811 - fixtures imported from the sibling test modules
from __future__ import annotations

import io
import json
import time
from pathlib import Path

import pytest

from iaso import levels
from iaso.api import open_core
from iaso.capture import proof
from iaso.evaluate import cloud, told
from iaso.hosts.claude_code import prompt, session_start
from iaso.understand import cmd_intent
from understand.test_clarification_stage import (  # noqa: F401 - the fixtures of the loop
    SESSION,
    _run,
    intent,
    models,
)

pytestmark = pytest.mark.sr("SR-719")


def _level(text: str) -> None:
    path = levels.machine_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def failed(intent: Path) -> Path:
    (intent / "run.log").write_text("what it saw", encoding="utf-8")
    proof.set_plan(open_core(intent), "SR-040", "run it", "command", evaluator=True)
    proof.record_verdict(open_core(intent), "SR-040", "not verified", "no list came up", "run.log")
    path, data = cmd_intent.loops(intent, SESSION)[-1]
    cmd_intent.save(path, {**data, "intent": "INT-001"})
    return intent


@pytest.mark.parametrize("text, says, holds", [
    ("gate.proof: off\n", "", False),
    ("gate.proof: silent\n", "", False),
    ("gate.proof: warn\n", "only a hint, nothing is stopped", False),
    ("gate.proof: block\n", "the loop is not done until they pass", True)])
def test_a_failed_check_follows_the_level(
        failed: Path, capsys, text: str, says: str, holds: bool) -> None:
    _level(text)
    said = told.line(open_core(failed), SESSION)
    assert (said is None) is (not says)
    if says:
        assert says in said.text and "1 requirement(s) checked by the evaluator and not " \
            "passed: SR-040" in said.text and "?" not in said.text
    capsys.readouterr()
    _run(failed, "done", "--intent", "INT-001")
    err = capsys.readouterr().err
    assert ("SR-040" in err.split("is not done", 1)[-1] and "is not done" in err
            and "proof failed" in err.split("is not done", 1)[-1]) is holds


def test_never_checked_is_not_said_as_failed_and_a_pass_ends_it(failed: Path) -> None:
    proof.record_verdict(open_core(failed), "SR-040", "verified", "the list came up", "run.log")
    assert told.line(open_core(failed), SESSION) is None


def test_main_names_what_landed_and_did_not_pass(failed: Path) -> None:
    line = told.line(open_core(failed), "another session")
    assert "SR-040" in line.text and "a merge that changes them waits" in line.text
    _level("merge.proof: off\n")
    assert told.line(open_core(failed), "another session") is None


def test_it_is_said_once_until_it_changes(failed: Path, monkeypatch) -> None:
    from iaso.paths import state_dir
    from iaso.present.delta import Emitter, seen_path

    def tell() -> list[str]:
        emitter = Emitter(seen_path(state_dir(failed) / "session", SESSION), "prompt", None)
        out = emitter.add([x for x in [told.line(open_core(failed), SESSION)] if x])
        emitter.close()
        return out

    assert len(tell()) == 1 and tell() == []
    monkeypatch.setattr(told, "runs", lambda root: [{"given": {"SR-041": "h"}, "lost": "off"}])
    [line] = tell()
    assert "run for SR-041 was lost, no verdict: start it again" in line and tell() == []


def test_both_hooks_say_it_and_a_second_message_does_not(failed: Path, hook_input) -> None:
    def hook(module, event: str, session: str, **fields: str) -> str:
        out = io.StringIO()
        given = io.StringIO(hook_input(event, session_id=session, **fields))
        assert module.main(stdin=given, stdout=out, root=failed) == 0
        return out.getvalue()

    said = "checked by the evaluator and not passed: SR-040"
    assert said in hook(session_start, "SessionStart", SESSION, source="startup")
    assert said not in hook(prompt, "UserPromptSubmit", SESSION, prompt="go on")
    assert said in hook(prompt, "UserPromptSubmit", "s2", prompt="go on")


def test_a_lost_run_and_one_past_its_time_are_said(intent: Path, monkeypatch) -> None:
    store = cloud._store(intent) / "cloud"
    store.mkdir(parents=True, exist_ok=True)
    job = {"run": time.strftime("%Y%m%dT%H%M%S") + "-ab", "where": "far", "commit": "c",
           "root": str(intent.resolve()), "given": {"SR-040": "h"}, "members": {},
           "evaluations": [{"name": "n", "minutes": 30}]}
    (store / "r.json").write_text(json.dumps(job), encoding="utf-8")
    core = open_core(intent)
    assert told.line(core, SESSION) is None                     # still within its time
    late = told.line(core, SESSION, now=time.time() + 31 * 60)
    assert "past its time: iaso evaluate fetch" in late.text
    monkeypatch.setattr(cloud, "runner", lambda root: "far")
    monkeypatch.setattr(cloud, "_ssh", lambda *a, **k: b"failed\nthe machine went off")
    assert "the machine went off" in " ".join(cloud.fetch(core)[1])
    assert "SR-040 was lost" in told.line(core, SESSION).text
    assert "no evaluator was started" in " ".join(cloud.fetch(core)[1])   # it is not read again
