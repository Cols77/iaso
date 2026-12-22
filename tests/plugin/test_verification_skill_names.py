"""INT-177 SR-626 EX-1: the intent skill adds the verification-plan and probe steps and keeps the
loop's step names: the exploring questions, iaso decide, the evaluator and the guided check."""

from __future__ import annotations

from pathlib import Path

import pytest

SKILL = (Path(__file__).resolve().parents[2] / "src" / "iaso" / "hosts" / "claude_code"
         / "templates" / "skills" / "iaso-intent")


@pytest.mark.sr("SR-626")
def test_ex1_the_skill_keeps_the_step_names_and_adds_the_new_ones() -> None:
    text = " ".join("\n".join(p.read_text(encoding="utf-8") for p in
                              (SKILL / "SKILL.md", *(SKILL / "references").glob("*.md")))
                   .split()).lower()
    for old in ("exploring", "{iaso} decide", "evaluator", "guided check", "labelled assumption"):
        assert old in text, old
    for new in ("verification plan", "probe"):
        assert new in text, new
    assert "{iaso} intent verify" in text
