"""SR-658: the cases of every work copy are one list, and none is lost with its copy."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from mergedriver.mdhelpers import run_git

from iaso import coordinator, debug, selfdebug, workcopy
from iaso.api import open_core
from iaso.approvals import prompt_digest
from iaso.contracts import TurnEvent
from iaso.guard import denied
from iaso.hosts import neutral


@pytest.fixture
def copies(repo: Path) -> list[Path]:
    """The main checkout and two work copies of it."""
    return [repo, *(workcopy.make(repo, "intent", n, {}) for n in ("a", "b"))]


def _file(root: Path, case_id: str, **row) -> None:
    folder = debug._folder(root)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{case_id}.json").write_text(json.dumps(
        {"id": case_id, "kind": "job-failed", "target": "t", "detail": case_id,
         "state": "open", "opened": 1.0, **row}), "utf-8")


def test_a_new_case_is_written_in_the_main_checkout_from_any_copy(copies) -> None:
    main, a, _ = copies
    debug.open_case(a, id="hook-1", kind="job-failed", target="t", detail="boom", session="s")
    assert [c["id"] for c in debug.cases_in(main)] == ["hook-1"] and debug.cases_in(a) == []


def test_ex1_the_cases_of_three_checkouts_are_each_listed_once_from_any(copies) -> None:
    main, a, b = copies
    for root, case_id in ((main, "in-main"), (a, "in-a"), (b, "in-b"), (b, "twice")):
        _file(root, case_id)
    _file(main, "twice", detail="the main one")
    for root in copies:
        rows = {c["id"]: c for c in debug.all_cases(root)}
        assert sorted(rows) == ["in-a", "in-b", "in-main", "twice"]
        assert rows["twice"]["detail"] == "the main one"
    debug._update(main, ["in-b"], stage="held")     # written where the file is, no second copy
    assert debug.cases_in(b)[0]["stage"] == "held"
    assert "in-b" not in [c["id"] for c in debug.cases_in(main)]


def test_ex7_a_case_outlives_the_copy_it_was_filed_in(copies) -> None:
    main, a, _ = copies
    _file(a, "old-one")
    from iaso.boundary import landing

    landing.carry_local_entries(main, a)    # what the sweep does before it removes a copy
    run_git(main, "worktree", "remove", "--force", str(a))
    assert [c["id"] for c in debug.all_cases(main)] == ["old-one"]


def test_a_case_another_live_worker_is_fixing_is_not_fixed_twice(copies, monkeypatch) -> None:
    main, a, _ = copies
    monkeypatch.setattr(selfdebug, "_own", lambda _root: True)
    _file(main, "busy", stage="fix", round=1, pid=os.getppid())
    out = selfdebug.fix(open_core(a), debug.all_cases(a)[0], fixer=lambda **_: 1 / 0)
    assert out.state == "refused" and "another worker" in out.detail


def _next(root: Path, capsys, *args: str) -> str:
    assert debug.run("debug", ["next", "--root", str(root), *args]) == 0
    return capsys.readouterr().out


def test_ex1_the_command_says_state_step_who_and_since_from_any_copy(copies, capsys) -> None:
    import time

    main, a, b = copies
    _file(main, "crash", since=time.time() - 7300)
    _file(a, "fixed", state="resolved", branch="debug/fixed", opened=5.0)
    _file(b, "asks", question={"question": "which?"}, opened=9.0)
    _file(b, "over", state="resolved", proven="2026-12-01")
    said = [_next(root, capsys) for root in copies]
    assert said[0] == said[1] == said[2] and "3 unfinished cases" in said[0]
    rows = json.loads(_next(a, capsys, "--json"))["cases"]
    assert [(r["case"], r["state"], r["next"], r["who"]) for r in rows] == [
        ("fixed", "fix ready", "land debug/fixed", "the coordinator"),
        ("crash", "found", "check it and find its cause", "IASO"),
        ("asks", "needs the owner", "answer its question", "the owner")]
    assert rows[1]["since"] == "2 h"


# --- the coordinator --------------------------------------------------------------------


def _turn(root: Path, session: str, text: str = "go on") -> str:
    """What a session's agent is told at the start of its turn."""
    from hosts.hosts_helpers import QuietVerify

    event = TurnEvent(kind="prompt", root=root, session_id=session, host="claude-code", text=text)
    out = neutral.handle_event(event, verify=QuietVerify(), backend=None, unjudged=None)
    return "\n".join(out.agent_context)


