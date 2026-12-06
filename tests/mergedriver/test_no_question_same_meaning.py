"""SR-469: no question about two versions that say the same thing in different words or differ
only in bookkeeping (DEC-646, DEC-647); a difference in an example is still asked."""

from __future__ import annotations

from pathlib import Path

import pytest
from understand.fakes import FakeDispatcher

from iaso.api import open_core
from iaso.mergedriver import conflicts, merge_texts
from iaso.mergedriver.merge import conflicting_fields
from mergedriver.mdhelpers import Counter, conflicted, ex, link, parse, record

pytestmark = pytest.mark.sr("SR-469")
SR = ".iaso/requirements/SR-005.md"
BASE = dict(statement="A relay pins every stated record.", examples=[ex(1)])


def test_ex1_same_meaning_in_other_words_is_kept_as_main_and_noted(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeDispatcher(script=lambda job: {"verdict": "same", "same_meaning": True,
                                              "equivalent": True, "answer": "same"})
    monkeypatch.setattr("iaso.understand.dispatch.configured", lambda *a, **k: fake)
    conflicted(repo, base=record(**BASE),
               ours=record(statement="A relay pins all the stated records.", examples=[ex(1)]),
               theirs=record(statement="Every stated record is pinned by a relay.",
                             examples=[ex(1)]))
    core = open_core(repo)
    assert conflicts.conflict_rows(core, hook=False, settle=True) == []           # no question
    data, _ = parse((repo / SR).read_text(encoding="utf-8"))
    assert data["statement"] == "A relay pins all the stated records."   # main's kept
    assert "Every stated record is pinned by a relay." in (repo / SR).read_text(
        encoding="utf-8")                                                # the other noted


def test_ex2_a_difference_in_links_and_status_only_is_settled_by_iaso() -> None:
    ours = record(**BASE, status="proposed",
                  links=[link("verified_by", path="tests/a.py", pin="aa")])
    theirs = record(**BASE, status="confirmed",
                    links=[link("verified_by", path="tests/b.py", pin="bb")])
    base = record(**BASE, status="draft")
    result = merge_texts(base, ours, theirs, labels=("main", "feat-x"), reserve_ic=Counter())
    assert result.conflict is None
    data, body = parse(result.text)
    assert data["status"] == "proposed"                      # main's side holds, silently
    assert "Other status (feat-x): confirmed" in body        # DEC-662: the dropped one is noted


@pytest.mark.parametrize("key,value", [("proof", "show it live"), ("frozen", True)])
def test_a_proof_plan_or_frozen_flag_difference_is_asked(key: str, value: object) -> None:
    base = record(**BASE)
    ours = record(**BASE, **{key: "other" if key == "proof" else False})
    theirs = record(**BASE, **{key: value})
    result = merge_texts(base, ours, theirs, labels=("main", "feat-x"), reserve_ic=Counter())
    assert key in conflicting_fields(result)


def test_ex3_a_difference_in_what_an_example_expects_is_asked_once(repo: Path) -> None:
    conflicted(repo, base=record(**BASE, status="draft"),
               ours=record(statement=BASE["statement"], status="proposed",
                           examples=[ex(1, then="it pins all")]),
               theirs=record(statement=BASE["statement"], status="confirmed",
                             examples=[ex(1, then="it pins none")]))
    (conflict,) = conflicts.open_conflicts(open_core(repo))
    assert list(conflict.fields) == ["examples/EX-1"]    # the bookkeeping is not asked


def test_a_proof_plan_or_frozen_flag_makes_a_different_version_but_status_does_not() -> None:
    """DEC-662: ``early.py`` calls two versions the same only when the substance hash agrees."""
    from iaso.model import substance_hash

    fields = {"statement": "s", "examples": []}
    same = substance_hash(fields, "b")
    assert substance_hash({**fields, "status": "confirmed", "notes": "n"}, "b") == same
    assert substance_hash({**fields, "proof": "show it"}, "b") != same
    assert substance_hash({**fields, "frozen": True}, "b") != same
