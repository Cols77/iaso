# ruff: noqa: F811
"""SR-549, SR-550 (INT-164): one guard table per host, checked against the host's real
installed hooks and instructions, and read by ``iaso hosts status``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_codex import project  # noqa: F401  the module's fixture

from iaso import guards
from iaso.cli import main
from iaso.hosts.codex import install as codex

HOSTS = ("claude-code", "codex", "hermes")
KINDS = ("hook", "instruction", "absent")


def _table(host: str):
    return guards.HOST_TABLE[host]


@pytest.mark.sr("SR-549")
@pytest.mark.parametrize("host", HOSTS)
def test_every_host_has_a_row_for_each_guard_with_its_carrier(host: str) -> None:
    """SR-549 EX-3: each row says hook, instruction or absent and names what carries it."""
    rows = _table(host)
    assert set(guards.NORMAL_GUARDS) | {"per-edit-check"} <= set(rows)
    for guard, row in rows.items():
        assert row.kind in KINDS, (host, guard)
        assert row.carrier.strip(), (host, guard)


@pytest.mark.sr("SR-549")
def test_codex_per_edit_check_is_marked_absent() -> None:
    assert _table("codex")["per-edit-check"].kind == "absent"


@pytest.mark.sr("SR-549")
def test_every_row_is_true_against_the_installed_hooks_and_instructions(project: Path) -> None:
    """The table test itself: no row of codex is false once Codex is installed."""
    codex.install(project, launcher="path")
    assert guards.false_rows("codex", project) == []


@pytest.mark.sr("SR-549")
def test_ex1_a_hook_row_for_a_hook_codex_does_not_install_fails(project: Path) -> None:
    codex.install(project, launcher="path")
    lying = {**_table("codex"), "per-edit-check": guards.GuardRow("hook", "PostToolUse")}
    found = guards.false_rows("codex", project, lying)
    assert found and "codex" in found[0] and "per edit check" in found[0], found


@pytest.mark.sr("SR-549")
def test_ex2_an_absent_row_fails_once_the_host_gains_the_hook(project: Path) -> None:
    codex.install(project, launcher="path")
    hooks = project / ".codex" / "hooks.json"
    data = json.loads(hooks.read_text("utf-8"))
    data["hooks"].setdefault("PostToolUse", []).append(
        {"matcher": "^apply_patch$", "hooks": [{"type": "command",
                                                "command": "iaso hook edit-check --host codex"}]})
    hooks.write_text(json.dumps(data), "utf-8")
    absent = {**_table("codex"), "per-edit-check": guards.GuardRow("absent", "PostToolUse")}
    found = guards.false_rows("codex", project, absent)
    assert found and "per edit check" in found[0], found


@pytest.mark.sr("SR-549")
def test_an_instruction_row_whose_text_is_not_given_fails(project: Path) -> None:
    codex.install(project, launcher="path")
    lying = {**_table("codex"), "judge": guards.GuardRow("instruction",
                                                         "text that no file of the host holds")}
    found = guards.false_rows("codex", project, lying)
    assert found and "judge" in found[0], found


@pytest.mark.sr("SR-550")
def test_ex1_status_says_codex_has_no_per_edit_check(project: Path, monkeypatch, capsys) -> None:
    codex.install(project, launcher="path")
    monkeypatch.chdir(project)
    assert main(["hosts", "status", "codex"]) == 0
    out = capsys.readouterr().out
    assert "per edit check" in out and "absent" in out, out


@pytest.mark.sr("SR-550")
def test_ex2_status_says_an_instruction_guard_is_not_a_hook(project: Path, monkeypatch,
                                                            capsys) -> None:
    rows = {**_table("hermes"), "proofs": guards.GuardRow("instruction", "AGENTS.md block")}
    monkeypatch.setitem(guards.HOST_TABLE, "hermes", rows)   # the status reads the same table
    monkeypatch.chdir(project)
    assert main(["hosts", "status", "hermes"]) == 0
    out = capsys.readouterr().out
    assert "proofs" in out and "instruction, not a hook" in out, out


@pytest.mark.sr("SR-550")
def test_ex3_status_says_nothing_is_lacking_for_a_host_that_lacks_nothing(
        project: Path, monkeypatch, capsys) -> None:
    rows = {g: guards.GuardRow("hook", "Stop") for g in _table("codex")}
    monkeypatch.setitem(guards.HOST_TABLE, "codex", rows)
    monkeypatch.chdir(project)
    assert main(["hosts", "status", "codex"]) == 0
    assert "nothing is lacking" in capsys.readouterr().out


@pytest.mark.sr("SR-550")
def test_status_names_claude_code_too(project: Path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(project)
    assert main(["hosts", "status", "claude-code"]) == 0
    assert "claude-code" in capsys.readouterr().out
