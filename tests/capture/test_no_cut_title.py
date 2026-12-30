"""SR-605 EX-1: a title over the limit is refused with a request for a shorter complete title."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
from capture_helpers import log_prompt
from test_capture import DOC, PROMPT, calc, capture  # noqa: F401

from iaso.api import open_core

pytestmark = pytest.mark.sr("SR-605")


def test_ex1_a_90_character_title_is_refused_not_cut(calc: Path, capsys) -> None:  # noqa: F811
    doc = copy.deepcopy(DOC)
    doc["requirements"][0]["title"] = "multiply returns the product of two whole numbers and " * 2
    assert 85 < len(doc["requirements"][0]["title"]) < 120
    digest = log_prompt(calc, PROMPT)
    assert capture(calc, doc, "--prompt", digest[:20]) == 2
    assert "shorter" in capsys.readouterr().err
    assert not any(r.title.endswith(("...", "…")) for r in open_core(calc).index().values())
