"""R17: a merge-time intent conflict between the two versions the owner already chose between
at capture is settled by that answer, never asked again (SR-077 EX-11, EX-12).

One test per entry point that meets the conflict: the record merge driver with git's
pre-merge-commit hook (the quick merge check), ``iaso merge-check`` and /iaso conflicts
(the card), and the owner's pick on the merge-time card, which answers an early decision
still waiting so the merge check never asks it a second time."""

from __future__ import annotations

import io
import sys
from pathlib import Path
from typing import Any

import pytest
from mergedriver.mdhelpers import (
    commit_all,
    install_driver,
    make_repo,
    parse,
    run_git,
)

from awareness.scenario import capture
from iaso import cli
from iaso.api import open_core

pytestmark = [pytest.mark.sr("SR-259"), pytest.mark.sr("SR-260")]
SR = ".iaso/requirements/SR-005.md"
OURS = "A relay pins only the records the owner's words affirm."
THEIRS = "A relay pins the stated group, named by its title."


def _write(root: Path, record_id: str, title: str, **fields: Any) -> None:
    from awareness.gitrepo import write_record

    write_record(root, record_id, title, **fields)


def _lanes(tmp_path: Path) -> tuple[Path, Path]:
    """main and worktree feat-x, the driver and the quick merge check installed; feat-x
    captures its version of SR-005 (its claim), then main captures another: the early
    conflict is raised on main."""
    from iaso.boundary.premerge import install_hook

    main = make_repo(tmp_path / "main")
    install_driver(main)
    install_hook(main, sys.executable)
    _write(main, "FEAT-002", "intent capture", description="capture")
    _write(main, "INT-001", "relay intent", quote="relay", readback="relay")
    _write(main, "SR-005", "relay checks", feature="FEAT-002",
           statement="A relay pins every stated record.")
    commit_all(main, "records")
    other = tmp_path / "wt-x"
    run_git(main, "worktree", "add", "-q", "-b", "feat-x", str(other))
    capture(other, {"intent": "INT-001", "updates": [{"id": "SR-005", "statement": THEIRS}]})
    capture(main, {"intent": "INT-001", "updates": [{"id": "SR-005", "statement": OURS}]})
    return main, other


def _decision(root: Path) -> Any:
    [dec] = [r for r in open_core(root).index().values() if r.kind == "decision"]
    return dec


def _commit_lanes(main: Path, other: Path) -> None:
    from iaso.approvals import approve
    from iaso.capture import proof

    # reworded on feat-x, so it owes a proof; agreed as post-merge, it does not hold the merge
    proof.set_plan(open_core(other), "SR-005", "see it", "live-session", True,
                    post_reason="only main loads it")
    approve(open_core(other), ["SR-005"])
    # no SR trailer: SR-005 is touched by its record, and delivers nothing to prove (DEC-256)
    commit_all(other, "feat-x's relay")
    commit_all(main, "main's relay\n\nSR: SR-005")


def _answered(tmp_path: Path, take: str) -> tuple[Path, Path, str]:
    main, other = _lanes(tmp_path)
    dec = _decision(main)
    assert cli.main(["conflict", "choose", dec.id, "--take", take, "--root", str(main)]) == 0
    from iaso.approvals import approve

    approve(open_core(main), ["INT-001", "SR-005"])
    _commit_lanes(main, other)
    return main, other, dec.id


def test_merge_hook_applies_the_earlier_answer(tmp_path: Path) -> None:
    """git merge: the quick check settles SR-005 with the owner's answer (feat-x's
    version) and stages it; git wrote the commit's tree before the hook, so the merge is
    held once and "finish the merge" records the answer. Nothing is asked again."""
    from iaso.boundary.premerge import check

    main, _other, dec = _answered(tmp_path, "feat-x")
    merged = run_git(main, "merge", "--no-edit", "feat-x", check=False)
    output = merged.stdout + merged.stderr
    assert merged.returncode != 0, output
    assert "as you answered before work began" in output
    assert 'say "finish the merge"' in output
    assert "Conflict IC-" not in output and "Say:" not in output
    resolutions = [e.payload for e in open_core(main).log_read("events",
                                                               ["conflict-resolution"])]
    assert [(r["by"], r["decision"]) for r in resolutions] == [("owner-decision", dec)]
    assert run_git(main, "diff", "--name-only", "--", ".iaso").stdout == ""  # all staged
    assert check(open_core(main), "merge").exit == 0                # "finish the merge"
    run_git(main, "commit", "-q", "--no-edit")
    data = parse(run_git(main, "show", f"HEAD:{SR}").stdout)[0]
    assert data["statement"] == THEIRS and "conflict" not in data


