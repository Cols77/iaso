# ruff: noqa: F811
"""SR-552 (INT-164): the shared git-hook check also covers the pre-push hook."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_codex import project  # noqa: F401
from test_host_git_hooks import _hook, _says_hooks

from iaso.cli import main
from iaso.hosts import common
from iaso.hosts.codex import install as codex

pytestmark = pytest.mark.sr("SR-552")


def test_missing_git_hooks_names_a_removed_pre_push_hook(project: Path) -> None:
    codex.install(project, launcher="path")
    assert common.missing_git_hooks(project) == []
    _hook(project, "pre-push").unlink()
    assert common.missing_git_hooks(project) == ["pre-push"]


def test_status_says_the_git_hooks_are_missing_when_only_pre_push_is_gone(
        project: Path, monkeypatch, capsys) -> None:
    codex.install(project, launcher="path")
    _hook(project, "pre-push").unlink()
    monkeypatch.chdir(project)
    assert main(["hosts", "status", "codex"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert _says_hooks(out, "missing") and any("pre-push" in line for line in out), out


@pytest.mark.sr("SR-539")
def test_an_install_brings_the_pre_commit_hook_and_a_removed_one_is_named(project: Path) -> None:
    codex.install(project, launcher="path")
    _hook(project, "pre-commit").unlink()
    assert common.missing_git_hooks(project) == ["pre-commit"]
