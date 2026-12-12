# ruff: noqa: F811
"""SR-549 (INT-164): the table test checks the git rows against the installed git hooks and
each Hermes row against the event that really carries its guard."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from test_codex import project  # noqa: F401
from test_host_git_hooks import _hook

from iaso import guards
from iaso.hosts.codex import install as codex
from iaso.hosts.hermes import install as hermes

pytestmark = pytest.mark.sr("SR-549")


@pytest.mark.parametrize("host, install", [("codex", codex.install), ("hermes", hermes.install)])
def test_the_merge_hold_row_is_false_once_the_git_hook_is_gone(
        project: Path, host: str, install) -> None:
    install(project, launcher="path")
    assert guards.false_rows(host, project) == []
    _hook(project, "pre-merge-commit").unlink()
    found = guards.false_rows(host, project)
    assert found and "merge hold" in found[0], found


def test_a_foreign_pre_merge_commit_hook_does_not_carry_the_merge_hold(project: Path) -> None:
    codex.install(project, launcher="path")
    _hook(project, "pre-merge-commit").write_text("#!/bin/sh\necho mine\n", "utf-8")
    assert any("merge hold" in line for line in guards.false_rows("codex", project))


@pytest.mark.parametrize("guard, wrong", [("clarify-gate", "post_tool_call"),
                                          ("judge", "pre_llm_call"),
                                          ("proofs", "pre_tool_call")])
def test_a_hermes_row_naming_an_event_that_does_not_carry_its_guard_is_false(
        project: Path, guard: str, wrong: str) -> None:
    hermes.install(project, launcher="path")
    lying = {**guards.HOST_TABLE["hermes"], guard: guards.GuardRow("hook", wrong)}
    found = guards.false_rows("hermes", project, lying)
    assert found and guards.say(guard) in found[0], found


def test_the_true_hermes_table_stays_true(project: Path) -> None:
    hermes.install(project, launcher="path")
    assert guards.false_rows("hermes", project) == []
    subprocess.run(["git", "status"], cwd=project, check=True, capture_output=True)
