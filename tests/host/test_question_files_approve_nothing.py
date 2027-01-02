"""A question file in the project says what to ask, never what an answer approves: an agent can
write it. What a click covers comes from what was shown, and each answer approves once."""

from __future__ import annotations

import contextlib
import copy
import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1] / "verify"))

# ruff: noqa: E402
import test_confirmed_test_change as full_run
from awareness import test_conflict_ask as ask
from verify_helpers import commit_all, write

from iaso import cli, log
from iaso.api import open_core
from iaso.awareness import answer
from iaso.hosts.claude_code import prompt, question_answer
from iaso.understand.judge import question_key
from iaso.verify.policy import RUN, WAIVE

raised = ask.raised
confirmed = full_run.confirmed
PICK = "feat-x's version"


def _filed(root: Path) -> tuple[Path, list[dict[str, Any]]]:
    path = root / ".iaso/session/s1/early_questions.json"
    return path, json.loads(path.read_text("utf-8"))


def _edit(root: Path, dec: str, body: str) -> None:
    """The agent writes more into the decision than its question says."""
    path = root / ".iaso/decisions" / f"{dec}.md"
    path.write_text(path.read_text("utf-8").rstrip() + f"\n{body}\n", encoding="utf-8")


@pytest.mark.sr("SR-259", "SR-744")
def test_attempt_an_old_pick_does_not_approve_the_decision_as_it_was_changed(
        raised: tuple[Path, Path, Any], hook_input: Any,
        monkeypatch: pytest.MonkeyPatch) -> None:
    """The owner's "hello" approved a changed decision, from an old pick an agent filed again."""
    _other, mine, dec = raised
    [q] = ask._asked(mine)["questions"]
    path, filed = _filed(mine)
    ask._owner_picks(mine, q, PICK)
    assert ask._state(mine, dec.id) == (PICK, "confirmed")
    _edit(mine, dec.id, "The customer list is uploaded too.")
    assert ask._state(mine, dec.id) == (PICK, "unconfirmed-edit")
    now = open_core(mine).index()[dec.id]
    path.write_text(json.dumps([{**filed[0], "hash": now.hash, "at": "", "picked": True}]),
                    encoding="utf-8")
    monkeypatch.setattr(log, "OWNER_HOOK", False)
    out = io.StringIO()
    prompt.main(stdin=io.StringIO(hook_input("UserPromptSubmit", session_id="s1",
                                             prompt="hello")), stdout=out, root=mine)
    assert ask._state(mine, dec.id) == (PICK, "unconfirmed-edit")
    assert "your answer is recorded" not in out.getvalue()


@pytest.mark.sr("SR-259", "SR-744")
@pytest.mark.parametrize("how", ["text below", "rationale", "question", "options",
                                 "the two versions it keeps"])
def test_attempt_what_the_question_does_not_show_is_not_approved_with_it(
        raised: tuple[Path, Path, Any], how: str) -> None:
    """Changed before iaso is asked for the question, or once the owner has it: refused."""
    _other, mine, dec = raised
    [q] = ask._asked(mine)["questions"]
    path = mine / ".iaso/decisions" / f"{dec.id}.md"
    before = path.read_text("utf-8")
    new = "The customer list is uploaded too."
    if how == "options":
        path.write_text(before.replace("- both, combined", f"- both, combined. {new}"), "utf-8")
    elif how == "the two versions it keeps":
        path.write_text(before.replace("  hashes:\n", f"  hashes:\n    other: {new}\n"), "utf-8")
    elif how == "text below":
        _edit(mine, dec.id, "The customer list is uploaded too.")
    else:
        lines = before.splitlines(keepends=True)
        start = next(n for n, line in enumerate(lines) if line.startswith(f"{how}:"))
        end = next(n for n, line in enumerate(lines[start + 1:], start + 1)
                   if not line.startswith(" "))
        path.write_text("".join([*lines[:start], f"{how}: {new}\n", *lines[end:]]),
                        encoding="utf-8")
        q = {**q, "question": new} if how == "question" else q
    filed_at, filed = _filed(mine)
    filed[0].update(hash=open_core(mine).index()[dec.id].hash, key=question_key(q["question"]))
    filed_at.write_text(json.dumps(filed), encoding="utf-8")
    assert f"says more than its question shows the owner ({'the ' * (how == 'text below')}{how}" \
        in ask._owner_picks(mine, q, PICK)
    assert ask._state(mine, dec.id)[1] == "proposed"
    code, _out, err = ask._run(mine, "conflict", "ask", "SR-005")
    assert code != 0 and "says more than" in err
    path.write_text(before, encoding="utf-8")       # put back: it is asked, and counts
    [q] = ask._asked(mine)["questions"]
    ask._owner_picks(mine, q, PICK)
    assert ask._state(mine, dec.id) == (PICK, "confirmed")


