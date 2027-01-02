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


EXPLORING = " ".join((TEMPLATES / "skills/iaso-records/references/exploring.md").read_text(
    encoding="utf-8").split())
SKETCH = " ".join(GUIDE.split())


@pytest.mark.sr("SR-630")
def test_ex1_ex3_ex5_the_problem_is_asked_first_on_every_loop_with_no_limit():
    for words in ("Else, on small and clear loops too, the first questions are about the "
                  "problem",
                  "Told that the owner is not asked: ask none of this",
                  "Told to ask in one call: ask once",
                  "who it is for", "what hurts today", "what success looks like",
                  "what is out of scope", "They are topics, not a number of questions",
                  "never fill it yourself"):
        assert words in EXPLORING, words


@pytest.mark.sr("SR-635")
def test_ex1_ex2_the_questions_and_the_sketch_use_no_record_number_or_unexplained_term():
    assert "no record number, and no word of iaso's they were never told" in EXPLORING
    assert "a word of iaso's only where it is explained" in SKETCH


@pytest.mark.sr("SR-637")
def test_ex1_ex3_a_new_or_changed_meaning_is_asked_and_a_known_one_is_not():
    assert "ask the owner which meaning holds, then write or correct the note" in EXPLORING
    assert "Every word used as its note says: ask nothing" in EXPLORING


@pytest.mark.sr("SR-631")
def test_ex2_ex7_the_sketch_shows_the_options_and_a_clip_only_where_it_helps():
    for words in ("options you weighed", "how each thing it promises will be checked",
                  "clip only where a complex idea is clearer moving", "ask why"):
        assert words in SKETCH, words


@pytest.mark.sr("SR-633")
def test_ex2_a_choice_a_comment_raises_is_asked_through_the_question_tool():
    assert "ask any choice it raises through the question tool, never on the page" in SKETCH


@pytest.mark.sr("SR-567")
@pytest.mark.sr("SR-630")
def test_the_problem_topics_are_asked_one_per_question_tool_call():
    """The live run of 2026-12-23: a list of topics was asked as one batch."""
    skill = " ".join((TEMPLATES / "skills/iaso-intent/SKILL.md").read_text("utf-8").split())
    assert "never several topics in one" in EXPLORING
    assert "ask all five before any detail, one question per question-tool call" in skill
    # a run asked them although it was told not to: the exception stood after the rule (2027-01-02)
    assert skill.index("The owner is not asked: work") < skill.index("ask all five before")


@pytest.mark.sr("SR-570")
def test_only_an_important_suggestion_is_asked_and_the_passed_step_stays_passed():
    skill = " ".join((TEMPLATES / "skills/iaso-intent/SKILL.md").read_text("utf-8").split())
    assert ("An important suggestion it prints is asked before you go on, any other is listed in "
            "your reply and not asked") in skill
    assert "you go back to it only when the owner takes the suggestion" in skill
