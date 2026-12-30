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
def test_a_note_written_by_hand_with_a_colon_in_its_meaning_still_reads(repo):
    path = concepts.folder(repo) / "ontology.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("---\ntitle: ontology\nsummary: Where tags are kept: with each article.\n"
                    "explains: [INT-002, SR-003]\nnames:\n- tag store\n---\nThe body.\n",
                    encoding="utf-8")
    note = concepts.read(repo, "ontology")
    assert note["title"] == "ontology"
    assert note["summary"] == "Where tags are kept: with each article."
    assert list(note["explains"]) == ["INT-002", "SR-003"] and note["names"] == ["tag store"]
    assert note["body"] == "The body.\n"


@pytest.mark.sr("SR-636")
def test_a_note_written_before_names_and_relations_still_reads(repo):
    note(repo, "gate", "Gate")
    old = concepts.read(repo, "gate")
    assert (old["names"], old["relations"]) == ([], {})
    assert "names" not in (concepts.folder(repo) / "gate.md").read_text(encoding="utf-8")


@pytest.mark.sr("SR-638")
def test_ex1_every_concept_is_listed_with_its_summary_and_names(repo):
    note(repo, "sketch", "Sketch", names=["first picture"])
    note(repo, "loop", "The loop")
    listed = BrowserService(repo).concepts()
    assert [(c["slug"], c["summary"], c["names"]) for c in listed["concepts"]] == [
        ("loop", "What The loop means.", []), ("sketch", "What Sketch means.", ["first picture"])]
    assert "note 'loop' is not linked from any note or presentation" in listed["problems"]


@pytest.mark.sr("SR-638")
def test_ex3_a_note_lists_the_notes_and_the_design_that_link_to_it(repo):
    from iaso import study

    note(repo, "gate", "Gate")
    concepts.write_note(repo, "loop", "Loop", "The loop.", "See [the gate](concept:gate).\n")
    note(repo, "judge", "Judge", relations={"is part of": ["gate"]})
    slug = study.propose(repo, title="A design", why="w", depth="diagrams", loop="l", step="plan")
    study.choose(repo, slug, "diagrams")
    study.add(repo, slug, body="It passes [the gate](concept:gate).\n")
    assert BrowserService(repo).concept("gate")["linked_from"] == [
        {"kind": "note", "slug": "judge", "title": "Judge"},
        {"kind": "note", "slug": "loop", "title": "Loop"},
        {"kind": "study", "slug": slug, "title": "A design"}]


@pytest.mark.sr("SR-636")
def test_the_owner_corrects_a_note_and_it_still_says_it_is_out_of_date(repo):
    note(repo, "gate", "Gate", names=["check"])
    path = concepts.folder(repo) / "gate.md"
    path.write_text(path.read_text(encoding="utf-8").replace(
        "explains: {}", 'explains: {"SR-001": "sha256:old"}'), encoding="utf-8")
    room = BrowserService(repo)
    fixed = room.correct_concept("gate", {"summary": "What stops\na stage.", "body": "New text.\n"})
    assert (fixed["summary"], fixed["body"], fixed["names"]) == (
        "What stops a stage.", "New text.\n", ["check"])
    assert room.concepts()["concepts"][0]["stale"]
    with pytest.raises(ValueError):
        room.correct_concept("gate", {"summary": " ", "body": "x"})
    with pytest.raises(LookupError):
        room.correct_concept("nowhere", {"summary": "x", "body": "x"})
