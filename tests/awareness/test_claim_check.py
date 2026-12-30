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
from iaso.awareness.answer import EARLY_ASK
from iaso.hosts.claude_code import stop

ASK_OWNER = EARLY_ASK.split("{id}")[0]   # SR-259: the early ask names `iaso conflict ask`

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
    return str(data.get("systemMessage") or data.get("reason") or "")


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
    # the stop never blocks for it: the owner's text counts no question (SR-363), and the card
    # reaches the agent tagged for the owner to settle (SR-265, SR-295)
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
    assert any('"relay checks": ask the owner now, in this turn' in line for line in result.lines)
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
    assert 'over "relay checks": ask the owner now, in this turn' in _clarify(mine)
    requirement(mine, "SR-005", "relay checks", OURS, feature="FEAT-002")
    lines, cards = _turn(mine, hook_input)
    # the read-back's conflict and the stop's claim of it are handed over once
    assert len(early_asks(cards, THEIRS)) == 1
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


@pytest.mark.parametrize("who", ["s1", "s2", ""])
def test_where_nobody_is_asked_only_the_change_itself_tells_the_agent_to_decide(
        who: str, tmp_path: Path, hook_input: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """In a checkout several sessions share: no turn's end says it to one that can't act on it,
    and it is counted once."""
    from iaso import levels

    path = levels.machine_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("preset: trial\n", encoding="utf-8")
    _other, mine = _lanes(tmp_path)
    _start_turn(mine)
    if who:
        monkeypatch.setenv("IASO_SESSION_ID", who)
        said = "\n".join([*change(mine, OURS).lines, _clarify(mine)])
        monkeypatch.delenv("IASO_SESSION_ID")
        assert "Decide it yourself" in said and "ask the owner" not in said, said
    else:       # a landing, or a file a command wrote
        requirement(mine, "SR-005", "relay checks", OURS, feature="FEAT-002")
    told = "".join(_turn(mine, hook_input)[1] for _ in range(2))
    assert "says something else" not in told and ASK_OWNER not in told, told
    monkeypatch.setattr(levels, "SESSION", "")
    assert levels.counts(mine)["ask.version"] == {"warn": 1, "different": 1}


def test_another_sessions_conflict_is_not_asked_here(
        tmp_path: Path, hook_input: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _other, mine = _lanes(tmp_path)
    _start_turn(mine)
    monkeypatch.setenv("IASO_SESSION_ID", "s2")
    change(mine, OURS)
    monkeypatch.delenv("IASO_SESSION_ID")
    assert not early_asks(_turn(mine, hook_input)[1])
