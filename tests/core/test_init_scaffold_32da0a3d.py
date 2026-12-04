"""report-32da0a3d: what init writes is committed with its ignore file, init warns outside a
git repository, and iaso's own commits name no requirement of iaso's own repository."""

from __future__ import annotations

import subprocess

import pytest

from iaso import log
from iaso.cli import main
from iaso.present import owner_text


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                          check=True).stdout


@pytest.fixture
def bare(tmp_path, monkeypatch):
    """A git repository with no commit and no iaso folder, as a fresh process sees it."""
    monkeypatch.delenv("IASO_AGENT_SESSION", raising=False)
    monkeypatch.setattr(log, "_WRITTEN", {})
    monkeypatch.setattr(log, "_RECORDS", {})
    root = tmp_path / "new"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "Test")
    return root


SCAFFOLD = {".iaso/.gitignore", ".iaso/.gitattributes", ".iaso/config.yaml", ".iaso/claims.yaml"}


@pytest.mark.parametrize("first_commit", [False, True])
def test_init_commits_its_scaffold(bare, first_commit, capsys):
    if first_commit:
        (bare / "code.txt").write_text("one\n")
        git(bare, "add", "-A")
        git(bare, "commit", "-q", "-m", "start")
    (bare / "mine.txt").write_text("not iaso's\n")

    assert main(["init", "--root", str(bare)]) == 0

    assert SCAFFOLD <= set(git(bare, "ls-files").split())
    assert "mine.txt" not in git(bare, "ls-files").split()
    # a branch made now carries the ignore file, so local state stays out of `git add -A`
    git(bare, "checkout", "-q", "-b", "work")
    (bare / ".iaso" / "cache").mkdir(exist_ok=True)
    (bare / ".iaso" / "cache" / "log-events.json").write_text("{}")
    git(bare, "add", "-A")
    assert not [p for p in git(bare, "diff", "--cached", "--name-only").split()
                if p.startswith(".iaso/cache/")]


def test_records_commit_names_no_requirement_of_iasos_own(bare, capsys):
    """Issue 017: the record written was SR-001, the commit said ``SR: SR-329``."""
    assert main(["init", "--root", str(bare)]) == 0
    assert git(bare, "log", "-1", "--format=%s").strip() == log.RECORDS_SUBJECT
    assert "SR-" not in git(bare, "log", "-1", "--format=%B")
    record = bare / ".iaso" / "requirements" / "SR-001.md"
    log.note_write(bare, record)
    record.write_text("a record\n")
    assert log.commit_written() == []
    assert ".iaso/requirements/SR-001.md" in git(bare, "show", "--name-only", "--format=",
                                                 "HEAD").split()
    assert "SR-329" not in git(bare, "log", "-1", "--format=%B")
    assert "SR-329" not in owner_text.PREMERGE_OUTSIDE


def test_init_leaves_an_edited_scaffold_file_uncommitted(bare, capsys):
    assert main(["init", "--root", str(bare)]) == 0
    config = bare / ".iaso" / "config.yaml"
    config.write_text(config.read_text() + "# mine\n")
    before = git(bare, "rev-parse", "HEAD")
    assert main(["init", "--root", str(bare)]) == 0
    assert git(bare, "rev-parse", "HEAD") == before
    assert git(bare, "diff", "--name-only", "HEAD").split() == [".iaso/config.yaml"]


def test_init_outside_git_warns(tmp_path, capsys):
    root = tmp_path / "plain"
    root.mkdir()
    assert main(["init", "--root", str(root)]) == 0
    assert "not a git repository" in capsys.readouterr().out
