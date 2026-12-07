"""R17: the early intent-conflict check runs wherever a branch's claim is written, not only
in ``iaso capture`` (SR-081 EX-11). Another branch claiming the same record at another
version raises the decision once and shows its card, so the owner's "keep feat-x's" is
recorded whatever tool wrote the record. One test per entry point that writes a claim: a
direct edit then the stop hook, ``iaso new`` then the stop hook, capture, and the clarify
read-back followed by an edit (and its card answered before any edit)."""

from __future__ import annotations

import contextlib
import io
import json
import time
from pathlib import Path
from typing import Any

import pytest

from awareness.gitrepo import add_worktree, requirement
from awareness.scenario import change, setup
from iaso import cli
from iaso.api import open_core
from iaso.hosts.claude_code import stop
from iaso.understand.summary import ASK_OWNER

pytestmark = pytest.mark.sr("SR-259")
THEIRS = "A relay pins the stated group, named by its title."
OURS = "A relay pins only the records the owner's words affirm."


def _later() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 5))


def _lanes(tmp_path: Path) -> tuple[Path, Path]:
    """feat-x captured its version of SR-005 (its claim); feat-y starts from main."""
    main, other = setup(tmp_path)
    change(other, THEIRS)
    return other, add_worktree(main, tmp_path / "wt-y", "feat-y")


def _start_turn(root: Path, session: str = "s1") -> None:
    path = root / ".iaso" / "session" / session / "turn.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"turn_start": time.time() - 0.5,
                                "prompt_digest": "sha256:" + "a" * 64, "asked": {}}),
                    encoding="utf-8")


def _stop(root: Path, hook_input: Any, *, active: bool = False) -> str:
    out = io.StringIO()
    payload = hook_input("Stop", session_id="s1", stop_hook_active=active)
    assert stop.main(stdin=io.StringIO(payload), stdout=out, root=root, verify=None,
                     unjudged=None) == 0
    text = out.getvalue()
    if not text.strip():
        return ""
    data = json.loads(text)
    if data.get("reason"):   # SR-259: a block's reason is the agent's to read, not the owner's
        notes = root / ".iaso" / "session" / "s1" / "agent_notes.json"
        kept = json.loads(notes.read_text("utf-8")) if notes.exists() else []
        notes.write_text(json.dumps([*kept, str(data["reason"])]), encoding="utf-8")
    return str(data.get("systemMessage") or "")


def agent_channel(root: Path, session: str = "s1") -> str:
    """SR-266, SR-295: what the stop queued for the agent (the cards in full, each the owner
    must settle tagged for the agent to ask), taken once."""
    path = root / ".iaso" / "session" / session / "agent_notes.json"
    notes = json.loads(path.read_text("utf-8")) if path.exists() else []
    path.unlink(missing_ok=True)
    return "\n\n".join(str(n) for n in notes)


def _turn(root: Path, hook_input: Any) -> tuple[list[str], str]:
    """The stop hook's two passes: the owner's iaso lines (SR-265, SR-363: never the card
    nor a count of it) and the agent's channel of the last pass (the card in full)."""
    lines = [_stop(root, hook_input)]
    first = agent_channel(root)
    lines.append(_stop(root, hook_input, active=True))
    return [line for line in lines if line], "\n\n".join(
        c for c in (first, agent_channel(root)) if c)


def _decisions(root: Path) -> list[Any]:
    return [r for r in open_core(root).index().values() if r.kind == "decision"]


def _answer(root: Path, ref: str, take: str = "feat-x") -> int:
    """The owner's own terminal answers the card."""
    return cli.main(["conflict", "choose", ref, "--take", take, "--root", str(root)])


def early_asks(reply: str, theirs: str = "") -> list[str]:
    """The early conflicts the stop hook hands the agent to ask the owner, both versions by
    branch (SR-259, SR-295; DEC-384: no card draws them), naming ``theirs`` when given."""
    return [line for line in reply.splitlines()
            if line.startswith(ASK_OWNER) and "Branch " in line and theirs in line]


