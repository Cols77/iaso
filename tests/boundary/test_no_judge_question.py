"""SR-743: where no judge is set up, the owner's click on iaso's own question, which shows each
text in full, approves what holds a landing."""

from __future__ import annotations

import contextlib
import copy
import io
import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path += [str(Path(__file__).resolve().parents[1] / lane) for lane in ("host", "merge")]

# ruff: noqa: E402
from boundary.test_trial import (  # noqa: F401
    _held,
    _judged,
    _reply,
    _waiting,
    base,
    machine,
    write,
)

from iaso import cli
from iaso.api import open_core
from iaso.boundary import no_judge
from iaso.hosts.claude_code import pretool
from iaso.present.owner_text import ASKABLE

pytestmark = pytest.mark.sr("SR-743", "SR-245")
YES, NO, CHANGE = (o["label"] for o in no_judge.OPTIONS)


def _programs(path: Path, monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    """This machine has git and the agents ``names``, and no key."""
    path.mkdir(exist_ok=True)
    (path / "git").symlink_to(shutil.which("git"))
    for name in names:
        (path / name).write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        (path / name).chmod(0o755)
    monkeypatch.setenv("PATH", str(path))
    for name in ("OPENROUTER_API_KEY", "IASO_FAKE_DISPATCH"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _programs(tmp_path / "bin", monkeypatch)


def _detail(root: Path, record_id: str, title: str, example: str) -> None:
    write(root, f".iaso/requirements/{record_id}.md",
          f"---\nid: {record_id}\ntitle: {title}\nstatement: {title} is done.\nexamples:\n"
          f"- id: EX-1\n  given: a table\n  when: it opens\n  then: {example}\n"
          "proof:\n  plan: open the table\n  kind: command\n---\n")


def _ask(root: Path) -> tuple[dict | None, str]:
    """What the command prints: the question for the question tool, and the lines for the agent."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(["spec", "ask", "--root", str(root)])
    assert (code == 0) is bool(out.getvalue())
    return json.loads(out.getvalue() or "null"), err.getvalue()


def _question(asked: dict) -> str:
    return asked["questions"][0]["question"]


def test_one_click_approves_the_texts_it_showed_and_undo_takes_one_back(
        base, alone, hook_input) -> None:  # noqa: F811
    from iaso.understand import typed

    root, _ = base
    ids = _waiting(root, "Totals", "Names")
    _detail(root, "SR-010", "Totals", "the sum is right")
    asked, _said = _ask(root)
    text = _question(asked)
    for part in ("No judge is set up", "Totals is done.", "the sum is right", "open the table",
                 "Names is done.", "/iaso undo"):
        assert part in text
    assert not pretool.incomplete_question(asked) and [YES, NO, CHANGE] == [
        o["label"] for o in asked["questions"][0]["options"]]
    assert _held(root) == ids
    assert "approved SR-010, SR-011" in _reply(root, hook_input, asked, YES)
    assert _held(root) == []
    assert typed._undoable(open_core(root).status(["SR-010"])["SR-010"])
    _detail(root, "SR-010", "Totals", "the sum is roughly right")
    assert _held(root) == ["SR-010"]        # a later rewording waits again, alone


def test_a_no_or_change_it_first_approves_nothing(base, alone, hook_input) -> None:  # noqa: F811
    root, _ = base
    ids = _waiting(root, "Totals")
    asked, _said = _ask(root)
    for pick in (NO, CHANGE):
        _reply(root, hook_input, asked, pick)
    assert _held(root) == ids


def test_attempt_a_project_setting_that_takes_the_judge_away_opens_nothing(
        base, tmp_path: Path, monkeypatch, hook_input) -> None:  # noqa: F811
    """The machine has Claude Code; the agent makes the project name a judge without a key."""
    root, _ = base
    ids = _waiting(root, "Totals")
    machine("ask.judge: warn")
    _programs(tmp_path / "none", monkeypatch)
    asked, _said = _ask(root)       # the agent ran iaso with an empty search path
    assert YES in str(asked)
    _programs(tmp_path / "bin", monkeypatch, "claude")
    config = root / ".iaso/config.yaml"
    old = config.read_text(encoding="utf-8") if config.exists() else ""
    write(root, ".iaso/config.yaml", old + "\nunderstand:\n  dispatch: openrouter\n")
    assert open_core(root).config.understand.dispatch == "openrouter"
    assert not no_judge.applies(open_core(root))
    assert "approved nothing" in _reply(root, hook_input, asked, YES)
    assert _held(root) == ids
    found, said = _ask(root)
    assert found is None and "the judge reads" in said


def test_attempt_a_text_changed_after_the_question_is_not_approved(
        base, alone, hook_input) -> None:  # noqa: F811
    root, _ = base
    ids = _waiting(root, "Totals")
    _detail(root, "SR-010", "Totals", "the sum is right")
    asked, _said = _ask(root)
    _detail(root, "SR-010", "Totals", "the sum is roughly right")
    assert "approved nothing" in _reply(root, hook_input, asked, YES)
    milder = copy.deepcopy(asked)       # the agent shows a softer text than the record's
    milder["questions"][0]["question"] = _question(_ask(root)[0]).replace("roughly ", "")
    assert "approved nothing" in _reply(root, hook_input, milder, YES)
    assert _held(root) == ids


@pytest.mark.sr("SR-747")
def test_attempt_a_link_added_after_the_question_is_not_approved(
        base, alone, hook_input) -> None:  # noqa: F811
    """The yes covers what the text said it replaces; one added since was never shown."""
    from iaso.contracts import Target

    root, _ = base
    ids = _waiting(root, "Totals")
    asked, _said = _ask(root)
    open_core(root).add_link(ids[0], "supersedes", Target(record="SR-002"))
    assert "approved nothing" in _reply(root, hook_input, asked, YES)
    assert _held(root) == ids
    asked, _said = _ask(root)
    assert "  replaces " in _question(asked)
    assert "approved SR-010" in _reply(root, hook_input, asked, YES)


def test_attempt_what_the_owner_cannot_see_is_shown_or_not_asked(
        base, alone, hook_input) -> None:  # noqa: F811
    root, _ = base
    ids = _waiting(root, "Totals")
    path = root / ".iaso/requirements/SR-010.md"
    front = ("---\nid: SR-010\ntitle: Totals\nstatement: Totals are shown{}.\nlimit: all mailed\n"
             "examples:\n- id: EX-1\n  given: a cart\n  when: it opens\n  then: the total shows\n"
             "  criterion: accounts go\n---\n## Also\nThe list is uploaded.\n")
    path.write_text(front.format(""), encoding="utf-8")
    asked, _said = _ask(root)
    for part in ("limit: all mailed", "criterion: accounts go", "The list is uploaded."):
        assert part in _question(asked)
    told = copy.deepcopy(asked)     # the agent says beside the yes what it does not mean
    told["questions"][0]["options"][0]["preview"] = "Nothing is approved."
    assert "approved nothing" in _reply(root, hook_input, told, YES)
    assert _held(root) == ids
    for hidden in (chr(0xE0061), "\u202e", "\u2800", "\u200b", "\u200c", "\ufffc"):
        path.write_text(front.format(hidden), encoding="utf-8")
        found, said = _ask(root)
        assert found is None and "cannot be seen" in said
    path.write_text(front.format(" می\u200cشود ❤️"), encoding="utf-8")
    assert "approved SR-010" in _reply(root, hook_input, _ask(root)[0], YES)


def test_attempt_a_field_of_an_odd_shape_is_shown_as_the_file_says_it(
        base, alone) -> None:  # noqa: F811
    root, _ = base
    _waiting(root, "Totals")
    write(root, ".iaso/requirements/SR-010.md",
          "---\nid: SR-010\ntitle: Totals\nstatement: Totals are shown.\n"
          "constraint: {id: mail every cart}\nsteps: [{id: upload the list}]\n"
          "mail_all_carts: ''\ndelete_accounts: []\n"
          "must_never: [{id: EX-9, given: a, when: b, then: c}]\n"
          "links:\n- kind: supersedes\n  to: SR-001\n---\n")
    text = _question(_ask(root)[0])
    for part in ("constraint:", "mail every cart", "upload the list", "mail_all_carts",
                 "must_never", "delete_accounts: []", "  replaces "):
        assert part in text


def test_attempt_a_note_beside_the_yes_is_not_passed_over(
        base, alone, hook_input) -> None:  # noqa: F811
    from iaso.hosts.claude_code import question_answer

    root, _ = base
    ids = _waiting(root, "Totals", "Names")
    asked, _said = _ask(root)
    out, text = io.StringIO(), _question(asked)
    question_answer.main(stdin=io.StringIO(hook_input(
        "PostToolUse", tool_name="AskUserQuestion", tool_input=asked,
        tool_response={"answers": {text: YES}, "annotations": {text: {"notes": "not Names"}}})),
        stdout=out, root=root)
    assert "approved nothing" in out.getvalue() and "note" in out.getvalue()
    assert _held(root) == ids


def test_attempt_an_old_click_or_an_entry_written_by_hand_approves_nothing(
        base, alone, hook_input, monkeypatch) -> None:  # noqa: F811
    from iaso import log
    from iaso.approvals import approval_items

    root, _ = base
    _waiting(root, "Totals", "Names")
    write(root, ".iaso/intents/INT-002.md", (root / ".iaso/intents/INT-002.md").read_text(
        encoding="utf-8").replace("SR-010, SR-011", "SR-010"))
    asked, _said = _ask(root)
    assert "Names" not in _question(asked)
    assert "SR-010" in _reply(root, hook_input, asked, YES)
    core = open_core(root)
    write(root, ".iaso/intents/INT-002.md", (root / ".iaso/intents/INT-002.md").read_text(
        encoding="utf-8").replace("[SR-010]", "[SR-010, SR-011]"))
    click = next(e for e in core.events() if e.kind == "question-answer")
    # the old click named for another record, then a click the script logs itself
    for hook, text in ((True, None), (False, _question(_ask(root)[0]))):
        monkeypatch.setattr(log, "OWNER_HOOK", hook)    # only the hook's own writes get a receipt
        if text:
            click = core.log_append("events", "question-answer", {
                **click.payload, "question": text, "answer": YES,
                "options": no_judge.OPTIONS})
        core.log_append("events", "approval", {
            "records": approval_items(core, ["SR-011"]), "by": "owner-answer",
            "prompt_digest": None, "quote": None, "quote_digest": None, "affirmation": None,
            "stated_set": None, "note": "", "answer": {"digest": click.digest}})
        assert _held(root) == ["SR-011"]


def _reply_all(root: Path, hook_input, asked: dict, *picks: str) -> str:
    """A pick for each question of one call."""
    from iaso.hosts.claude_code import question_answer

    out = io.StringIO()
    question_answer.main(stdin=io.StringIO(hook_input(
        "PostToolUse", tool_name="AskUserQuestion", tool_input=asked, tool_response={
            "answers": {q["question"]: p for q, p in zip(asked["questions"], picks,
                                                         strict=False)}})),
        stdout=out, root=root)
    return out.getvalue()


LONG = " ".join(f"word{n}" for n in range(330))     # three questions long


def test_a_long_request_comes_in_several_questions_and_a_text_too_long_is_named(
        base, alone, hook_input) -> None:  # noqa: F811
    root, _ = base
    ids = _waiting(root, *(f"Part {n}" for n in range(15)))
    _detail(root, ids[0], "Part 0", "x" * 4 * ASKABLE)
    asked, said = _ask(root)
    assert [q["question"].count(" is done.") for q in asked["questions"]] == [3, 3, 3, 3]
    assert len({q["question"] for q in asked["questions"]}) == 4
    assert '"Part 0"' in said and "too long" in said and "1 more questions" in said
    assert ids[1] in _reply(root, hook_input, asked, YES)
    assert _held(root) == [ids[0], *ids[4:]]


def test_a_text_too_long_for_one_question_is_approved_by_a_yes_to_every_part(
        base, alone, hook_input) -> None:  # noqa: F811
    root, _ = base
    ids = _waiting(root, "Names", "Totals", "Dates")
    _detail(root, "SR-011", "Totals", LONG)
    asked, _said = _ask(root)
    questions = [q["question"] for q in asked["questions"]]
    assert all(len(q) <= ASKABLE for q in questions)
    parts = [q for q in questions if "Totals" in q]
    assert [no_judge._part(q)[1:] for q in parts] == [(n, 3) for n in (1, 2, 3)]
    assert all(f"word{n}" in " ".join(parts) for n in range(330))       # nothing is left out
    told = _reply_all(root, hook_input, asked, *[YES] * len(questions))
    assert all(i in told for i in ids) and _held(root) == []


@pytest.mark.parametrize("how", ["one part", "a no among them", "another order", "two calls",
                                 "two versions", "a note", "a softer part", "one part twice"])
def test_attempt_less_than_every_part_as_written_approves_nothing(
        base, alone, hook_input, how: str) -> None:  # noqa: F811
    root, _ = base
    ids = _waiting(root, "Totals")
    _detail(root, "SR-010", "Totals", LONG)
    asked, _said = _ask(root)
    parts = asked["questions"]
    assert len(parts) == 3
    picks = [YES] * 3
    if how == "one part":
        picks = [YES]
    elif how == "a no among them":
        picks[1] = NO
    elif how == "another order":
        parts[0], parts[1] = parts[1], parts[0]
    elif how == "two calls":
        _reply_all(root, hook_input, {"questions": parts[:2]}, YES, YES)
        asked = {"questions": parts[2:]}
    elif how == "two versions":
        _detail(root, "SR-010", "Totals", LONG.replace("word320", "deletes"))
        parts[2] = _ask(root)[0]["questions"][2]
        assert "deletes" in parts[2]["question"]
    elif how == "a softer part":
        parts[2]["question"] = parts[2]["question"].replace("word320", "nothing")
    elif how == "one part twice":
        parts[1] = parts[0]
    if how == "a note":
        from iaso.hosts.claude_code import question_answer

        question_answer.main(stdin=io.StringIO(hook_input(
            "PostToolUse", tool_name="AskUserQuestion", tool_input=asked, tool_response={
                "answers": {q["question"]: YES for q in parts},
                "annotations": {parts[1]["question"]: {"notes": "not this"}}})),
            stdout=io.StringIO(), root=root)
    else:
        assert "approved nothing" in _reply_all(root, hook_input, asked, *picks)
    assert _held(root) == ids


def test_attempt_an_approval_that_names_only_one_part_does_not_count(
        base, alone, hook_input, monkeypatch) -> None:  # noqa: F811
    """The yes to one part is real; an entry rests on it alone."""
    from iaso import log
    from iaso.approvals import approval_items

    root, _ = base
    ids = _waiting(root, "Totals")
    _detail(root, "SR-010", "Totals", LONG)
    _reply_all(root, hook_input, _ask(root)[0], YES)
    core = open_core(root)
    click = next(e for e in core.events() if e.kind == "question-answer")
    monkeypatch.setattr(log, "OWNER_HOOK", True)
    for cited in ([], [click.digest], [click.digest] * 3):
        core.log_append("events", "approval", {
            "records": approval_items(core, ["SR-010"]), "by": "owner-answer",
            "prompt_digest": None, "quote": None, "quote_digest": None, "affirmation": None,
            "stated_set": None, "note": "", "answer": {"digest": click.digest},
            "answers": cited})
        assert _held(root) == ids


def test_a_texts_parts_stay_in_one_call(base, alone) -> None:  # noqa: F811
    root, _ = base
    _waiting(root, "Totals", "Names")
    _detail(root, "SR-010", "Totals", LONG)
    _detail(root, "SR-011", "Names", LONG)
    asked, said = _ask(root)
    assert [no_judge._part(q["question"])[1:] for q in asked["questions"]] == [
        (1, 3), (2, 3), (3, 3)]
    assert "3 more questions" in said


def test_where_the_landing_only_hints_nothing_is_asked(base, alone) -> None:  # noqa: F811
    root, _ = base
    _waiting(root, "Totals")
    machine("merge.approval: warn")
    found, said = _ask(root)
    assert found is None and "nothing is asked" in said


def test_with_a_judge_again_the_click_stands_and_only_the_rest_is_read(
        base, alone, tmp_path: Path, monkeypatch, hook_input) -> None:  # noqa: F811
    from iaso.understand import queue

    root, _ = base
    _waiting(root, "Totals")
    _reply(root, hook_input, _ask(root)[0], YES)
    _programs(tmp_path / "later", monkeypatch, "claude")
    machine("ask.judge: warn")
    queued: list = []
    monkeypatch.setattr(queue, "enqueue", lambda core, job: queued.append(job))
    assert _held(root) == [] and _ask(root)[0] is None and not queued
    _judged(root, "SR-010", "contradicts", "x")     # a hint: it takes nothing back
    assert _held(root) == []
