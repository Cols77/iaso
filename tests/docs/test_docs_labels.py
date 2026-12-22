"""SR-559: every document under docs/ is indexed and says what it is."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.sr("SR-559")

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
STATUS = re.compile(r"^(?:> )?\*{0,2}Status:?\*{0,2}:? ?(current|historical|internal|"
                    r"experimental|future)\b", re.IGNORECASE | re.MULTILINE)


def _documents() -> list[Path]:
    return sorted(p for p in DOCS.rglob("*.md") if p != DOCS / "README.md")


def test_the_index_lists_every_document() -> None:
    index = (DOCS / "README.md").read_text("utf-8")
    missing = [p.relative_to(DOCS).as_posix() for p in _documents()
               if p.relative_to(DOCS).as_posix() not in index]
    assert missing == []


def test_every_document_starts_with_a_status_line() -> None:
    bare = [p.relative_to(ROOT).as_posix() for p in _documents()
            if not STATUS.search("\n".join(p.read_text("utf-8").splitlines()[:8]))]
    assert bare == []


def test_the_concept_names_itself_historical() -> None:
    head = "\n".join((DOCS / "concept.md").read_text("utf-8").splitlines()[:8]).lower()
    assert "historical" in head


def test_plugin_readme_has_no_placeholder() -> None:
    assert "<iaso's repository>" not in (ROOT / "plugin" / "README.md").read_text("utf-8")


def test_iaso_folder_explains_itself() -> None:
    text = (ROOT / ".iaso" / "README.md").read_text("utf-8").lower()
    assert "records" in text and "itself" in text