def _assert_asked_and_answered(root: Path, lines: list[str], cards: str, record: str) -> None:
    # the owner's text counts no question (SR-363); the turn that wrote it holds the stop until
    # the agent asks it, both versions by branch (SR-259, DEC-742)
    assert lines == [], lines
    assert ASK_OWNER in cards, cards
    assert early_asks(cards), cards
    [dec] = _decisions(root)
    assert dec.fields.get("matters") is True
    assert _answer(root, record) == 0
    dec = open_core(root).index()[dec.id]
    assert dec.fields["chosen"] == "feat-x's version"
    assert open_core(root).status([dec.id])[dec.id].confirmation == "confirmed"


def test_direct_edit_then_stop_hook(tmp_path: Path, hook_input: Any) -> None:
    """feat-y edits SR-005's file by hand: the stop hook claims it, finds feat-x's claim
    at another version, raises the decision and shows the card."""
    _other, mine = _lanes(tmp_path)
    _start_turn(mine)
    requirement(mine, "SR-005", "relay checks", OURS, feature="FEAT-002")
    lines, cards = _turn(mine, hook_input)
    _assert_asked_and_answered(mine, lines, cards, "SR-005")


def test_iaso_new_then_stop_hook(tmp_path: Path, hook_input: Any,
                                  monkeypatch: pytest.MonkeyPatch) -> None:
    """``iaso new`` writes a requirement in FEAT-002, which feat-x claims; the backend
    judges it contradictory: the stop hook raises the decision and shows the card."""
    import iaso.judgment as judgment
    from iaso.contracts import Judgment

    class Contradicts:
        name = "judge"

        def contradiction(self, prompt: str, record: Any) -> Any:
            return Judgment(action="contradiction", subject=record.id, verdict="contradicts",
                            confidence=0.9, tier="accept", backend="judge:test",
                            fingerprint="f")

    monkeypatch.setattr(judgment, "get_backend", lambda core, hook: Contradicts())
    _other, mine = _lanes(tmp_path)
    _start_turn(mine)
    with contextlib.redirect_stdout(io.StringIO()):
        assert cli.main(["new", "requirement", "--title", "relay names", "--feature",
                         "FEAT-002", "--statement", "A relay never pins a group by its "
                         "title.", "--root", str(mine)]) == 0
    [new] = [r.id for r in open_core(mine).index().values()
             if r.kind == "requirement" and r.title == "relay names"]
    lines, cards = _turn(mine, hook_input)
    _assert_asked_and_answered(mine, lines, cards, new)


def test_capture(tmp_path: Path, hook_input: Any) -> None:
    _other, mine = _lanes(tmp_path)
    _start_turn(mine)
    result = change(mine, OURS)
    assert any('"relay checks" comes back at the end of this turn' in line for line in result.lines)
    lines, cards = _turn(mine, hook_input)
    assert early_asks(cards, THEIRS), cards
    [dec] = _decisions(mine)
    assert _answer(mine, dec.id) == 0
    assert open_core(mine).index()[dec.id].fields["chosen"] == "feat-x's version"
    assert lines == [], lines                     # SR-363: no question count


def _clarify(root: Path) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert cli.main(["clarify", "change SR-005 relay checks so only the affirmed "
                         "records are pinned", "--root", str(root)]) == 0
    return out.getvalue()


def test_clarify_then_edit(tmp_path: Path, hook_input: Any) -> None:
    """The read-back card first (nothing written), then a direct edit: the stop hook raises
    the decision once, and the owner's "keep feat-x's" records it."""
    _other, mine = _lanes(tmp_path)
    _start_turn(mine)
    assert 'over "relay checks" comes back at the end of this turn' in _clarify(mine)
    requirement(mine, "SR-005", "relay checks", OURS, feature="FEAT-002")
    lines, cards = _turn(mine, hook_input)
    # the read-back's conflict and the stop's claim of it are handed over once
    assert len(set(early_asks(cards, THEIRS))) == 1
    _assert_asked_and_answered(mine, lines, cards, "SR-005")


def test_clarify_card_answered_before_any_edit(tmp_path: Path, hook_input: Any) -> None:
    """The owner answers the read-back card at once, before anything is written: the
    decision is raised from the card the owner saw and holds the owner's pick."""
    _other, mine = _lanes(tmp_path)
    _start_turn(mine)
    _clarify(mine)
    line = _stop(mine, hook_input)                # a turn that changed no file
    assert line == "", line                       # SR-363: no question count
    cards = agent_channel(mine)
    assert early_asks(cards, THEIRS), cards
    assert _decisions(mine) == []
    assert _answer(mine, "SR-005") == 0
    [dec] = _decisions(mine)
    assert dec.fields["chosen"] == "feat-x's version"
    assert open_core(mine).status([dec.id])[dec.id].confirmation == "confirmed"