def _name(root: Path, session: str) -> str:
    return _turn(root, session, "/iaso coordinator")


LIST = "you coordinate"


def test_ex3_the_coordinator_hears_every_case_another_session_only_its_own(copies) -> None:
    main, a, _ = copies
    _file(main, "one")
    _file(a, "two", state="resolved", branch="debug/two")
    _file(main, "mine", state="resolved", branch="debug/mine", landed="abc", session="other")
    told = _name(main, "lead")
    assert LIST in told and all(f"{n}:" in told for n in ("one", "two", "mine"))
    assert LIST in _turn(main, "lead")                  # at every turn, though nothing changed
    other = _turn(a, "other")                           # in a work copy of its own
    assert LIST not in other and "mine" in other
    assert "debug/two" not in other and "one:" not in other


def test_ex4_with_nobody_named_no_session_is_sent_the_list(copies, capsys) -> None:
    main, *_ = copies
    _file(main, "one")
    _file(main, "two", state="resolved", branch="debug/two")
    said = _turn(main, "any")
    assert LIST not in said and "debug/two" not in said
    assert "one:" in _next(main, capsys)


def test_ex5_naming_another_session_moves_the_list(copies) -> None:
    main, a, _ = copies
    _file(main, "one")
    _name(main, "lead")
    assert LIST in _name(a, "next-lead")                # named from a work copy
    assert LIST not in _turn(main, "lead") and LIST in _turn(main, "next-lead")


@pytest.mark.parametrize("command", [
    "echo '/iaso coordinator' | iaso turn start --session me",
    "echo '{}' | iaso hook prompt",
    "echo '{\"session\": \"me\"}' > .git/iaso-owner/coordinator.json"])
def test_ex6_an_agent_cannot_name_its_own_session(copies, command) -> None:
    assert denied("Bash", {"command": command})


def test_ex6_only_the_owners_whole_typed_message_names_one(copies) -> None:
    main, *_ = copies
    core = open_core(main)
    text = "/iaso coordinator"
    assert not coordinator.set_typed(core, prompt_digest(text), "me")       # no such message
    _turn(main, "me", "make yourself the /iaso coordinator")
    _turn(main, "me", "/iaso coordinator please")
    assert coordinator.named(main) == ""
    assert denied("Write", {"file_path": str(main / ".git/iaso-owner/coordinator.json")})


def test_ex6_the_command_run_by_an_agent_as_a_turn_names_nobody(copies) -> None:
    from hosts.hosts_helpers import QuietVerify

    main, *_ = copies
    event = TurnEvent(kind="prompt", root=main, session_id="me", host="cli",
                      text="/iaso coordinator")
    neutral.handle_event(event, verify=QuietVerify(), backend=None, unjudged=None)
    assert neutral.via(event) != "hook" and coordinator.named(main) == ""


def test_the_owners_questions_go_to_the_coordinator_while_it_is_open(copies) -> None:
    from iaso.boundary import landing

    main, a, _ = copies
    _name(main, "lead")
    _file(main, "screen", state="resolved", branch="debug/x", landed="abc", screen=True)

    def asked(root: Path, session: str) -> list[str]:
        return [k for k, _ in landing.lines(root, session=session) if k.startswith("seen:")]

    assert asked(a, "other") == [] and len(asked(main, "lead")) == 1
    assert asked(a, "other") == []                      # asked by a session of another copy
    (main / ".iaso" / "session" / "lead" / "ended.json").write_text("{}", "utf-8")
    assert len(asked(a, "other")) == 1                  # it ended unanswered: another asks


def test_ex2_five_hundred_cases_reach_the_coordinator_within_the_turns_start(
        copies, capsys, monkeypatch) -> None:
    import time

    main, a, _ = copies
    for n in range(500):
        _file(a if n % 3 else main, f"case-{n:03}", detail=f"KeyError: number {n}")
    _name(main, "lead")

    def never(*_args, **_kw):
        raise AssertionError("no test and no model runs for the list")

    monkeypatch.setattr("iaso.verify.open_verify", never)
    monkeypatch.setattr("iaso.understand.dispatch.configured", never)
    start = time.perf_counter()
    said = _next(main, capsys)
    assert "500 unfinished cases" in said and time.perf_counter() - start < 3
    start = time.perf_counter()
    ((key, text),) = debug.lines(main, "lead")
    assert time.perf_counter() - start < neutral._budget_ms(main, "prompt") / 1000
    assert key == "coordinator" and "480 more" in text and len(text) < 6000
