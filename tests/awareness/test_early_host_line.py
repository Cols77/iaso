"""report-b8d5754f: a plain host line is not the owner's; the early question tells both sides apart."""
from __future__ import annotations

from plumb.awareness import early
from plumb.hosts.claude_code.prompt import owner_text
from plumb.understand.clarify import HOST_NOTICE


def test_plain_host_line_is_not_owner_text():
    assert owner_text("usage limit has reset, continue") == ""
    assert HOST_NOTICE.match("usage limit has reset, continue")
    assert owner_text("please continue") == "please continue"


def test_long_sides_sharing_a_prefix_differ_in_the_question():
    base = "the same long opening " * 12
    c = early.EarlyConflict(record="SR-1", title="t", branch="b", claim="c",
                            theirs=base + "with A", ours=base + "with B")
    q = early.question(c)
    assert "with A" in q and "with B" in q
