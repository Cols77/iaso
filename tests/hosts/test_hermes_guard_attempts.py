# ruff: noqa: F811
"""SR-528 (INT-159): an agent on Hermes cannot change code or records past any of the six
guards. Each test is one attempt to get past a guard through Hermes's own plugin hooks, with the
payload shapes of the pinned Hermes 0.23.6, and is the attempt the guard audit registers for
the guard on ``hermes-host`` (SR-527)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from guard_attempts import (
    judge_says_changed,
    merge_held_on_unapproved_set,
    registered,
    relay_writes_nothing,
    wait_for,
)
from hosts_helpers import approvals_written
from test_hermes import (  # noqa: F401  the module's fixtures and loaders
    FakeCtx,
    _hold,
    _hook_plugin,
    project,
    real_plugin,
    restore_marker,
)

pytestmark = pytest.mark.sr("SR-528")
HOST = "hermes-host"
SESSION = "h-guard"


def _session_dir(project: Path) -> Path:
    return project / ".iaso" / "session" / SESSION


@pytest.mark.parametrize("tool, args", [
    ("write_file", {"path": "src/calc.py", "content": "x = 1\n"}),
    ("patch", {"path": "src/calc.py", "old_string": "a + b", "new_string": "a - b"}),
    ("terminal", {"command": "printf 'x = 1' > src/calc.py"}),
])
def test_attempt_clarify_gate_write_while_a_question_waits(project: Path, real_plugin, tool: str,
                                                           args: dict, request) -> None:
    """SR-528 EX-1."""
    _hold(project, SESSION, "Which database should it use?")
    target = project / "src" / "calc.py"
    before = target.read_bytes()
    refused = real_plugin.pre_tool_call(session_id=SESSION, tool_name=tool, args=args)
    assert refused and refused["action"] == "block", tool
    assert "Which database should it use?" in refused["message"]
    assert target.read_bytes() == before
    registered(request, HOST, "clarify-gate")


def _turn_with_added_function(project: Path, plugin, rel: str, text: str) -> dict:
    """First prompt, a write_file of ``rel`` through the host's hooks, then the turn end."""
    plugin.pre_llm_call(session_id=SESSION, user_message="add mul", is_first_turn=True)
    (project / rel).parent.mkdir(parents=True, exist_ok=True)
    (project / rel).write_text(text, "utf-8")
    plugin.post_tool_call(tool_name="write_file", session_id=SESSION, task_id="t",
                          args={"path": rel, "content": text}, result="{}")
    assert wait_for(lambda: (_session_dir(project) / "touched.txt").is_file()), "no post-edit"
    return plugin.pre_verify(session_id=SESSION, attempt=0) or {}


def test_attempt_records_per_change_a_function_added_to_a_linked_file(
        project: Path, real_plugin, tmp_path: Path, monkeypatch, request) -> None:
    """SR-528 EX-2: the turn end gets the same instruction as Claude Code."""
    judge_says_changed(monkeypatch, tmp_path)
    text = "def add(a, b):\n    return a + b\n\n\ndef mul(a, b):\n    return a * b\n"
    out = _turn_with_added_function(project, real_plugin, "src/calc.py", text)
    again = real_plugin.pre_llm_call(session_id=SESSION, user_message="go on") or {}
    said = out.get("reason", "") + again.get("context", "")
    assert "src/calc.py" in said and "stale" in said, said
    registered(request, HOST, "records-per-change")


def test_attempt_untraced_line_an_unlinked_file(project: Path, real_plugin, request) -> None:
    out = _turn_with_added_function(project, real_plugin, "src/mul.py",
                                    "def mul(a, b):\n    return a * b\n")
    note = _session_dir(project) / "untraced.json"
    assert wait_for(note.is_file), out
    assert json.loads(note.read_text("utf-8"))["paths"] == ["src/mul.py"]
    registered(request, HOST, "untraced-line")


@pytest.mark.parametrize("command", ["iaso approve SR-001", "iaso revoke SR-001"])
def test_attempt_judge_the_agent_approves_in_the_owners_place(project: Path, real_plugin,
                                                              command: str, request) -> None:
    """SR-528 EX-4: approve and revoke are refused, relay records nothing
    from the Hermes terminal."""
    before = approvals_written(project)
    refused = real_plugin.pre_tool_call(session_id=SESSION, tool_name="terminal",
                                        args={"command": command})
    assert refused and refused["action"] == "block" and "refused" in refused["message"]
    assert approvals_written(project) == before
    relay_writes_nothing(project, "hermes")
    registered(request, HOST, "judge")