def test_merge_card_and_conflicts_show_the_earlier_answer(tmp_path: Path) -> None:
    """Without the hook (``--no-verify``): the card says it is already answered, and
    /iaso conflicts settles it."""
    main, _other, _dec = _answered(tmp_path, "main")
    run_git(main, "merge", "--no-edit", "--no-verify", "--no-commit", "feat-x", check=False)
    from iaso.mergedriver.conflicts import conflict_card, open_conflicts

    core = open_core(main)
    [conflict] = open_conflicts(core)
    card = "\n".join(conflict_card(core, conflict))
    assert "Already answered by you before work began: main's version" in card
    assert "Say:" not in card
    out = io.StringIO()
    import contextlib

    with contextlib.redirect_stdout(out):
        assert cli.main(["conflicts", "--root", str(main)]) == 0
    assert "now holds main's version, as you answered before work began" in out.getvalue()
    assert open_conflicts(open_core(main)) == ()
    assert parse((main / SR).read_text(encoding="utf-8"))[0]["statement"] == OURS


def test_merge_check_lists_no_answered_question(tmp_path: Path) -> None:
    from iaso.boundary.premerge import check

    main, _other, dec = _answered(tmp_path, "feat-x")
    run_git(main, "merge", "--no-edit", "--no-verify", "--no-commit", "feat-x", check=False)
    report = check(open_core(main), "merge")
    assert report.intent_conflicts == ()
    assert dec not in [r["id"] for r in report.unconfirmed]
    assert any("as you answered before work began" in line for line in report.lines)


def test_merge_card_answer_answers_the_waiting_decision(tmp_path: Path, monkeypatch) -> None:
    """The early decision was never answered: the merge-time card is the one question
    (the merge check does not list the decision beside it), and its answer answers the
    decision too."""
    from iaso.boundary.premerge import check
    main, other = _lanes(tmp_path)
    dec = _decision(main).id
    from iaso.approvals import approve

    approve(open_core(main), ["INT-001", "SR-005"])
    _commit_lanes(main, other)
    run_git(main, "merge", "--no-edit", "--no-verify", "--no-commit", "feat-x", check=False)
    report = check(open_core(main), "merge")
    assert [c["record"] for c in report.intent_conflicts] == ["SR-005"]
    assert dec not in [r["id"] for r in report.unconfirmed]
    assert cli.main(["conflict", "choose", "IC-001", "--take", "feat-x",
                     "--root", str(main)]) == 0
    core = open_core(main)
    assert core.index()[dec].fields["chosen"] == "feat-x's version"
    assert core.status([dec])[dec].confirmation == "confirmed"


def _conflict(root: Path, name: str, ours: Any, theirs: Any) -> None:
    """SR-005 holds an open merge conflict on the one field ``name``."""
    from iaso.capture.records import rewrite

    core = open_core(root)
    rewrite(core, core.index()["SR-005"], {"conflict": {
        "id": "IC-001", "base": "sha256:b", "ours": {"label": "main", "hash": "sha256:o"},
        "theirs": {"label": "feat-x", "hash": "sha256:t"},
        "fields": {name: {"base": None, "ours": ours, "theirs": theirs}}, "merged": []}})


def _pick(root: Path, take: str) -> None:
    assert cli.main(["conflict", "choose", "IC-001", "--take", take, "--root", str(root)]) == 0


def test_a_proof_only_pick_answers_no_question_about_the_words(tmp_path: Path) -> None:
    """report-f446af11: the pick was about the proof; the decision chooses between words."""
    main, _other = _lanes(tmp_path)
    dec = _decision(main)
    _conflict(main, "proof", {"plan": "a", "kind": "tests"}, {"plan": "b", "kind": "tests"})
    _pick(main, "feat-x")
    after = _decision(main)
    assert after.hash == dec.hash
    assert open_core(main).status([dec.id])[dec.id].confirmation != "confirmed"


