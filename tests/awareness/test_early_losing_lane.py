"""R17: "the answer is recorded once (a DEC) and both lanes build on it". The lane whose
version the owner turned down is told so on every turn until its record matches the answer,
and no "ok" confirms the rejected words meanwhile (SR-081).

One test per entry point: the prompt hook, the stop hook and status; for the lane
that holds the decision (it raised the question) and for the lane that hears the answer
through the register."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

from awareness.gitrepo import write_record
from awareness.scenario import setup
from awareness.test_early_answer import _captured_with_card as captured_with_card
from awareness.test_early_answer import _choose as choose
from awareness.test_early_answer import _start_turn as start_turn
from awareness.test_early_answer import _stop as stop_hook
from iaso.api import open_core
from iaso.hosts.claude_code import prompt

pytestmark = pytest.mark.sr("SR-259")

MAIN = "A relay pins only the records the owner's words affirm."
FEAT_X = "A relay pins the stated group, named by its title."
LINE = 'iaso: SR-005 "relay checks" here still says'


def _decision(root: Path) -> Any:
    [dec] = [r for r in open_core(root).index().values() if r.kind == "decision"]
    return dec


def _main_lost(tmp_path: Path, hook_input: Any) -> tuple[Path, Path]:
    """main raised the question; the owner kept feat-x's: main is the losing lane."""
    main, other = captured_with_card(tmp_path, hook_input)
    assert choose(main, _decision(main).id, "feat-x") == 0
    return main, other


def _feat_x_lost(tmp_path: Path, hook_input: Any) -> tuple[Path, Path]:
    """main raised the question; the owner kept main's: feat-x hears it via the register."""
    main, other = captured_with_card(tmp_path, hook_input)
    assert choose(main, _decision(main).id, "main") == 0
    return main, other


def _prompt(root: Path, hook_input: Any, words: str) -> str:
    out = io.StringIO()
    prompt.main(stdin=io.StringIO(hook_input("UserPromptSubmit", prompt=words)), stdout=out,
                root=root, backend=None)
    text = out.getvalue()
    if not text.strip():
        return ""
    try:
        data = json.loads(text)
    except ValueError:
        return text
    return json.dumps(data)


def _status(root: Path) -> list[str]:
    from iaso.awareness.lines import status_section

    return status_section(open_core(root))


# -- status


def test_status_names_the_losing_lane_until_it_matches(tmp_path: Path,
                                                       hook_input: Any) -> None:
    main, _other = _main_lost(tmp_path, hook_input)
    [line] = [x for x in _status(main) if x.startswith(LINE)]
    assert "the owner chose feat-x's version" in line and FEAT_X in line
    write_record(main, "SR-005", "relay checks", feature="FEAT-002", statement=FEAT_X)
    assert not any(x.startswith(LINE) for x in _status(main))


def test_status_of_the_lane_hearing_the_answer_from_the_register(tmp_path: Path,
                                                                 hook_input: Any) -> None:
    main, other = _feat_x_lost(tmp_path, hook_input)
    [line] = [x for x in _status(other) if x.startswith(LINE)]
    assert "the owner chose main's version" in line and MAIN in line
    assert not any(x.startswith(LINE) for x in _status(main))        # the winner: nothing


# -- the prompt hook


def test_prompt_hook_names_it_on_every_turn(tmp_path: Path, hook_input: Any) -> None:
    main, other = _feat_x_lost(tmp_path, hook_input)
    assert LINE in _prompt(other, hook_input, "go ahead and implement")
    assert LINE in _prompt(other, hook_input, "continue")              # persistent
    write_record(other, "SR-005", "relay checks", feature="FEAT-002", statement=MAIN)
    assert LINE not in _prompt(other, hook_input, "continue")
    assert LINE not in _prompt(main, hook_input, "go ahead and implement")


# -- the stop hook


# retired: test_stop_hook_names_it. SR-012 (INT-008: at the end of a turn the owner sees only
# cards; everything else is logged) removed the losing-lane line from the stop hook's owner
# text. The lane still hears it: the prompt hook names it to the agent on every turn
# (test_prompt_hook_names_it_on_every_turn) and iaso status names it (test_status_*).


def test_no_answer_no_signal(tmp_path: Path) -> None:
    """Before the owner answers, nothing is superseded (the card asks instead)."""
    from awareness.scenario import change
    from iaso.awareness.answer import superseded

    main, other = setup(tmp_path)
    change(other, FEAT_X)
    change(main, MAIN)
    assert superseded(open_core(main)) == {} and superseded(open_core(other)) == {}


# -- an answer is no lock: a record that moves past the turned-down version after the
#    answer merged (a later request, a fresh branch made from main) is never named, and
#    the owner's "ok" of the newer words is recorded (R17: "a signal, never a lock")

LATER = "A relay pins the records the owner's words name, by id or by title."


def _answer_merged_then_changed(tmp_path: Path, hook_input: Any) -> tuple[Path, Path]:
    """The owner kept main's; feat-x adopted it, took main (the decision with it), and a
    later request on feat-x changed SR-005 again."""
    from awareness.gitrepo import commit_all, run_git

    main, other = _feat_x_lost(tmp_path, hook_input)
    write_record(other, "SR-005", "relay checks", feature="FEAT-002", statement=MAIN)
    # main: iaso committed the owner's answer itself (DEC-634)
    commit_all(other, "adopt main's version")
    run_git(other, "merge", "-q", "--no-edit", "--no-ff", "main")
    assert any(r.kind == "decision" for r in open_core(other).index().values())
    write_record(other, "SR-005", "relay checks", feature="FEAT-002", statement=LATER)
    return main, other


def _fresh_branch_after_a_later_change(tmp_path: Path, hook_input: Any) -> Path:
    """The owner's answer, then a later change on main; feat-y is made from main."""
    from awareness.gitrepo import add_worktree, commit_all

    main, _other = _feat_x_lost(tmp_path, hook_input)
    write_record(main, "SR-005", "relay checks", feature="FEAT-002", statement=LATER)
    commit_all(main, "a later change")
    return add_worktree(main, tmp_path / "wt-y", "feat-y")


def test_status_never_names_a_later_version(tmp_path: Path, hook_input: Any) -> None:
    _main, other = _answer_merged_then_changed(tmp_path, hook_input)
    assert not any(x.startswith(LINE) for x in _status(other))


def test_brief_never_names_a_later_version(tmp_path: Path, hook_input: Any) -> None:
    from iaso.awareness.lines import superseded_lines

    _main, other = _answer_merged_then_changed(tmp_path, hook_input)
    assert superseded_lines(open_core(other)) == []


def test_prompt_hook_never_names_a_later_version(tmp_path: Path, hook_input: Any) -> None:
    _main, other = _answer_merged_then_changed(tmp_path, hook_input)
    assert LINE not in _prompt(other, hook_input, "go ahead and implement")


def test_stop_hook_never_names_a_later_version(tmp_path: Path, hook_input: Any) -> None:
    _main, other = _answer_merged_then_changed(tmp_path, hook_input)
    start_turn(other)
    assert LINE not in stop_hook(other, hook_input, active=True)


def test_fresh_branch_from_main_after_a_later_change(tmp_path: Path,
                                                     hook_input: Any) -> None:
    from iaso.awareness.answer import superseded

    fresh = _fresh_branch_after_a_later_change(tmp_path, hook_input)
    assert superseded(open_core(fresh)) == {}
    assert not any(x.startswith(LINE) for x in _status(fresh))
    assert LINE not in _prompt(fresh, hook_input, "go ahead and implement")

