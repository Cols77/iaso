"""SR-389: every model call leaves one local record of its token use (never prompt or answer
text), a failed one too; ``iaso debug usage`` totals them. ``claude`` is a stand-in."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from iaso import debug, selfdebug, usage
from iaso.contracts import DispatchError, Job
from iaso.understand.dispatch.claude_code import ClaudeCodeDispatcher

pytestmark = pytest.mark.sr("SR-389")

SCHEMA = {"type": "object", "properties": {}}
SECRET = "the-answer-text"
REPLY = {"structured_output": {"a": SECRET}, "result": SECRET, "total_cost_usd": 0.5,
         "usage": {"input_tokens": 3, "cache_creation_input_tokens": 5,
                   "cache_read_input_tokens": 7, "output_tokens": 11},
         "modelUsage": {"claude-x": {}}}


def _claude(monkeypatch, reply: dict) -> None:
    real = subprocess.run

    def run(command, *a, **kw):
        if command[0] != "claude":
            return real(command, *a, **kw)
        return subprocess.CompletedProcess(command, 0, json.dumps(reply), "")

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr("iaso.hosts.claude_code.claude_binary", lambda *a: "claude")
    monkeypatch.setattr("iaso.understand.dispatch.providers._installed",
                        lambda: ["claude-code"])   # SR-462: with two installed a provider is asked


def _rows(repo: Path) -> list[dict]:
    return [json.loads(x) for x in (repo / ".git" / usage.FILE).read_text("utf-8").splitlines()]


def test_a_job_call_and_a_failed_fixer_stage_are_recorded_and_totalled(
        repo: Path, monkeypatch, capsys) -> None:
    _claude(monkeypatch, REPLY)
    dispatcher = ClaudeCodeDispatcher(model="haiku")
    dispatcher.root = repo
    job = Job(id="j1", kind="judge", session="s")
    dispatcher.run(job, system="sys", user="the-prompt-text", schema=SCHEMA,
                   on_step=lambda s: None)
    _claude(monkeypatch, {**REPLY, "is_error": True})
    with pytest.raises(DispatchError):
        selfdebug.FixerDispatcher()(round=1, worktree=repo, model="sonnet", previous=[],
                                    case={"id": "case-1"})
    first, second = _rows(repo)
    assert (first["kind"], first["model"], first["result"]) == ("judge", "haiku", "ok")
    assert [first[k] for k in usage.TOKENS] == [3, 5, 7, 11] and first["cost_usd"] == 0.5
    assert (second["kind"], second["case"], second["result"], second["output"]) == (
        "selfdebug fixer", "case-1", "run", 11)
    text = (repo / ".git" / usage.FILE).read_text("utf-8")
    assert SECRET not in text and "the-prompt-text" not in text
    assert debug.run("debug", ["usage", "--root", str(repo)]) == 0
    said = capsys.readouterr().out
    assert "judge haiku: 1 calls (0 failed" in said and "all: 2 calls (1 failed" in said
    assert "input 6, cache write 10, cache read 14, output 22, $1.00" in said


def test_a_record_that_cannot_be_written_fails_nothing(tmp_path: Path, repo: Path) -> None:
    usage.record(tmp_path / "nowhere", host="h", kind="k", model="m", seconds=1)
    (repo / ".git" / usage.FILE).mkdir()
    usage.record(repo, host="h", kind="k", model="m", seconds=1, raw="not json")
    with usage.call(repo, "h", "k", "m") as seen:
        seen["raw"] = "[1]"
    assert usage.totals(repo) == []