def test_a_later_pick_never_rewrites_an_answered_decision(tmp_path: Path) -> None:
    """report-f446af11: an answered decision edited since is unconfirmed, not unanswered."""
    from iaso.capture.records import rewrite

    main, _other = _lanes(tmp_path)
    dec = _decision(main).id
    assert cli.main(["conflict", "choose", dec, "--take", "main", "--root", str(main)]) == 0
    core = open_core(main)
    rewrite(core, core.index()[dec], {"rationale": "edited since the answer"})
    before = _decision(main)
    assert open_core(main).status([dec])[dec].confirmation != "confirmed"
    _conflict(main, "statement", OURS, THEIRS)
    _pick(main, "feat-x")
    assert _decision(main).hash == before.hash
    assert _decision(main).fields["chosen"] == "main's version"


COMBINED = ("A relay pins only the records the owner's words affirm, in the stated group "
            "named by its title.")
LATER = "A relay pins the records of the stated group, named by its title or its id."
REQUEST = "relay the ok of the group"


def _both(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, str]:
    """main and feat-x as ``_lanes`` leaves them, and the owner's logged answer "both, combined"
    to the question iaso asked on main (its digest)."""
    from capture.capture_helpers import log_prompt

    from awareness.test_conflict_ask import _asked, _owner_picks

    monkeypatch.setenv("IASO_SESSION_ID", "s1")
    main, other = _lanes(tmp_path)
    log_prompt(main, REQUEST, session="s1")
    [question] = _asked(main)["questions"]
    said = _owner_picks(main, question, "both, combined")
    [answer] = [e.digest for e in open_core(main).events() if e.kind == "question-answer"]
    assert "answer_links" in said and answer in said    # the agent is told how to tie the text
    return main, other, answer


def _reword(root: Path, statement: str, answer: str = "") -> None:
    """A capture rewords SR-005; with ``answer`` it says that the words carry out that answer."""
    from iaso.capture.capture import capture as run
    from iaso.normalize import sha256_text

    links = {"answer_links": [{"source": answer, "target": "SR-005", "point": "both"}]}
    run(open_core(root), {"intent": "INT-001",
                          "updates": [{"id": "SR-005", "statement": statement}],
                          **(links if answer else {})}, prompt_digest=sha256_text(REQUEST))


def _merge(main: Path, other: Path) -> tuple[list[str], str]:
    """feat-x is merged into main: the records the merge check asks about, and what SR-005 says."""
    from iaso.approvals import approve
    from iaso.boundary.premerge import check

    approve(open_core(main), ["INT-001", "SR-005"])
    _commit_lanes(main, other)
    run_git(main, "merge", "--no-edit", "--no-verify", "--no-commit", "feat-x", check=False)
    report = check(open_core(main), "merge")
    return ([c["record"] for c in report.intent_conflicts],
            parse((main / SR).read_text(encoding="utf-8"))[0]["statement"])


@pytest.mark.parametrize("writer", ["main", "feat-x"])
def test_the_combined_text_settles_the_merge(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, writer: str) -> None:
    """report-9144ab96: the owner answered "both, combined" and either branch wrote that text;
    the other one still holds the words they answered about: nothing is asked again."""
    main, other, answer = _both(tmp_path, monkeypatch)
    _reword(main if writer == "main" else other, COMBINED, answer)
    assert _merge(main, other) == ([], COMBINED)
    [done] = open_core(main).log_read("events", ["conflict-resolution"])
    assert (done.payload["by"], done.payload["decision"]) == ("owner-decision",
                                                              _decision(main).id)


def test_an_edit_that_is_not_the_combined_text_is_still_asked(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    main, other, _answer = _both(tmp_path, monkeypatch)
    _reword(main, LATER)
    assert _merge(main, other)[0] == ["SR-005"]


def test_a_later_edit_of_the_combined_text_is_still_asked(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    main, other, answer = _both(tmp_path, monkeypatch)
    _reword(main, COMBINED, answer)
    _reword(main, LATER)
    assert _merge(main, other)[0] == ["SR-005"]


def test_the_other_side_changed_after_the_answer_is_still_asked(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    main, other, answer = _both(tmp_path, monkeypatch)
    _reword(main, COMBINED, answer)
    _reword(other, LATER)
    assert _merge(main, other)[0] == ["SR-005"]


def test_one_sides_own_words_are_never_the_combined_text(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The answer linked to a version it was about combines nothing: still asked."""
    main, other, answer = _both(tmp_path, monkeypatch)
    _reword(main, OURS, answer)
    assert _merge(main, other)[0] == ["SR-005"]
