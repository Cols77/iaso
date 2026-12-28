"""What a loop puts off goes to the idea ledger (SR-647)."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso import ideas
from iaso.api import open_core
from iaso.capture.capture import capture
from iaso.capture.records import CaptureError

pytestmark = pytest.mark.sr("SR-647")

PANE = "a side pane that lists the ideas"


def doc(*later: dict, **intent) -> dict:
    return {"intent": {"quote": "keep my ideas", "readback": "Keep the ideas.", **intent},
            "later": list(later)}


def put_off(repo: Path, intent: str, *later: dict):
    return capture(open_core(repo), {"intent": intent, "later": list(later)})


@pytest.fixture
def loop(repo: Path) -> str:
    """An intent recorded with one part put off."""
    got = capture(open_core(repo), doc({"idea": PANE, "why": "the list in the chat is enough"}))
    return next(i for i in got.written if i.startswith("INT-"))


def test_647_ex1_a_put_off_part_becomes_an_idea_with_its_loop_and_reason(repo, loop) -> None:
    [idea] = ideas.load(repo)
    assert (idea["text"], idea["why"], idea["loop"], idea["by"], idea["state"]) == (
        PANE, "the list in the chat is enough", loop, "agent", "open")


def test_647_ex2_a_line_ruled_out_for_good_adds_no_idea(repo) -> None:
    capture(open_core(repo), doc(wont=["never delete a branch"]))
    assert ideas.load(repo) == []


def test_647_ex3_recording_again_after_a_rewording_keeps_one_idea(repo, loop) -> None:
    put_off(repo, loop, {"idea": PANE, "why": "the list in the chat is enough"})
    assert len(ideas.load(repo)) == 1
    put_off(repo, loop, {"idea": "a side pane that lists the ideas.", "why": "later"})
    [idea] = ideas.load(repo)
    assert (idea["text"], idea["why"]) == ("a side pane that lists the ideas.", "later")
    assert idea["earlier"] == [PANE]
    # in other words iaso cannot match by itself, the agent names the idea it means
    put_off(repo, loop, {"idea": "show every draft next to the chat", "why": "later",
                         "same_as": idea["id"]})
    [idea] = ideas.load(repo)
    assert idea["text"] == "show every draft next to the chat" and len(idea["earlier"]) == 2


def test_647_ex4_an_unclear_match_keeps_both_and_names_the_first(repo, loop) -> None:
    got = put_off(repo, loop, {"idea": "a side pane that shows the overview", "why": "later"})
    first, second = ideas.load(repo)
    assert first["text"] == PANE and second["near"] == first["id"]
    assert any(first["id"] in line for line in got.lines)


def test_647_another_loop_never_changes_the_first_ones_idea(repo, loop) -> None:
    got = capture(open_core(repo), doc({"idea": PANE, "why": "not now"}))
    other = next(i for i in got.written if i.startswith("INT-"))
    first, second = ideas.load(repo)
    assert (first["loop"], second["loop"], second["near"]) == (loop, other, first["id"])
    with pytest.raises(CaptureError, match=first["id"]):
        put_off(repo, other, {"idea": "x y z", "why": "w", "same_as": first["id"]})


def test_647_a_closed_idea_is_not_reopened_by_recording_again(repo, loop) -> None:
    with ideas.change(repo) as rows:
        rows[0].update(state="closed", closed={"reason": "built", "at": "2026-12-01"})
    put_off(repo, loop, {"idea": PANE, "why": "again"})
    [idea] = ideas.load(repo)
    assert idea["state"] == "closed" and idea["why"] == "the list in the chat is enough"


@pytest.mark.parametrize("later", [[{"idea": PANE}], [{"why": "w"}], ["words"], "words",
                                   [{"idea": PANE, "why": "w", "other": 1}]])
def test_647_a_part_without_its_reason_is_refused_and_nothing_is_written(repo, later) -> None:
    with pytest.raises(CaptureError, match="later"):
        capture(open_core(repo), {**doc(), "later": later})
    assert ideas.load(repo) == [] and not open_core(repo).index()


def test_647_a_dry_run_adds_no_idea(repo) -> None:
    got = capture(open_core(repo), doc({"idea": PANE, "why": "w"}), dry_run=True)
    assert ideas.load(repo) == [] and any(PANE in line for line in got.lines)


def test_647_a_ledger_that_cannot_be_read_is_said_and_the_records_stay(repo) -> None:
    ideas.path(repo).write_text("{", "utf-8")
    got = capture(open_core(repo), doc({"idea": PANE, "why": "w"}))
    assert got.written and any("iaso-ideas.json" in line for line in got.lines)


def test_647_an_intent_that_replaces_the_first_keeps_one_idea(repo, loop) -> None:
    got = capture(open_core(repo), doc({"idea": PANE, "why": "still later"}, supersedes=[loop]))
    new = next(i for i in got.written if i.startswith("INT-"))
    [idea] = ideas.load(repo)
    assert (idea["loop"], idea["why"]) == (new, "still later")
    capture(open_core(repo), doc({"idea": "show drafts beside the chat", "why": "later",
                                  "same_as": idea["id"]}, supersedes=[new]))
    assert [i["text"] for i in ideas.load(repo)] == ["show drafts beside the chat"]


def test_647_two_parts_that_differ_by_one_word_are_two_ideas(repo, loop) -> None:
    parts = [f"show what each loop has cost so far in tokens for {who} sessions"
             for who in ("Claude", "Codex")]
    put_off(repo, loop, *({"idea": part, "why": "later"} for part in parts))
    assert [i["text"] for i in ideas.load(repo)] == [PANE, *parts]