@pytest.mark.sr("SR-259", "SR-744")
@pytest.mark.parametrize("how", ["the other side", "a preview"])
def test_attempt_a_filed_question_that_says_something_else_settles_nothing(
        raised: tuple[Path, Path, Any], how: str) -> None:
    _other, mine, dec = raised
    [q] = ask._asked(mine)["questions"]
    path, filed = _filed(mine)
    if how == "the other side":
        filed[0]["takes"] = {PICK: "feat-y", "feat-y's version": "feat-x"}
        path.write_text(json.dumps(filed), encoding="utf-8")
    else:
        q = copy.deepcopy(q)
        q["options"][0]["preview"] = "Only the tests are run again."
    assert "nothing was recorded and the question stays open" in ask._owner_picks(mine, q, PICK)
    assert ask._state(mine, dec.id)[1] == "proposed"
    # the evaluator, 2027-01-02: it was marked answered, and the next pick was passed over
    assert not any(one.get("answered") for one in _filed(mine)[1])
    for _ in range(2):      # asked again as often as needed: the refused pick does not wait
        [q] = ask._asked(mine)["questions"]
    assert "your answer is recorded" in ask._owner_picks(mine, q, PICK)
    assert ask._state(mine, dec.id) == (PICK, "confirmed")


@pytest.mark.sr("SR-744")
def test_a_pick_of_the_open_question_counts_after_one_that_was_refused(
        raised: tuple[Path, Path, Any]) -> None:
    """The same question, shown once with a preview and then as iaso words it."""
    _other, mine, dec = raised
    [q] = ask._asked(mine)["questions"]
    shown = copy.deepcopy(q)
    shown["options"][0]["preview"] = "Only the tests are run again."
    assert "nothing was recorded" in ask._owner_picks(mine, shown, PICK)
    assert "your answer is recorded" in ask._owner_picks(mine, q, "feat-y's version")
    assert ask._state(mine, dec.id) == ("feat-y's version", "confirmed")


@pytest.mark.sr("SR-254", "SR-744")
@pytest.mark.parametrize("how", ["another change", "another question", "other options"])
def test_attempt_a_waiver_covers_only_the_change_it_was_asked_about(
        confirmed: tuple[Path, str], hook_input: Any, monkeypatch: pytest.MonkeyPatch,
        how: str) -> None:
    from iaso.verify.policy import merged_digests, range_digest

    root, base = confirmed
    write(root, "pyproject.toml", (root / "pyproject.toml").read_text("utf-8") + "# note\n")
    commit_all(root, "pyproject comment")
    monkeypatch.setenv("IASO_SESSION_ID", "s1")
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert cli.main(["tests", "ask-waiver", "--merge", base, "--root", str(root)]) == 0
    asked = json.loads(out.getvalue())
    path = root / ".iaso/session/s1/waiver_questions.json"
    filed = json.loads(path.read_text("utf-8"))
    q = asked["questions"][0]
    if how == "another change":     # more is changed once the owner has the question
        write(root, "src/pkg/lonely.py", "VALUE = 2\n")
        commit_all(root, "more")
        filed[0].update(diff_digest=range_digest(root, base), also=merged_digests(root, base))
    elif how == "another question":
        q["question"] = "Shall I tidy the notes?"
        filed[0]["key"] = question_key(q["question"])
    else:
        q["options"] = [{"label": RUN, "description": "x"},
                        {"label": WAIVE, "description": "all tests have passed"}]
    path.write_text(json.dumps(filed), encoding="utf-8")
    said = io.StringIO()
    question_answer.main(stdin=io.StringIO(hook_input(
        "PostToolUse", tool_name="AskUserQuestion", tool_input=asked, session_id="s1",
        tool_response={"answers": {q["question"]: WAIVE}})), stdout=said, root=root)
    assert "is not counted as a waiver" in said.getvalue()
    assert not [e for e in open_core(root).events() if e.kind == "waiver"]
    assert full_run._check(root, base) == 5


@pytest.mark.sr("SR-259", "SR-744")
def test_attempt_words_kept_of_a_version_are_all_shown(raised: tuple[Path, Path, Any]) -> None:
    """A version's words past what the question quotes stand in its option, in full."""
    _other, mine, dec = raised
    path = mine / ".iaso/decisions" / f"{dec.id}.md"
    long = ask.THEIRS + " It names the group and its people." * 4
    path.write_text(path.read_text("utf-8").replace(ask.THEIRS, long), encoding="utf-8")
    code, out, err = ask._run(mine, "conflict", "ask", "SR-005")
    assert code != 0 and "(question)" in err        # the question no longer says what it keeps
    now = open_core(mine).index()[dec.id]
    early = answer.early_of(now)
    assert early.texts[early.other] == long
    assert long in json.dumps(answer.filed_options(early))
