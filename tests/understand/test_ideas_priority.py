"""The priority and the research of an idea (SR-648)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from iaso import ideas
from iaso.approvals import prompt_digest
from iaso.understand import files
from understand.ideas_help import answer, pick, run

pytestmark = pytest.mark.sr("SR-648")

RESEARCH = {"findings": [{"fact": "two tools do this", "source": "docs/how-it-works.md"}],
            "effort": "two days", "risk": "low", "verdict": "worth building"}


def one(repo: Path) -> dict:
    return ideas.load(repo)[0]


def save(tmp_path: Path, research: dict) -> str:
    file = tmp_path / "research.json"
    file.write_text(json.dumps(research), "utf-8")
    return str(file)


def test_648_ex1_the_list_is_in_priority_order_with_reason_and_rater(repo, capsys) -> None:
    for text in ("first", "second", "third", "fourth"):
        ideas.add(repo, text, why="w")
    run(repo, "rank", "I-1", "later", "--reason", "rarely needed")
    run(repo, "rank", "I-2", "now", "--reason", "blocks the rest")
    run(repo, "rank", "I-4", "now", "--reason", "small")
    capsys.readouterr()
    assert run(repo) == 0
    out = capsys.readouterr().out
    assert [out.index(t) for t in ("second", "fourth", "first", "third")] == sorted(
        out.index(t) for t in ("second", "fourth", "first", "third"))
    assert "now (blocks the rest; agent)" in out and "none yet" in out


def test_648_ex2_a_later_ranking_replaces_an_agents(repo) -> None:
    ideas.add(repo, "x", why="w")
    run(repo, "rank", "I-1", "next", "--reason", "a")
    assert run(repo, "rank", "I-1", "later", "--reason", "b") == 0
    assert (one(repo)["priority"], one(repo)["reason"]) == ("later", "b")
    assert run(repo, "rank", "I-1", "now") != 0            # no reason
    assert one(repo)["priority"] == "later"


def test_648_ex3_an_agent_cannot_change_the_owners_ranking(repo, capsys) -> None:
    ideas.add(repo, "x", why="w")
    assert run(repo, "rank", "I-1", "now", "--reason", "it blocks us", "--ask") == 0
    asked = json.loads(capsys.readouterr().out.split("\n", 1)[1])
    assert '"x"' in asked["question"] and "it blocks us" in asked["question"]
    assert asked["options"][0]["label"] == "Now (Recommended)"
    pick(repo, "I-1", "rank", "Now (Recommended)")
    assert run(repo, "rank", "I-1", "--owner") == 0
    assert (one(repo)["priority"], one(repo)["rated_by"]) == ("now", "owner")
    capsys.readouterr()
    assert run(repo, "rank", "I-1", "later", "--reason", "b") != 0
    assert "the owner set it" in capsys.readouterr().err and one(repo)["priority"] == "now"
    # the owner changes their mind through the same question
    run(repo, "rank", "I-1", "later", "--reason", "less urgent", "--ask")
    pick(repo, "I-1", "rank", "Next")
    assert run(repo, "rank", "I-1", "--owner") == 0 and one(repo)["priority"] == "next"


def test_648_only_the_answer_to_iasos_own_question_ranks_for_the_owner(repo) -> None:
    ideas.add(repo, "x", why="w")

    def refused() -> bool:
        return run(repo, "rank", "I-1", "--owner") != 0 and one(repo)["rated_by"] == ""

    assert refused()                                        # nothing was asked
    answer(repo, 'Is "x" important now?', "Now", ["Now", "Later"])      # the agent's question
    run(repo, "rank", "I-1", "now", "--reason", "r", "--ask")
    assert refused()                                        # asked, not answered
    pick(repo, "I-1", "rank", "do it now please")           # not one of the choices
    assert refused()
    pick(repo, "I-1", "rank", "Now", non_answer=True)
    assert refused()
    pick(repo, "I-1", "rank", "Now", via="read")            # not the question tool
    assert refused()
    pick(repo, "I-1", "rank", "Now")
    assert run(repo, "rank", "I-1", "--owner") == 0
    assert run(repo, "rank", "I-1", "--owner") != 0         # an answer is used once


def test_648_the_latest_answer_counts(repo) -> None:
    ideas.add(repo, "x", why="w")
    run(repo, "rank", "I-1", "now", "--reason", "r", "--ask")
    pick(repo, "I-1", "rank", "Now")
    pick(repo, "I-1", "rank", "Later")
    run(repo, "rank", "I-1", "--owner")
    assert one(repo)["priority"] == "later"


def test_648_ex4_research_is_saved_and_shown_with_the_idea(repo, tmp_path, capsys) -> None:
    ideas.add(repo, "x", why="w")
    assert run(repo, "research", "I-1", "--file", save(tmp_path, RESEARCH)) == 0
    capsys.readouterr()
    assert run(repo, "show", "I-1") == 0
    out = capsys.readouterr().out
    for said in ("two tools do this", "docs/how-it-works.md", "two days", "low",
                 "worth building"):
        assert said in out


def test_648_ex5_adding_an_idea_starts_no_research(repo, monkeypatch) -> None:
    from iaso import background

    monkeypatch.setattr(background, "launch", lambda *a, **k: pytest.fail("a job was started"))
    ideas.add(repo, "x", why="w")
    text = "/iaso idea y"
    ideas.typed(repo, {"digest": prompt_digest(text), "session": "s1", "at": "t", "text": text,
                       "via": "hook"})
    assert [i["research"] for i in ideas.load(repo)] == [None, None]
    assert not list(files.jobs_dir(repo, "s1").glob("*.json"))


@pytest.mark.parametrize("change,missing", [
    ({"verdict": ""}, "verdict"), ({"verdict": "maybe"}, "verdict"),
    ({"findings": [{"fact": "f"}]}, "source"), ({"findings": []}, "findings"),
    ({"effort": ""}, "effort"), ({"risk": None}, "risk")])
def test_648_ex6_research_without_a_source_or_verdict_is_refused_by_name(
        repo, tmp_path, capsys, change, missing) -> None:
    ideas.add(repo, "x", why="w")
    assert run(repo, "research", "I-1", "--file", save(tmp_path, {**RESEARCH, **change})) != 0
    assert missing in capsys.readouterr().err and one(repo)["research"] is None


def test_648_an_unknown_idea_is_named(repo, capsys) -> None:
    assert run(repo, "show", "I-9") != 0
    assert "I-9" in capsys.readouterr().err
