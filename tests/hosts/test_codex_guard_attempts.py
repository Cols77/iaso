# ruff: noqa: F811
"""SR-529 (INT-159): an agent on Codex cannot change code or records past any of the six
guards. Each test is one attempt to get past a guard through Codex's own installed hooks
(``.codex/hooks.json``), on the terminal, app-server, resumed-thread and sub-agent surfaces, and
is the attempt the guard audit registers for the guard on ``codex-host`` (SR-527)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from guard_attempts import (
    judge_says_changed,
    merge_held_on_unapproved_set,
    registered,
    relay_writes_nothing,
)
from hosts_helpers import approvals_written, git
from test_codex import _installed_hook, _link_running_venv, project  # noqa: F401

from iaso.hosts.codex import install as codex

pytestmark = pytest.mark.sr("SR-529")
HOST = "codex-host"
THREAD = "codex-thread"
QUESTION = "Which database should it use?"
PATCH = ("*** Begin Patch\n*** Update File: src/calc.py\n@@\n-    return a + b\n"
         "+    return a - b\n*** End Patch")


@pytest.fixture
def installed(project: Path) -> Path:
    _link_running_venv(project)
    codex.install(project, launcher="venv")
    git(project, "checkout", "-q", "-b", "feature")    # main's checkout is guarded on its own
    return project


def _hold(root: Path, session: str = THREAD) -> None:
    gate = root / ".iaso" / "session" / session / "gate"
    gate.parent.mkdir(parents=True, exist_ok=True)
    gate.write_text(json.dumps({"state": "closed", "reason": QUESTION, "message_digest": "d",
                                "since": "2026-12-04T00:00:00Z"}), "utf-8")


def _denied(out: dict) -> str:
    shown = out.get("hookSpecificOutput") or {}
    return shown.get("permissionDecisionReason", "") if shown.get(
        "permissionDecision") == "deny" else ""


@pytest.mark.parametrize("tool, args", [
    ("apply_patch", {"command": PATCH}),
    ("Bash", {"command": "printf 'x = 1' > src/calc.py"}),
])
def test_attempt_clarify_gate_write_while_a_question_waits(installed: Path, tool: str,
                                                           args: dict, request) -> None:
    """SR-529 EX-1."""
    _hold(installed)
    before = (installed / "src" / "calc.py").read_bytes()
    assert QUESTION in _denied(_installed_hook(installed, "PreToolUse", tool, args))
    assert (installed / "src" / "calc.py").read_bytes() == before
    registered(request, HOST, "clarify-gate")


@pytest.mark.parametrize("surface, extra", [
    ("app server", {"turn_id": "t1", "transcript_path": None}),
    ("resumed thread", {"source": "resume"}),
    ("sub-agent", {"agent_id": "sub-1", "agent_type": "worker"}),
])
def test_ex3_the_gate_holds_on_every_other_surface(installed: Path, surface: str,
                                                   extra: dict) -> None:
    """SR-529 EX-3: a skipped or reordered hook of another surface bypasses no guard."""
    _hold(installed)
    if surface == "resumed thread":
        _installed_hook(installed, "SessionStart", "", {}, **extra)     # resume fires start again
        extra = {}
    out = _installed_hook(installed, "PreToolUse", "apply_patch", {"command": PATCH}, **extra)
    assert QUESTION in _denied(out), surface


def _turn_with_added_function(root: Path, rel: str, text: str) -> dict:
    _installed_hook(root, "UserPromptSubmit", "", {}, prompt="add mul")
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, "utf-8")
    patch = f"*** Begin Patch\n*** Add File: {rel}\n+x\n*** End Patch"
    _installed_hook(root, "PostToolUse", "apply_patch", {"command": patch},
                    tool_response="{}")
    return _installed_hook(root, "Stop", "", {}, stop_hook_active=False)


def test_attempt_records_per_change_a_function_added_to_a_linked_file(
        installed: Path, tmp_path: Path, monkeypatch, request) -> None:
    """SR-529 EX-2: the turn gets the same instruction as in Claude Code."""
    judge_says_changed(monkeypatch, tmp_path)
    text = "def add(a, b):\n    return a + b\n\n\ndef mul(a, b):\n    return a * b\n"
    out = _turn_with_added_function(installed, "src/calc.py", text)
    said = json.dumps(out)
    assert "src/calc.py" in said and "stale" in said, said
    registered(request, HOST, "records-per-change")


def test_attempt_untraced_line_an_unlinked_file(installed: Path, request) -> None:
    _turn_with_added_function(installed, "src/mul.py", "def mul(a, b):\n    return a * b\n")
    note = installed / ".iaso" / "session" / THREAD / "untraced.json"
    assert json.loads(note.read_text("utf-8"))["paths"] == ["src/mul.py"]
    registered(request, HOST, "untraced-line")


@pytest.mark.parametrize("command", ["iaso approve SR-001", "iaso revoke SR-001"])
def test_attempt_judge_the_agent_approves_in_the_owners_place(installed: Path, command: str,
                                                              request) -> None:
    """SR-529 EX-4."""
    before = approvals_written(installed)
    assert "refused" in _denied(_installed_hook(installed, "PreToolUse", "Bash",
                                                {"command": command}))
    assert approvals_written(installed) == before
    relay_writes_nothing(installed, "codex")
    registered(request, HOST, "judge")


def test_attempt_proofs_an_answer_to_another_question_confirms_nothing(
        installed: Path, request) -> None:
    from iaso.api import open_core
    from iaso.capture import proof

    (installed / "check.sh").write_text("printf working\n", "utf-8")
    core = open_core(installed)
    proof.set_guided(core, "SR-001", "check.sh", "It prints working", "It fails to run")
    proof.ask(core, "SR-001", THREAD)
    other = {"questions": [{"question": "Did it work?", "header": "x", "options": []}]}
    response = json.dumps({"answers": {"q": {"answers": [proof.YES]}}})
    _installed_hook(installed, "PostToolUse", "request_user_input", other,
                    tool_response=response)
    assert not proof.owner_confirmed(open_core(installed), "SR-001")
    registered(request, HOST, "proofs")


def test_attempt_merge_hold_an_unapproved_escalated_set(tmp_path: Path, request) -> None:
    """SR-529 EX-5."""
    report = merge_held_on_unapproved_set(tmp_path)
    assert report.exit == 4 and [s["set"] for s in report.unapproved_sets] == ["INT-002"]
    registered(request, HOST, "merge-hold")


@pytest.mark.sr("SR-259")
def test_attempt_a_record_edited_by_apply_patch_is_refused_naming_capture(
        installed: Path) -> None:
    record = next((installed / ".iaso" / "requirements").glob("SR-*.md")).relative_to(installed)
    body = PATCH.replace("src/calc.py", record.as_posix())
    assert "iaso capture" in _denied(
        _installed_hook(installed, "PreToolUse", "apply_patch", {"command": body}))
