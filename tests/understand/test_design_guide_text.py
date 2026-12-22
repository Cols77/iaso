"""SR-602, SR-603: the rules the loop's agent follows when it writes a design presentation,
checked in the guide it reads (and in the subagents it starts)."""

from __future__ import annotations

from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TEMPLATES = REPO / "src/iaso/hosts/claude_code/templates"
GUIDE = (TEMPLATES / "skills/iaso-intent/references/design-presentation.md").read_text(
    encoding="utf-8")
WRITER = (TEMPLATES / "agents/concept-note-writer.md").read_text(encoding="utf-8")
REVIEWER = (TEMPLATES / "agents/design-brief-reviewer.md").read_text(encoding="utf-8")


@pytest.mark.sr("SR-602")
def test_ex1_the_first_section_names_the_loop_intent_and_stage():
    assert "1. `## Which loop`: the loop, its intent and its stage." in GUIDE


@pytest.mark.sr("SR-602")
def test_ex2_change_at_a_glance_is_a_block_diagram_with_readable_highlights():
    assert "`## Change at a glance`: one mermaid block diagram" in GUIDE
    assert "classDef new fill:#1f3d2b,stroke:#4ade80,stroke-width:2px,color:#ede7df" in GUIDE
    assert "Text only introduces a diagram or adds\nwhat cannot be drawn" in GUIDE
    assert "prose or a table" not in GUIDE


@pytest.mark.sr("SR-602")
def test_ex3_the_level_of_detail_is_the_change_s_own():
    assert "what level of detail the change itself is at" in GUIDE
    assert ("never\nshow code for a component change, never the whole product for a single rule"
            in GUIDE)


@pytest.mark.sr("SR-602")
def test_ex4_other_intents_touched_are_shown_where_it_sits():
    assert "which other intents the change\ntouches" in GUIDE
    assert ("`## Where it sits`: the components it touches and the other intents it touches."
            in GUIDE)


@pytest.mark.sr("SR-602")
def test_ex5_a_single_rule_gets_no_video():
    assert "a single\nrule with no order or timing gets no video" in GUIDE


@pytest.mark.sr("SR-602")
def test_ex8_note_writers_run_in_parallel_then_an_independent_reviewer():
    assert "`concept-note-writer` subagent once per missing note, all in parallel" in GUIDE
    assert "`design-brief-reviewer` subagent for an independent two-pass read" in GUIDE
    assert "model: sonnet" in WRITER and "model: sonnet" in REVIEWER


@pytest.mark.sr("SR-603")
def test_ex1_a_missing_note_is_written_with_a_diagram_first():
    assert "Never list concepts at the end" in GUIDE
    assert "Draw first. One mermaid diagram" in WRITER
    assert "write nothing and report that name" in WRITER  # an existing note is reused (EX-2)
