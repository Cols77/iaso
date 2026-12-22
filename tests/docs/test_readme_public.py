"""SR-556: the README is an honest public entry point."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.sr("SR-556")

ROOT = Path(__file__).resolve().parents[2]
README = (ROOT / "README.md").read_text("utf-8")

FORBIDDEN = (r"success rates?", r"fewer tokens", r"reduc\w+ (?:your )?(?:tokens|costs?)",
             r"saves? (?:tokens|money)", r"all regressions", r"guarantee[sd]? alignment",
             r"guaranteed", r"superior", r"production[- ]grade", r"production[- ]ready",
             r"best[- ]in[- ]class", r"TypeSafe", r"Choose about")


def test_no_internal_identifiers() -> None:
    assert not re.search(r"\b(?:SR|DEC|INT|FEAT|NC)-\d+", README)


@pytest.mark.parametrize("pattern", FORBIDDEN)
def test_no_forbidden_claim(pattern: str) -> None:
    """EX-3: none of the unsupported claims, in any phrasing listed here."""
    found = re.search(pattern, README, re.IGNORECASE)
    assert not found or re.search(r"\b(?:no|not|never|without|does not|makes no)\b[^.\n]*"
                                  + re.escape(found.group(0)), README, re.IGNORECASE), pattern


def _headings() -> list[str]:
    return [m.group(1).lower() for m in re.finditer(r"^#{1,3} (.+)$", README, re.MULTILINE)]


def test_has_the_sections_a_first_time_visitor_needs() -> None:
    """EX-1: problem, approach, example, quick start, hosts, status."""
    heads = " | ".join(_headings())
    for word in ("problem", "approach", "example", "quick start", "host", "status"):
        assert word in heads, (word, heads)


def test_status_says_early_and_evaluation_is_ongoing() -> None:
    """EX-1, EX-2: honest status; benchmarks are under way, not published."""
    status = README.lower().split("## status", 1)[1]
    assert "early" in status and "alpha" in status
    assert re.search(r"benchmark|comparative", status) and "not yet" in status


def test_quick_start_is_exact() -> None:
    assert "/plugin marketplace add Cols77/iaso" in README
    assert "/plugin install iaso@iaso" in README
    assert "OpenRouter" in README and "Python 3.12" in README and "Git for Windows" in README
    assert "/iaso:iaso" in README


def test_keeps_the_demo_video_and_two_badges() -> None:
    assert "72dcdb47-4542-47cd-a6c4-7774d09fb5f6" in README
    assert len(re.findall(r"img\.shields\.io|badge\.svg", README)) == 2


def test_links_to_the_guides_and_the_diagram() -> None:
    for target in ("docs/README.md", "docs/getting-started.md", "SECURITY.md"):
        assert f"]({target})" in README, target
    assert re.search(r"\]\(docs/assets/[\w-]+\.svg\)|src=\"docs/assets/[\w-]+\.svg\"", README)
    assert any((ROOT / "docs" / "assets").glob("*.svg"))


def test_every_relative_link_resolves() -> None:
    for target in re.findall(r"\]\(([^)\s]+)\)|src=\"([^\"]+)\"", README):
        link = next(t for t in target if t)
        if re.match(r"[a-z]+:|#", link):
            continue
        assert (ROOT / link.split("#")[0]).exists(), link