def _block(root: Path, hook_input: Any, *, active: bool = False) -> str:
    out = io.StringIO()
    payload = hook_input("Stop", session_id="s1", stop_hook_active=active)
    assert stop.main(stdin=io.StringIO(payload), stdout=out, root=root, verify=None,
                     unjudged=None) == 0
    text = out.getvalue()
    return str(json.loads(text).get("reason") or "") if text.strip() else ""


def _owner_answered(root: Path, answer: str, *, branch: str = "feat-x",
                    title: str = "", theirs: str = THEIRS, ours: str = OURS,
                    **more: Any) -> None:
    """The owner's answer through the question tool, as its hook logs it: by default the
    question asked word for word as the stop hook gave it (``early.question``)."""
    from iaso.present.owner_text import EARLY_QUESTION

    asked = EARLY_QUESTION.format(branch=branch, theirs=theirs, ours=ours)
    open_core(root).log_append("events", "question-answer", {
        "session": "s1", "via": "question-tool", "answer": answer, **more,
        "question": f"{title}: {asked}" if title else asked})


def test_writing_turn_holds_until_the_owner_is_asked(tmp_path: Path, hook_input: Any) -> None:
    """DEC-742: the write goes ahead, and the end of that turn holds the stop with the ask,
    both versions by branch, until the question tool asked it."""
    _other, mine = _lanes(tmp_path)
    _start_turn(mine)
    requirement(mine, "SR-005", "relay checks", OURS, feature="FEAT-002")
    assert early_asks(_block(mine, hook_input), THEIRS)
    assert early_asks(_block(mine, hook_input, active=True), THEIRS)   # still not asked
    _owner_answered(mine, "keep feat-x's")
    assert not early_asks(_block(mine, hook_input, active=True))


def test_the_hold_lets_go_after_its_limit(tmp_path: Path, hook_input: Any) -> None:
    _other, mine = _lanes(tmp_path)
    _start_turn(mine)
    requirement(mine, "SR-005", "relay checks", OURS, feature="FEAT-002")
    holds = [_block(mine, hook_input, active=n > 0) for n in range(4)]
    assert [bool(early_asks(h)) for h in holds] == [True, True, True, False]
    assert early_asks(agent_channel(mine), THEIRS)   # let go: the ask waits for the next prompt


def test_agent_cannot_record_an_owner_pick_nobody_gave(tmp_path: Path,
                                                       hook_input: Any) -> None:
    """SR-259: with no question-tool answer behind it, neither ``iaso decide`` nor capture
    records the owner's pick of a side; the owner's answer then lets it through."""
    _other, mine = _lanes(tmp_path)
    _start_turn(mine)
    requirement(mine, "SR-005", "relay checks", OURS, feature="FEAT-002")
    _turn(mine, hook_input)
    [dec] = _decisions(mine)
    err = io.StringIO()
    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
        assert cli.main(["decide", "--supersede", dec.id, "--chosen", "feat-x's version",
                         "--root", str(mine)]) == 3
        assert cli.main(["decide", "--question", "which relay", "--chosen",
                         "feat-x's version", "--decides", "SR-005", "--root", str(mine)]) == 3
        doc = tmp_path / "doc.json"
        doc.write_text(json.dumps({"updates": [{"id": dec.id, "chosen": "feat-x's version"}]}),
                       encoding="utf-8")
        assert cli.main(["capture", "--file", str(doc), "--root", str(mine)]) == 3
    assert "choose nothing yourself" in err.getvalue()
    assert [d.id for d in _decisions(mine)] == [dec.id]
    assert open_core(mine).index()[dec.id].fields["chosen"] == "feat-y's version"
    _owner_answered(mine, "keep feat-x's")
    with contextlib.redirect_stdout(io.StringIO()):
        assert cli.main(["decide", "--supersede", dec.id, "--chosen", "feat-x's version",
                         "--root", str(mine)]) == 0


def _edited(tmp_path: Path) -> Path:
    _other, mine = _lanes(tmp_path)
    _start_turn(mine)
    requirement(mine, "SR-005", "relay checks", OURS, feature="FEAT-002")
    return mine


