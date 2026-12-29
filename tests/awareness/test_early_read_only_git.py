"""report-b9061526, report-7127f6e6: a capture that conflicts with another branch, in a shell
that cannot write ``.git`` (Codex's sandbox). Iaso's Codex hook reserves IDs between commands
(``ids.serve``) and the turn's end runs outside the sandbox: nothing is written twice, the
question is asked, and one decision holds it."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from awareness.test_claim_check import (
    OURS,
    THEIRS,
    _decisions,
    _lanes,
    _start_turn,
    _turn,
    early_asks,
)
from awareness.test_conflict_ask import _owner_picks, _run
from iaso import ids
from iaso.api import open_core
from iaso.awareness import inflight

pytestmark = [
    pytest.mark.sr("SR-259"),
    pytest.mark.skipif(os.name == "nt" or getattr(os, "geteuid", lambda: 1)() == 0,
                       reason="needs a user whom file modes stop")]
AGAIN = "run the same command again"


class Sandbox:
    """``mine``'s shell as Codex runs it: iaso's hook first, then the command, .git read-only."""

    def __init__(self, main: Path, mine: Path) -> None:
        self.main, self.mine = main, mine

    def _writable(self, on: bool) -> None:
        for path in [self.main / ".git", *(self.main / ".git").rglob("*")]:
            mode = path.stat().st_mode
            path.chmod(mode | 0o200 if on else mode & ~0o222)

    def run(self, *args: str) -> tuple[int, str, str]:
        ids.serve(self.main)
        self._writable(False)
        try:
            return _run(self.mine, *args)
        finally:
            self._writable(True)

    def capture(self, doc: dict[str, Any]) -> tuple[int, str]:
        path = self.mine.parent / "doc.json"
        path.write_text(json.dumps(doc), encoding="utf-8")
        code, out, err = self.run("capture", "--file", str(path))
        return code, out + err

    def records(self) -> dict[str, str]:
        return {p.stem: p.read_text("utf-8")
                for p in (self.mine / ".iaso").glob("*s/[A-Z]*-*.md")}


@pytest.fixture
def shell(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Sandbox:
    monkeypatch.setenv("IASO_SESSION_ID", "s1")
    _other, mine = _lanes(tmp_path)
    _start_turn(mine)
    return Sandbox(tmp_path / "main", mine)


def _raised(root: Path) -> list[dict[str, Any]]:
    """The conflicts feat-y's claims name, as every other branch reads them."""
    _oid, register = inflight.read(root, allow_git=True)
    return [c for claim in register["claims"] if claim["branch"] == "feat-y"
            for c in claim["conflicts"]]


DOC = {"intent": {"quote": "pin less", "readback": "Pin only what is affirmed"},
       "requirements": [{"title": "Pins are listed", "statement": "Every pin is listed"}],
       "updates": [{"id": "SR-005", "statement": OURS}]}


def test_a_known_conflict_has_its_decisions_id_before_the_first_record(
        shell: Sandbox, hook_input: Any) -> None:
    before = shell.records()
    code, said = shell.capture(DOC)
    assert code == 2 and AGAIN in said, said
    assert shell.records() == before
    code, said = shell.capture(DOC)                       # the same command again
    assert code == 0 and AGAIN not in said, said
    assert "ask the owner now, in this turn" in said, said
    new = sorted(set(shell.records()) - set(before))
    assert [i.split("-")[0] for i in new] == ["DEC", "INT", "SR"], new

    code, out, err = shell.run("conflict", "ask", "SR-005")
    assert code == 0, err
    [question] = json.loads(out)["questions"]
    assert THEIRS in question["question"] and OURS in question["question"]

    # the turn's end records the claim the capture could not, with the decision it raised
    _lines, cards = _turn(shell.mine, hook_input)
    assert early_asks(cards, THEIRS), cards
    [dec] = _decisions(shell.mine)
    assert [(c["dec"], c["state"]) for c in _raised(shell.mine)] == [(dec.id, "proposed")]


def test_an_answer_given_in_the_same_turn_is_not_asked_again(
        shell: Sandbox, hook_input: Any) -> None:
    update = {"intent": "INT-001", "updates": [{"id": "SR-005", "statement": OURS}]}
    assert shell.capture(update)[0] == 2
    assert shell.capture(update)[0] == 0
    [question] = json.loads(shell.run("conflict", "ask", "SR-005")[1])["questions"]
    assert "your answer is recorded" in _owner_picks(shell.mine, question, "both, combined")
    update["updates"][0]["statement"] = f"{THEIRS} {OURS}"
    code, said = shell.capture(update)
    assert code == 0 and "the owner settled it" in said and "ask the owner now" not in said, said
    _lines, cards = _turn(shell.mine, hook_input)
    assert not early_asks(cards), cards
    [dec] = _decisions(shell.mine)
    assert [(c["dec"], c["state"], c["chosen"]) for c in _raised(shell.mine)] == [
        (dec.id, "confirmed", "both, combined")]


def test_a_conflict_judged_after_the_write_never_asks_for_the_capture_again(
        shell: Sandbox, hook_input: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Whether a new requirement contradicts feat-x is judged once it is written: the capture
    says so, and the command it names raises the decision."""
    import iaso.judgment as judgment
    from iaso.contracts import Judgment

    class Contradicts:
        name = "judge"

        def contradiction(self, statement: str, record: Any) -> Judgment:
            return Judgment(action="contradiction", subject=record.id, verdict="contradicts",
                            confidence=0.9, tier="accept", backend="judge:test",
                            fingerprint="f")

    monkeypatch.setattr(judgment, "get_backend", lambda core, hook: Contradicts())
    doc = {"intent": "INT-001", "requirements": [
        {"title": "relay names", "statement": "A relay never pins a group by its title.",
         "feature": "FEAT-002"}]}
    before = shell.records()
    assert shell.capture(doc)[0] == 2
    assert shell.records() == before
    code, said = shell.capture(doc)
    [new] = set(shell.records()) - set(before)
    assert code == 0 and AGAIN not in said, said
    assert "do not run this capture again" in said and f"`iaso conflict ask {new}`" in said, said

    code, out, err = shell.run("conflict", "ask", new)
    assert code == 0, err
    assert "never pins a group" in json.loads(out)["questions"][0]["question"]
    _turn(shell.mine, hook_input)
    [dec] = _decisions(shell.mine)
    assert set(shell.records()) - set(before) == {new, dec.id}
    assert [c["dec"] for c in _raised(shell.mine)] == [dec.id]
    assert open_core(shell.mine).status([dec.id])[dec.id].confirmation == "proposed"
