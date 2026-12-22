"""INT-180: the shared vocabulary, one agreed meaning per project term (SR-636)."""

from __future__ import annotations

import pytest

from iaso import concepts
from iaso.browser.service import BrowserService

BODY = "```mermaid\nflowchart LR\n    A --> B\n```\n"


def note(root, slug, title, **more):
    concepts.write_note(root, slug, title, f"What {title} means.", BODY, **more)


@pytest.mark.sr("SR-636")
def test_ex1_either_name_leads_to_the_one_note(repo):
    note(repo, "shared-vocabulary", "The shared vocabulary", names=["Ontology"])
    note(repo, "sketch", "Sketch")
    assert concepts.find(repo, "ontology") == "shared-vocabulary"
    assert concepts.find(repo, "Shared vocabulary") == "shared-vocabulary"
    assert concepts.find(repo, "glossary") is None


@pytest.mark.sr("SR-636")
def test_ex2_a_relation_is_named_and_leads_to_the_other_note(repo):
    note(repo, "loop", "The loop")
    note(repo, "sketch", "Sketch", relations={"is part of": ["loop"]})
    room = BrowserService(repo)
    [relation] = room.concept("sketch")["relations"]
    assert relation == {"how": "is part of", "slug": "loop", "title": "The loop"}
    assert room.concept(relation["slug"])["summary"] == "What The loop means."


@pytest.mark.sr("SR-636")
def test_ex3_a_relation_to_a_term_with_no_note_is_named(repo):
    note(repo, "sketch", "Sketch", relations={"uses": ["vocabulary"]})
    assert "note 'sketch' uses 'vocabulary', which has no note" in concepts.check(repo)


@pytest.mark.sr("SR-636")
def test_a_name_two_notes_share_and_an_unknown_relation_are_named(repo):
    note(repo, "judge", "Judge", relations={"likes": ["critic"]})
    note(repo, "critic", "Critic", names=["the judge"])
    problems = concepts.check(repo)
    assert "notes 'critic' and 'judge' are both called 'judge'" in problems
    assert any(p.startswith("note 'judge' has the relation 'likes'") for p in problems)


@pytest.mark.sr("SR-636")
def test_a_note_written_before_names_and_relations_still_reads(repo):
    note(repo, "gate", "Gate")
    old = concepts.read(repo, "gate")
    assert (old["names"], old["relations"]) == ([], {})
    assert "names" not in (concepts.folder(repo) / "gate.md").read_text(encoding="utf-8")
