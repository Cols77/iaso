"""SR-557: the GitHub presence files exist, are usable, and hold no credential."""

from __future__ import annotations

import re
import struct
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.sr("SR-557")

ROOT = Path(__file__).resolve().parents[2]
SECRET = re.compile(r"sk-or-[A-Za-z0-9_-]{20,}|sk-ant-[A-Za-z0-9_-]{20,}|ghp_[A-Za-z0-9]{30,}"
                    r"|github_pat_[A-Za-z0-9_]{30,}|AKIA[0-9A-Z]{16}"
                    r"|-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")


def test_community_files_exist() -> None:
    for name in ("CONTRIBUTING.md", "SECURITY.md", "CHANGELOG.md", "LICENSE"):
        assert (ROOT / name).stat().st_size > 200, name
    text = (ROOT / "CONTRIBUTING.md").read_text("utf-8")
    for word in ("uv sync --group dev", "uv run pytest -n 2", "ruff", ".iaso/"):
        assert word in text, word


def test_changelog_matches_the_real_version_scheme() -> None:
    text = (ROOT / "CHANGELOG.md").read_text("utf-8")
    assert "## [Unreleased]" in text and "0.2.0" not in text.split("## [Unreleased]")[0]
    assert "build number" in text.lower()


def test_issue_templates_ask_what_a_newcomer_can_answer() -> None:
    folder = ROOT / ".github" / "ISSUE_TEMPLATE"
    defect = (folder / "defect.md").read_text("utf-8").lower()
    for field in ("what happened", "what you expected", "iaso version", "host", "os"):
        assert field in defect, field
    assert "question" in (folder / "question.md").read_text("utf-8").lower()
    assert "contact_links" in (folder / "config.yml").read_text("utf-8")


def test_social_preview_is_1280_by_640() -> None:
    data = (ROOT / "docs" / "assets" / "social-preview.png").read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", data[16:24]) == (1280, 640)


def test_gitignore_keeps_secrets_out() -> None:
    lines = set((ROOT / ".gitignore").read_text("utf-8").split())
    assert {".env*", "*.pem", "*.key", "credentials*", ".claude/"} <= lines


def test_no_tracked_file_outside_tests_holds_a_credential() -> None:
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True,
                            check=True).stdout.decode().split("\0")
    hits = []
    for rel in filter(None, listed):
        if rel.startswith("tests/") or not (ROOT / rel).is_file():
            continue
        try:
            text = (ROOT / rel).read_text("utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if SECRET.search(text):
            hits.append(rel)
    assert hits == []
