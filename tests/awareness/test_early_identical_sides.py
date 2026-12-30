"""report-72f2dfc9: the early question shows what differs, and a claimed version that says
what main says is not other work."""

from __future__ import annotations

from pathlib import Path

import pytest

from awareness.gitrepo import commit_all, run_git
from awareness.scenario import capture, change, setup
from iaso.api import open_core
from iaso.awareness import answer, early, inflight

pytestmark = pytest.mark.sr("SR-259")

_SR005 = ".iaso/requirements/SR-005.md"


def _then(root: Path, then: str) -> None:
    capture(root, {"intent": "INT-001", "updates": [{"id": "SR-005", "examples": [
        {"given": "a relay of SR-005", "when": "the owner says ok", "then": then}]}]})


def _questions(root: Path) -> list[str]:
    return [str(r.fields["question"]) for r in open_core(root).index().values()
            if r.kind == "decision"]


def test_question_shows_the_difference_outside_the_statement(tmp_path: Path) -> None:
    main, other = setup(tmp_path)
    _then(other, "the group is pinned")
    _then(main, "only the affirmed records are pinned")
    [question] = _questions(main)
    assert "the group is pinned" in question
    assert "only the affirmed records are pinned" in question


def test_the_options_show_the_difference_and_the_stored_words_stay_whole(tmp_path: Path) -> None:
    """What the owner is shown is kept beside each version's words, never in their place: the
    words tell later which version a branch still holds."""
    main, other = setup(tmp_path)
    _then(other, "the group is pinned")
    _then(main, "only the affirmed records are pinned")
    [dec] = [r for r in open_core(main).index().values() if r.kind == "decision"]
    assert dec.fields["early"]["texts"] == {
        b: "A relay pins every stated record." for b in ("feat-x", "main")}
    shown = "\n".join(early.card(answer.card_conflict(
        open_core(main), answer.find(open_core(main), dec.id))))
    assert "the group is pinned" in shown and "only the affirmed records" in shown
    for _ in range(2):                      # as asked, then once answered
        options = answer.filed_options(answer.early_of(open_core(main).index()[dec.id]))
        assert "the group is pinned" in options[0]["description"]
        assert "only the affirmed records are pinned" in options[1]["description"]
        answer.record_answer(open_core(main), answer.find(open_core(main), dec.id), "feat-x",
                             by="owner")
    assert "SR-005" in answer.superseded(open_core(main))


def test_one_slow_git_write_loses_no_conflict(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real, writes = inflight._git, []

    def git(root: Path, *args: str, stdin: bytes | None = None) -> tuple[int, bytes]:
        writes.extend(args[:1] if args[0] == "hash-object" else ())
        slow = args[0] == "hash-object" and len(writes) == 1
        return (1, b"") if slow else real(root, *args, stdin=stdin)     # as after a timeout

    main, other = setup(tmp_path)
    monkeypatch.setattr(inflight, "_git", git)
    _then(other, "the group is pinned")
    _then(main, "only the affirmed records are pinned")
    assert len(_questions(main)) == 1


def test_question_shows_a_difference_late_in_a_long_statement(tmp_path: Path) -> None:
    main, other = setup(tmp_path)
    long = "A relay pins the stated records. " * 12
    change(other, long + "Then the group is pinned.")
    change(main, long + "Then only the affirmed records are pinned.")
    [question] = _questions(main)
    assert "the group is pinned" in question
    assert "only the affirmed records are pinned" in question


@pytest.mark.parametrize("worktree", [True, False])
def test_a_claim_whose_branch_now_says_what_main_says_asks_nothing(
        tmp_path: Path, worktree: bool) -> None:
    """The claim's version is stale: the branch (never merged) since took main's words."""
    main, other = setup(tmp_path)
    change(other, "A relay pins the stated group.")
    final = "A relay pins only the affirmed records."
    for root, old in ((other, "A relay pins the stated group."),
                      (main, "A relay pins every stated record.")):
        file = root / _SR005                # not through a capture: the claim stays stale
        text = file.read_text(encoding="utf-8")
        assert old in text
        file.write_text(text.replace(old, final), encoding="utf-8")
        commit_all(root, "the same words")
    if not worktree:
        run_git(main, "worktree", "remove", "--force", str(other))
    change(main, "A relay pins only the affirmed records, at once.")
    assert _questions(main) == []


def test_a_claim_saying_what_main_says_under_another_hash_is_landed(tmp_path: Path) -> None:
    main, other = setup(tmp_path)
    change(other, "A relay pins the stated group.")

    def stale(data: dict) -> dict:
        data["claims"][0]["records"]["SR-005"]["hash"] = "sha256:other-bookkeeping"
        return data

    inflight.update(main, stale)
    (main / _SR005).write_text((other / _SR005).read_text(encoding="utf-8"), encoding="utf-8")
    commit_all(main, "landed by hand")
    _me, claims = inflight.others(open_core(main), allow_git=True)
    assert not any("SR-005" in (c.get("records") or {}) for c in claims)
