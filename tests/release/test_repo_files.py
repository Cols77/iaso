"""SR-456 EX-1..3 (P3): the repository says plainly what leaves the machine and carries the
community files."""

from __future__ import annotations

import re

import pytest

from .conftest_helpers import REPO

pytestmark = pytest.mark.sr("SR-456")

_NETWORK = re.compile(r"urlopen\(|http\.client|requests\.(get|post)|httpx\.|aiohttp\.")


def _security() -> str:
    return (REPO / "SECURITY.md").read_text(encoding="utf-8")


def test_security_names_what_leaves_the_machine() -> None:
    text = _security()
    assert "claude -p" in text
    assert "OPENROUTER_API_KEY" in text and "With no key configured, it sends no request" in text
    assert "OpenRouter" in text
    assert "HeyGen Decision Turbo" in text and "Perplexity Decider" in text
    assert "telemetry" in text.lower() and re.search(r"no telemetry|sends no telemetry", text, re.I)
    assert "Background fixer through Codex" in text
    assert "defect's id, kind, target and detail" in text
    assert "referenced record text" in text and "isolated fix worktree" in text
    for workflow in ("intent-build", "debug-cases", "land"):
        assert f"plugin/workflows/{workflow}.js" in text
    assert "plan summaries" in text and "notes provided by the main session" in text


def test_every_outgoing_call_in_the_code_is_one_security_md_names() -> None:
    text = _security()
    found = sorted(p.relative_to(REPO).as_posix() for p in (REPO / "src").rglob("*.py")
                   if _NETWORK.search(p.read_text(encoding="utf-8")))
    assert found, "the search finds no outgoing call: the pattern is wrong"
    for path in found:
        assert path in text, f"{path} makes a network call SECURITY.md does not name"


def test_the_root_carries_changelog_contributing_and_issue_templates() -> None:
    changelog = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    assert re.search(r"^#+\s*\[?v?0\.2\.0\]?", changelog, re.M)
    assert "planned" in changelog.lower()
    assert (REPO / "CONTRIBUTING.md").is_file()
    templates = [p.name for p in (REPO / ".github" / "ISSUE_TEMPLATE").glob("*.md")] + \
                [p.name for p in (REPO / ".github" / "ISSUE_TEMPLATE").glob("*.yml")]
    assert len(templates) >= 2
    joined = " ".join(templates).lower()
    assert re.search(r"defect|bug", joined) and re.search(r"question", joined)
