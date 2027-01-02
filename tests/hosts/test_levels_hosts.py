# ruff: noqa: F811
"""The levels of iaso's checks (``iaso.levels``) on Codex and Hermes: off, warn and block, and a
warning that reaches the agent with the very step it is about."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from hosts_helpers import git
from test_codex import _installed_hook, _link_running_venv
from test_hermes import (  # noqa: F401
    project,
    real_plugin,
    restore_marker,
)
from test_hermes_event_limits import _plugin

from iaso import levels
from iaso.hosts import neutral
from iaso.hosts.claude_code.hookio import Deadline, HookContext
from iaso.hosts.claude_code.stop import queue_notes
from iaso.hosts.codex import install as codex

pytestmark = pytest.mark.sr("SR-706")
LOG = ".iaso/log/x.json"
TWO_FILES = ("*** Begin Patch\n*** Update File: src/calc.py\n@@\n-    return a + b\n"
             "+    return a - b\n*** Update File: {second}\n@@\n-a\n+b\n*** End Patch")


def machine(*lines: str) -> None:
    path = levels.machine_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def journal(root: Path) -> list[dict]:
    path = levels.journal(root)
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()] \
        if path.exists() else []


@pytest.fixture
def on_codex(project: Path) -> Path:
    _link_running_venv(project)
    codex.install(project, launcher="venv")
    return project


def codex_patch(root: Path, text: str) -> dict:
    return _installed_hook(root, "PreToolUse", "apply_patch", {"command": text}).get(
        "hookSpecificOutput", {})


@pytest.fixture
def on_hermes(project: Path, real_plugin):
    git(project, "checkout", "-q", "main")      # ``real_plugin`` leaves it on a branch
    return real_plugin


# both projects are main's checkout, so every write in them meets ``guard.main``


@pytest.mark.parametrize("level", ["block", "warn", "off"])
def test_codex_applies_the_level_and_a_warning_comes_with_the_same_call(
        on_codex: Path, level: str) -> None:
    machine(f"guard.main: {level}")
    shown = codex_patch(on_codex, TWO_FILES.format(second="src/other.py"))
    assert ("permissionDecision" in shown) == (level == "block")
    assert ("guard.main" in shown.get("additionalContext", "")) == (level == "warn")
    rows = [r for r in journal(on_codex) if r.get("check") == "guard.main"]
    assert {(r["host"], r["level"]) for r in rows} == ({("codex", level)} if level != "off"
                                                       else set())


@pytest.mark.parametrize("level", ["block", "warn", "off"])
def test_hermes_applies_the_level_and_a_warning_follows_the_steps_result(
        project: Path, on_hermes, level: str) -> None:
    machine(f"guard.main: {level}")
    step = {"session_id": "h1", "tool_name": "write_file",
            "args": {"path": "src/calc.py", "content": "x = 1\n"}}
    refused = on_hermes.pre_tool_call(**step)
    assert bool(refused) == (level == "block")
    seen = on_hermes.transform_tool_result(**step, result="written")
    if level == "warn":
        assert seen.startswith("written\n") and "guard.main" in seen
        assert {r["host"] for r in journal(project)} == {"hermes"}
    else:
        assert seen is None
    assert on_hermes.transform_tool_result(**step, result="written") is None      # said once


def test_a_hermes_without_the_result_hook_gives_the_hint_with_the_next_prompt(
        project: Path, on_hermes) -> None:
    machine("guard.main: warn")
    on_hermes.pre_tool_call(session_id="h1", tool_name="write_file",
                              args={"path": "src/calc.py", "content": "x = 1\n"})
    out = on_hermes.pre_llm_call(session_id="h1", user_message="go on")
    assert "guard.main" in out["context"]


def test_a_warning_on_one_file_skips_no_other_files_check(
        on_codex: Path, on_hermes) -> None:
    """The second file is refused at every level it can have here; the first file's hint is
    not lost."""
    machine("guard.main: warn")
    text = TWO_FILES.format(second=LOG)
    assert codex_patch(on_codex, text)["permissionDecision"] == "deny"
    (kept,) = on_codex.rglob("agent_notes.json")
    assert "guard.main" in kept.read_text("utf-8")
    refused = on_hermes.pre_tool_call(session_id="h1", tool_name="patch",
                                        args={"mode": "patch", "patch": text})
    assert refused["action"] == "block"


def test_every_file_of_a_hermes_patch_is_guarded(project: Path, real_plugin) -> None:
    """Hermes names the files of a multi-file patch in the patch alone."""
    patch = {"mode": "patch", "patch": TWO_FILES.format(second="src/other.py")}
    assert real_plugin.pre_tool_call(session_id="h1", tool_name="patch", args=patch) is None
    for text in (TWO_FILES.format(second=LOG),
                 f"*** Begin Patch\n***Delete File:{LOG}\n*** End Patch",
                 f"*** Begin Patch\n*** Move File: src/calc.py -> {LOG}\n*** End Patch"):
        refused = real_plugin.pre_tool_call(session_id="h1", tool_name="patch",
                                            args={"mode": "patch", "patch": text})
        assert refused and refused["action"] == "block", text


def test_a_patch_is_read_as_the_edits_it_makes() -> None:
    """With the new text at hand, the check on a record another branch holds works there too."""
    text = ("*** Begin Patch\n*** Update File: a.md\n@@ one\n keep\n-old\n+new\n@@\n-x\n+y\n"
            "*** Add File: b.md\n+first\n+second\n*** Delete File: c.md\n"
            "*** Update File: d.md\n*** Move to: e.md\n*** End Patch\n")
    assert neutral.patch_calls(text) == [
        ("MultiEdit", {"file_path": "a.md", "edits": [
            {"old_string": "keep\nold\n", "new_string": "keep\nnew\n"},
            {"old_string": "x\n", "new_string": "y\n"}]}),
        ("Write", {"file_path": "b.md", "content": "first\nsecond\n"}),
        ("Edit", {"file_path": "c.md"}),
        ("MultiEdit", {"file_path": "d.md", "edits": []}), ("Edit", {"file_path": "e.md"})]


@pytest.mark.parametrize("host", ["codex", "hermes"])
def test_what_a_stop_leaves_for_the_agent_comes_with_the_next_prompt(
        on_codex: Path, real_plugin, host: str) -> None:
    session = "codex-thread" if host == "codex" else "h1"
    queue_notes(HookContext(name="stop", data={}, root=on_codex, session_id=session,
                            deadline=Deadline(1000)), ["iaso: only a hint (turn.x): y"])
    if host == "codex":
        out = _installed_hook(on_codex, "UserPromptSubmit", "", {}, prompt="go on")
        said = out["hookSpecificOutput"]["additionalContext"]
    else:
        said = real_plugin.pre_llm_call(session_id=session, user_message="go on")["context"]
    assert "only a hint (turn.x)" in said


@pytest.mark.parametrize("level", ["block", "warn", "off"])
def test_a_cut_check_on_hermes_bites_as_the_level_says(
        project: Path, tmp_path: Path, monkeypatch, real_plugin, level: str) -> None:
    """iaso does not answer then: the plugin knows the level from the prompt before, and iaso
    counts the cut at the prompt after."""
    machine(f"guard.timeout: {level}")
    argv = list(real_plugin.IASO)
    real_plugin.pre_llm_call(session_id="h1", user_message="start")
    slow = _plugin(project, tmp_path, monkeypatch, 30)
    real_plugin.IASO[:] = slow.IASO
    monkeypatch.setitem(real_plugin.EVENT_LIMITS_S, "pre-tool", 0.3)
    step = {"session_id": "h1", "tool_name": "write_file", "args": {"path": "a", "content": "x"}}
    assert bool(real_plugin.pre_tool_call(**step)) == (level == "block")
    seen = real_plugin.transform_tool_result(**step, result="written")
    assert ("guard.timeout" in (seen or "")) == (level == "warn")
    real_plugin.IASO[:] = argv
    real_plugin.pre_llm_call(session_id="h1", user_message="go on")
    counted = [r["level"] for r in journal(project) if r.get("check") == "guard.timeout"]
    assert counted == ([level] if level != "off" else [])




@pytest.mark.parametrize("asked", ["block", "warn"])
@pytest.mark.parametrize("host", ["codex", "hermes", "cli"])
def test_every_host_tells_the_agent_to_decide_by_itself_where_nothing_asks(
        on_codex: Path, real_plugin, capsys: pytest.CaptureFixture[str], host: str,
        asked: str) -> None:
    """The line Claude Code prints at session start: the hosts share that handler."""
    machine(f"ask.judge: {asked}", "ask.problem: warn")     # opening questions: test_profile
    if host == "codex":
        out = _installed_hook(on_codex, "SessionStart", "", {}, source="startup")
        said = out.get("hookSpecificOutput", {}).get("additionalContext", "")
    elif host == "hermes":      # the brief rides on the first prompt
        out = real_plugin.pre_llm_call(session_id="h1", user_message="start") or {}
        said = out.get("context", "")
    else:
        from iaso.hosts.cli import run_event

        run_event("session-start", {"session_id": "c1", "cwd": str(on_codex)}, host="cli",
                  fmt="text", root=str(on_codex))
        said = capsys.readouterr().out
    assert ("decide yourself" in said) == (asked == "warn")
    # SR-706 EX-14 to EX-16: only a clash with an earlier decision, on which the request doesn't
    # say what counts, is asked about; everything else the agent decides
    assert ("the owner decided earlier can't both hold" in said) == (asked == "warn")
    assert ("ask the owner one question before you build" in said) == (asked == "warn")
    assert ("the request doesn't say which counts" in said) == (asked == "warn")
    assert ("Otherwise ask nothing" in said) == (asked == "warn")