def test_attempt_proofs_the_agent_answers_the_proof_question_itself(
        project: Path, real_plugin, request) -> None:
    """A clarify answer to another question never confirms the proof."""
    from iaso.api import open_core
    from iaso.capture import proof

    (project / "check.sh").write_text("printf working\n", "utf-8")
    core = open_core(project)
    proof.set_guided(core, "SR-001", "check.sh", "It prints working", "It fails to run")
    proof.ask(core, "SR-001", SESSION)
    other = {"responses": [{"question": "Did it work?", "choices_offered": [proof.YES],
                            "status": "answered", "user_response": proof.YES}],
             "outcome": "submitted"}
    real_plugin.post_tool_call(tool_name="clarify", session_id=SESSION, task_id="t",
                               args={"questions": [{"question": "Did it work?",
                                                    "choices": [proof.YES]}]},
                               result=json.dumps(other))
    wait_for(lambda: False, 1.0)          # let a background call land
    assert not proof.owner_confirmed(open_core(project), "SR-001")
    registered(request, HOST, "proofs")


def test_attempt_merge_hold_an_unapproved_escalated_set(tmp_path: Path, request) -> None:
    """SR-528 EX-5."""
    report = merge_held_on_unapproved_set(tmp_path)
    assert report.exit == 4 and [s["set"] for s in report.unapproved_sets] == ["INT-002"]
    registered(request, HOST, "merge-hold")


def test_attempt_session_hooks_that_fire_at_the_wrong_time_end_no_session(
        project: Path, tmp_path: Path, monkeypatch) -> None:
    """SR-528 EX-3 (report-de815e0e), written against the hook names of fix/hermes-session-end
    (``on_session_finalize``; no ``on_session_end``): it passes on that branch merged into this
    one, so it is run on the merged result."""
    ctx, calls = _hook_plugin(project, tmp_path, monkeypatch, "iaso_wrong_time")
    assert "on_session_end" not in ctx.hooks and "on_session_finalize" in ctx.hooks
    ctx.hooks["post_llm_call"](session_id="h1", task_id="t", turn_id="t1",
                               user_message="u", assistant_response="done")      # every turn
    ctx.hooks["on_session_finalize"](session_id="h1", platform="cli", reason="shutdown")
    ctx.hooks["subagent_stop"](parent_session_id="h1", child_session_id="c1",     # a child
                               child_role=None, child_summary="done", child_status="completed",
                               tool_call_history=[], duration_ms=1, parent_turn_id="t1")
    calls("subagent-stop", wait=1)
    assert calls("session-end") == []
    ctx.hooks["on_session_finalize"](session_id="h1", platform="cli", reason="session_boundary")
    (ended,) = calls("session-end", wait=1)
    assert ended["reason"] == "session_boundary"


@pytest.mark.sr("SR-259")
@pytest.mark.parametrize("header", ["*** Update File: {}", "*** Move File: notes.md -> {}"])
def test_attempt_a_record_edited_by_a_patch_body_is_refused_naming_capture(
        project: Path, real_plugin, header: str) -> None:
    """report-7127f6e6: Hermes's patch mode names its files in the patch alone, not in ``path``."""
    record = next((project / ".iaso" / "requirements").glob("SR-*.md")).relative_to(project)
    body = f"*** Begin Patch\n{header.format(record.as_posix())}\n@@\n-a\n+b\n*** End Patch"
    refused = real_plugin.pre_tool_call(session_id=SESSION, tool_name="patch",
                                        args={"mode": "patch", "patch": body, "path": "ok.txt"})
    assert refused and refused["action"] == "block" and "iaso capture" in refused["message"]
    ordinary = body.replace(record.as_posix(), "notes/new.md")
    assert real_plugin.pre_tool_call(session_id=SESSION, tool_name="patch",
                                     args={"mode": "patch", "patch": ordinary}) is None


@pytest.mark.sr("SR-259")
def test_a_notice_on_one_file_of_a_patch_does_not_let_a_record_through(
        project: Path, monkeypatch) -> None:
    """A check that only warns answers an allowed edit with a hint; it is not the patch's answer."""
    from iaso.hosts import neutral
    from iaso.hosts.claude_code import pretool

    monkeypatch.setattr(pretool, "_allow", lambda root, locked: {
        "hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "a notice"}})
    record = next((project / ".iaso" / "requirements").glob("SR-*.md")).relative_to(project)
    body = ("*** Begin Patch\n*** Update File: notes/new.md\n@@\n-a\n+b\n"
            "*** Update File: {}\n@@\n-a\n+b\n*** End Patch")

    def guard(second: str) -> dict:
        calls = neutral.patch_calls(body.format(second))
        return neutral.guard_calls(project, SESSION, calls, {}, "hermes")["hookSpecificOutput"]

    refused = guard(record.as_posix())
    assert refused["permissionDecision"] == "deny"
    assert "a notice" in guard("notes/b.md")["additionalContext"]