@pytest.mark.parametrize("answer", [
    {"via": None},                                  # a plain-text reading, not the tool
    {"non_answer": True},
    {"branch": "feat-xy"},                          # another branch whose name holds feat-x
    {"theirs": "Names are checked by a list.", "ours": "Names are checked by a regex.",
     "title": "pin names"},                         # a question about another record
])
def test_only_this_conflicts_tool_answer_lets_the_hold_go(tmp_path: Path, hook_input: Any,
                                                          answer: dict[str, Any]) -> None:
    mine = _edited(tmp_path)
    assert early_asks(_block(mine, hook_input), THEIRS)
    _owner_answered(mine, "keep feat-x's", **answer)
    assert early_asks(_block(mine, hook_input, active=True), THEIRS)


def test_a_read_back_turn_holds_too(tmp_path: Path, hook_input: Any) -> None:
    """A turn that changed no file (the read-back's conflict) holds the stop as well."""
    _other, mine = _lanes(tmp_path)
    _start_turn(mine)
    _clarify(mine)
    assert early_asks(_block(mine, hook_input), THEIRS)
    _owner_answered(mine, "keep feat-x's")
    assert not early_asks(_block(mine, hook_input, active=True))


def _decide(root: Path, *args: str) -> tuple[int, str]:
    err = io.StringIO()
    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
        code = cli.main(["decide", *args, "--root", str(root)])
    return code, err.getvalue()


def _raised(tmp_path: Path, hook_input: Any) -> tuple[Path, Any]:
    mine = _edited(tmp_path)
    _turn(mine, hook_input)
    [dec] = _decisions(mine)
    return mine, dec


@pytest.mark.parametrize("chosen", ["keep theirs", "use feat-x text"])
def test_a_free_text_pick_is_refused(tmp_path: Path, hook_input: Any, chosen: str) -> None:
    mine, dec = _raised(tmp_path, hook_input)
    assert _decide(mine, "--supersede", dec.id, "--chosen", chosen)[0] == 3
    assert _decide(mine, "--question", "which relay", "--chosen", chosen,
                   "--decides", "SR-005")[0] == 3
    # another question about the record names no side: not this conflict's to refuse
    assert _decide(mine, "--question", "how are names checked", "--chosen",
                   "by a regular expression", "--decides", "SR-005")[0] == 0


def test_a_plain_text_or_earlier_answer_backs_nothing(tmp_path: Path,
                                                      hook_input: Any) -> None:
    mine = _edited(tmp_path)
    _owner_answered(mine, "keep feat-x's")          # before the conflict was raised
    time.sleep(1.1)
    _turn(mine, hook_input)
    [dec] = _decisions(mine)
    _owner_answered(mine, "keep feat-x's", via=None)    # plain text, after it
    assert _decide(mine, "--supersede", dec.id, "--chosen", "feat-x's version")[0] == 3


def test_a_settled_conflict_refuses_nothing(tmp_path: Path, hook_input: Any) -> None:
    mine, dec = _raised(tmp_path, hook_input)
    assert _answer(mine, dec.id, "feat-x") == 0       # the owner's own terminal settles it
    assert _decide(mine, "--question", "how are the two combined", "--chosen",
                   "both, combined", "--decides", "SR-005")[0] == 0


def test_a_question_naming_the_record_by_title_lets_the_hold_go(tmp_path: Path,
                                                                 hook_input: Any) -> None:
    mine = _edited(tmp_path)
    assert early_asks(_block(mine, hook_input), THEIRS)
    _owner_answered(mine, "keep feat-x's", theirs="(one)", ours="(two)", title="relay checks")
    assert not early_asks(_block(mine, hook_input, active=True))


def _tool_answer(root: Path, label: str, description: str = "", question: str = "") -> str:
    """The owner picks ``label`` in the question tool, asked word for word as the stop hook
    gave it (``early.question``) unless ``question``, through the real question-answer hook."""
    from iaso.hosts.claude_code import question_answer
    from iaso.present.owner_text import EARLY_QUESTION

    asked = {"questions": [{"question": question or EARLY_QUESTION.format(
                                branch="feat-x", theirs=THEIRS, ours=OURS),
                            "header": "relay checks", "multiSelect": False,
                            "options": [{"label": label, "description": description},
                                        {"label": "Other", "description": "something else"}]}]}
    payload = {"session_id": "s1", "cwd": str(root), "hook_event_name": "PostToolUse",
               "tool_name": "AskUserQuestion", "tool_input": asked,
               "tool_response": {**asked, "answers": {asked["questions"][0]["question"]: label}}}
    out = io.StringIO()
    question_answer.main(stdin=io.StringIO(json.dumps(payload)), stdout=out, root=root)
    return out.getvalue()


