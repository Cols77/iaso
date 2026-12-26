# ruff: noqa: F811
"""SR-552 (INT-164): every host install checks iaso's git hooks; the hosts status shows them."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from test_codex import project as codex_project  # noqa: F401
from test_hermes import project as hermes_project  # noqa: F401

from iaso.cli import main
from iaso.hosts.codex import install as codex
from iaso.hosts.hermes import install as hermes


def _hook(root: Path, name: str) -> Path:
    out = subprocess.run(["git", "rev-parse", "--git-path", f"hooks/{name}"], cwd=root,
                         capture_output=True, text=True, check=True).stdout.strip()
    return (root / out).resolve()


def _says_hooks(lines: list[str], word: str) -> bool:
    return any("git hook" in line.lower() and word in line.lower() for line in lines)


@pytest.mark.sr("SR-552")
def test_ex1_codex_install_installs_the_git_hooks_or_says_they_are_missing(
        codex_project: Path) -> None:
    assert not _hook(codex_project, "pre-merge-commit").exists()
    report = codex.install(codex_project, launcher="path")
    hook = _hook(codex_project, "pre-merge-commit")
    assert (hook.exists() and "iaso" in hook.read_text("utf-8")) or _says_hooks(
        report.lines, "missing"), report.lines


@pytest.mark.sr("SR-552")
@pytest.mark.parametrize("name", ["pre-merge-commit", "pre-commit"])
def test_ex2_hermes_install_keeps_a_foreign_hook_and_reports_it(
        hermes_project: Path, name: str) -> None:
    foreign = _hook(hermes_project, name)
    foreign.parent.mkdir(parents=True, exist_ok=True)
    foreign.write_text("#!/bin/sh\necho mine\n", "utf-8")
    report = hermes.install(hermes_project, launcher="path")
    assert foreign.read_text("utf-8") == "#!/bin/sh\necho mine\n"
    assert any(f"your own {name} hook was kept" in line for line in report.lines), \
        report.lines


@pytest.mark.sr("SR-552")
def test_ex3_status_says_the_git_hooks_are_missing_after_they_were_removed(
        codex_project: Path, monkeypatch, capsys) -> None:
    codex.install(codex_project, launcher="path")
    monkeypatch.chdir(codex_project)
    for name in ("pre-merge-commit", "post-merge", "post-commit", "prepare-commit-msg",
                 "pre-push", "commit-msg"):
        _hook(codex_project, name).unlink(missing_ok=True)
    assert main(["hosts", "status", "codex"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert _says_hooks(out, "missing"), out


@pytest.mark.sr("SR-552")
def test_the_three_installs_share_one_helper() -> None:
    from iaso.hosts import common

    assert callable(common.adopt_git_hooks)


@pytest.mark.sr("SR-283")
@pytest.mark.parametrize("host, project", [(codex, "codex_project"), (hermes, "hermes_project")])
def test_uninstalling_a_host_leaves_the_git_hooks_for_any_other_agent(
        host, project: str, request: pytest.FixtureRequest) -> None:
    """SR-283 EX-18: git hooks are shared project files; no host's uninstall removes them."""
    root = request.getfixturevalue(project)
    host.install(root, launcher="path")
    hook = _hook(root, "pre-merge-commit")
    assert hook.exists() and "iaso" in hook.read_text("utf-8")
    host.uninstall(root)
    assert hook.exists() and "iaso" in hook.read_text("utf-8")
