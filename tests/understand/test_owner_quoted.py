"""SR-335 owner_quoted over the owner's words flattened once (report-e8bbe3f7): the same answer as
recover.holds over each text."""

from __future__ import annotations

from types import SimpleNamespace

from iaso.understand import premise


def decision(quote, kind="decision"):
    return SimpleNamespace(kind=kind, fields={"quote": quote})


def test_a_quote_is_matched_inside_one_text_on_word_boundaries_only() -> None:
    said = [("keep the\n  queue   small", "t1"), ("drop ended jobs", "t2")]
    assert premise.owner_quoted(decision("keep the queue small"), said)
    assert premise.owner_quoted(decision(["queue small", "drop ended"]), said)
    assert not premise.owner_quoted(decision("small drop"), said)      # spans two texts
    assert not premise.owner_quoted(decision("ended job"), said)       # cut inside a word
    assert not premise.owner_quoted(decision("keep the queue small", kind="requirement"), said)
    assert not premise.owner_quoted(decision("   "), said)


def test_words_added_to_the_list_are_seen() -> None:
    said = [("yes", "t1")]
    assert not premise.owner_quoted(decision("two workers"), said)
    said.append(("two workers at once", "t2"))
    assert premise.owner_quoted(decision("two workers"), said)