@pytest.mark.parametrize(("label", "description"), [
    ("keep feat-x's", ""),
    ("Pin the stated group", "feat-x's version"),         # the option's own words name it
    ("A relay pins the stated group", ""),               # the pick quotes that version
    ("feat-x's version", "its wording only, not both combined"),   # the label decides
])
def test_the_owners_tool_answer_settles_the_decision(tmp_path: Path, hook_input: Any,
                                                     label: str, description: str) -> None:
    """SR-259 EX-5: the owner's pick in the question tool is recorded as the decision, and
    the other branch's next line, status and brief name the decision and its answer."""
    other, mine = _lanes(tmp_path)
    _start_turn(mine)
    requirement(mine, "SR-005", "relay checks", OURS, feature="FEAT-002")
    _turn(mine, hook_input)
    [dec] = _decisions(mine)
    said = _tool_answer(mine, label, description)
    assert "your answer is recorded" in said, said
    dec = open_core(mine).index()[dec.id]
    assert dec.fields["chosen"] == "feat-x's version"
    assert open_core(mine).status([dec.id])[dec.id].confirmation == "confirmed"
    from iaso.awareness.lines import raised_lines

    [line] = [ln for _s, _st, ln in raised_lines(open_core(other))]
    assert f"({dec.id})" in line and "feat-x's version" in line, line
    for command in (["status"], ["brief"]):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main([*command, "--root", str(other)])
        assert f"({dec.id})" in out.getvalue(), (command, out.getvalue())


def test_a_tool_answer_naming_no_side_records_nothing(tmp_path: Path, hook_input: Any) -> None:
    _other, mine = _lanes(tmp_path)
    _start_turn(mine)
    requirement(mine, "SR-005", "relay checks", OURS, feature="FEAT-002")
    _turn(mine, hook_input)
    [dec] = _decisions(mine)
    assert "names neither version" in _tool_answer(mine, "not sure yet")
    assert open_core(mine).index()[dec.id].fields["chosen"] == dec.fields["chosen"]


def _raised_dec(tmp_path: Path, hook_input: Any) -> tuple[Path, Path, Any]:
    other, mine = _lanes(tmp_path)
    _start_turn(mine)
    requirement(mine, "SR-005", "relay checks", OURS, feature="FEAT-002")
    _turn(mine, hook_input)
    [dec] = _decisions(mine)
    return other, mine, dec


def test_another_question_naming_the_branch_settles_nothing(tmp_path: Path,
                                                             hook_input: Any) -> None:
    _other, mine, dec = _raised_dec(tmp_path, hook_input)
    said = _tool_answer(mine, "Rebase onto feat-x",
                        question="feat-x also changed SR-005 relay checks; rebase onto it first?")
    assert said == "" or "recorded" not in said, said
    assert open_core(mine).index()[dec.id].fields["chosen"] == dec.fields["chosen"]


def test_no_message_on_file_says_so_and_records_nothing(tmp_path: Path,
                                                        hook_input: Any) -> None:
    _other, mine, dec = _raised_dec(tmp_path, hook_input)
    turn = mine / ".iaso" / "session" / "s1" / "turn.json"
    turn.write_text(json.dumps({"turn_start": time.time() - 1}), encoding="utf-8")
    assert "could not be recorded" in _tool_answer(mine, "keep feat-x's")
    assert open_core(mine).index()[dec.id].fields["chosen"] == dec.fields["chosen"]


def test_the_brief_keeps_its_cap_with_a_raised_decision(tmp_path: Path,
                                                        hook_input: Any) -> None:
    from iaso.present import api

    other, _mine, dec = _raised_dec(tmp_path, hook_input)
    for cap in (3, 30):
        lines = api.brief(open_core(other), max_lines=cap)
        assert len(lines) <= cap, lines
        assert any(f"({dec.id})" in line for line in lines), lines
