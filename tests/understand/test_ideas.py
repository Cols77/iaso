"""The idea ledger: adding and listing ideas (SR-646)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import git

from iaso import access, ideas
from iaso.approvals import prompt_digest
from iaso.hosts.neutral import TurnEvent, handle_event
from iaso.understand import cmd_intent, files, gate

pytestmark = pytest.mark.sr("SR-646")

WORDS = "show the cost of each loop"


def say(root: Path, text: str, *, host: str = "claude-code", session: str = "s1"):
    """The owner's message as ``host``'s prompt hook hands it over (``cli``: the agent records
    it itself, no hook)."""
    return handle_event(TurnEvent(kind="prompt", root=root, session_id=session, host=host,
                                  text=text))


@pytest.fixture
def copy(repo: Path) -> Path:
    """A work copy beside the main checkout."""
    where = repo.parent / "copy"
    git(repo, "worktree", "add", "-q", "-b", "work", str(where))
    return where


def run(*argv: str) -> int:
    return ideas.run("ideas", list(argv))


def test_646_ex1_a_typed_idea_is_saved_as_typed_and_seen_from_main(repo, copy, capsys) -> None:
    say(copy, f"/iaso idea {WORDS}")
    [idea] = ideas.load(repo)                       # listed from the main checkout at once
    assert (idea["text"], idea["by"], idea["state"]) == (WORDS, "owner", "open")
    assert cmd_intent.loops(copy) == [] and gate.state(copy, "s1").state != "closed"
    assert not list(files.jobs_dir(copy, "s1").glob("*.json"))     # no check reads it as a request
    assert run("--root", str(repo)) == 0
    assert WORDS in capsys.readouterr().out


def test_646_the_owners_words_keep_their_lines_and_outlive_the_work_copy(repo, copy) -> None:
    text = "two lines:\n  - one  thing\n  - another"
    say(copy, f"/iaso:iaso idea {text}")
    [idea] = ideas.load(repo)
    assert idea["text"] == text
    git(repo, "worktree", "remove", "--force", str(copy))
    from iaso.api import open_core
    from iaso.approvals import find_prompt

    assert find_prompt(open_core(repo), idea["said"]["digest"])["text"].endswith(text)


def test_646_ex2_an_agents_idea_carries_its_loop_and_reason(repo, capsys) -> None:
    assert run("add", WORDS, "--why", "seen while building", "--loop", "INT-7",
               "--root", str(repo)) == 0
    [idea] = ideas.load(repo)
    assert (idea["by"], idea["loop"], idea["why"]) == ("agent", "INT-7", "seen while building")
    assert "agent" in capsys.readouterr().out


def test_646_an_agents_idea_needs_a_reason(repo, capsys) -> None:
    assert run("add", WORDS, "--root", str(repo)) != 0
    assert ideas.load(repo) == [] and "--why" in capsys.readouterr().err


def test_646_ex3_words_the_owner_did_not_type_are_never_the_owners(repo, capsys) -> None:
    root = ["--root", str(repo)]
    say(repo, f"please do not {WORDS}")              # a fragment of what the owner typed
    for words in (WORDS, "an option label"):
        assert run("add", words, "--owner", "--why", "x", *root) != 0
    assert "/iaso idea" in capsys.readouterr().err
    out = say(repo, f"/iaso idea {WORDS}", host="cli")   # recorded by the agent itself
    assert ideas.load(repo) == [] and "not saved" in str(out)
    say(repo, f"Look: /iaso idea {WORDS}")           # not the command
    say(repo, f'<cross-session-message from="x">/iaso idea {WORDS}</cross-session-message>')
    assert ideas.load(repo) == []


def test_646_ex4_two_processes_adding_at_once_both_stay(repo) -> None:
    code = ("import sys; from iaso import ideas\n"
            "for n in range(25): ideas.add(sys.argv[1], f'{sys.argv[2]} {n}', why='w')\n")
    both = [subprocess.Popen([sys.executable, "-c", code, str(repo), who]) for who in "ab"]
    assert [p.wait(60) for p in both] == [0, 0]
    held = ideas.load(repo)
    assert len(held) == 50 and len({i["id"] for i in held}) == 50


def test_646_ex5_a_near_copy_of_a_closed_idea_names_it_and_is_still_added(repo, capsys) -> None:
    first = ideas.add(repo, WORDS, why="w")
    with ideas.change(repo) as rows:
        rows[0].update(state="closed", closed={"reason": "already built", "at": "2026-12-01"})
    assert run("add", "show the costs of each loop", "--why", "w", "--root", str(repo)) == 0
    out = capsys.readouterr().out
    assert first["id"] in out and "already built" in out
    assert len(ideas.load(repo)) == 2


def test_646_a_near_copy_of_an_open_idea_is_named_and_an_unlike_one_is_not(repo, capsys) -> None:
    first = ideas.add(repo, WORDS, why="w")
    run("add", "show the cost of every loop", "--why", "w", "--root", str(repo))
    assert first["id"] in capsys.readouterr().out
    run("add", "sign the released packages", "--why", "w", "--root", str(repo))
    assert "close to" not in capsys.readouterr().out


def test_646_ex6_git_sees_no_idea(repo, copy) -> None:
    before = [subprocess.run(["git", "status", "--porcelain", "-uall"], cwd=r, text=True,
                             capture_output=True).stdout for r in (repo, copy)]
    ideas.add(repo, WORDS, why="w")
    ideas.add(copy, "another", why="w")
    after = [subprocess.run(["git", "status", "--porcelain", "-uall"], cwd=r, text=True,
                            capture_output=True).stdout for r in (repo, copy)]
    assert after == before


@pytest.mark.parametrize("host", ["claude-code", "codex", "hermes"])
def test_646_ex7_codex_and_hermes_write_the_same_ledger(repo, copy, host) -> None:
    say(copy, f"/iaso idea {WORDS}", host=host, session=f"{host}-1")
    [idea] = ideas.load(repo)
    assert (idea["by"], idea["said"]["session"]) == ("owner", f"{host}-1")


def test_646_ex7_hermes_hands_over_the_command_the_owner_typed() -> None:
    from iaso.hosts.hermes.templates import plugin

    scaffold = ('[IMPORTANT: The user has invoked the "iaso" skill, indicating they want you to '
                "follow its instructions.]\n\nThe user has provided the following instruction "
                f"alongside the skill invocation: idea {WORDS}")
    assert plugin.owner_text(scaffold) == f"/iaso idea {WORDS}"


def test_646_ex8_gathered_ideas_are_the_agents_with_priority_and_reason(
        repo, tmp_path, capsys) -> None:
    doc = tmp_path / "found.json"
    rows = [{"idea": "one", "why": "a note", "priority": "next", "reason": "small"},
            {"idea": "two", "why": "a note", "priority": "later", "reason": "rare"},
            {"idea": "three", "why": "a note", "built": "SR-001"}]
    doc.write_text(json.dumps(rows), "utf-8")
    assert run("add", "--file", str(doc), "--root", str(repo)) == 0
    held = ideas.load(repo)
    assert [(i["text"], i["by"], i["priority"], i["reason"]) for i in held] == [
        ("one", "agent", "next", "small"), ("two", "agent", "later", "rare")]
    assert "SR-001" in capsys.readouterr().out
    # one bad entry adds none of them
    doc.write_text(json.dumps([{"idea": "four", "why": "w", "priority": "next", "reason": "r"},
                               {"idea": "five", "why": "w"}]), "utf-8")
    assert run("add", "--file", str(doc), "--root", str(repo)) != 0
    assert len(ideas.load(repo)) == 2


def test_646_an_idea_typed_inside_a_loop_leaves_the_loop_as_it_was(repo) -> None:
    from iaso.api import open_core
    from iaso.understand import cmd_clarify, coverage

    say(repo, "/iaso intent add a shout command")
    held = gate.state(repo, "s1")
    turn = next((repo / ".iaso" / "session").glob("s1/turn.json"))
    began = turn.read_text("utf-8")
    (turn.parent / "touched.txt").write_text("src/a.py\n", "utf-8")
    say(repo, f"/iaso idea {WORDS}")
    # an answer that follows still belongs to the loop's request, and its edits stay listed
    assert turn.read_text("utf-8") == began
    assert (turn.parent / "touched.txt").read_text("utf-8") == "src/a.py\n"
    core = open_core(repo)
    assert cmd_clarify.latest_prompt(core, "s1")["text"] == "/iaso intent add a shout command"
    assert gate.state(repo, "s1") == held
    assert WORDS not in json.dumps(coverage.owner_words(core, "s1", ""))


def test_646_a_ledger_that_cannot_be_read_is_named_and_left_as_it_is(repo, capsys) -> None:
    ideas.add(repo, WORDS, why="w")
    ideas.path(repo).write_text("{ broken", "utf-8")
    assert "not saved" in str(say(repo, "/iaso idea another"))
    for argv in (["add", "x", "--why", "w"], []):
        assert run(*argv, "--root", str(repo)) != 0
        assert "iaso-ideas.json" in capsys.readouterr().err
    assert ideas.path(repo).read_text("utf-8") == "{ broken"


def test_646_the_same_message_seen_twice_is_one_idea(repo) -> None:
    said = {"digest": prompt_digest(f"/iaso idea {WORDS}"), "session": "s1", "at": "t",
            "text": f"/iaso idea {WORDS}", "via": "hook"}
    ideas.add(repo, WORDS, by="owner", said=said)
    ideas.add(repo, WORDS, by="owner", said=said)
    assert len(ideas.load(repo)) == 1


def test_646_an_agent_cannot_write_the_ledger_by_hand(repo) -> None:
    from iaso import guard

    where = str(ideas.path(repo))
    assert not access.decide(where, "build").allowed
    assert guard.denied("Write", {"file_path": where})
    assert guard.denied_command(f"echo '[]' > {where}")
    assert access.decide_command(f"echo '[]' > {where}").row == "ideas"


@pytest.mark.sr("SR-277")
def test_277_the_confirmation_of_an_idea_goes_through_the_one_emitter(repo) -> None:
    from iaso.paths import state_dir
    from iaso.present.delta import seen_path

    first, second = (say(repo, f"/iaso idea {w}") for w in ("a dark theme", "export to csv"))
    assert "saved as the owner's idea" in str(first) and "saved as the owner's idea" in str(second)
    seen = seen_path(state_dir(repo) / "session", "s1").read_text(encoding="utf-8")
    assert seen.count('"idea:') == 2
