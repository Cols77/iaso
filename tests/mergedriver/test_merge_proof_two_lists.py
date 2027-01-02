"""report-83fa568e: the merge check tells a requirement the evaluator checked and did not
pass (with its reason) from one nobody has checked, also where the check only warns."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso import levels
from iaso.api import open_core
from iaso.boundary.premerge import check
from iaso.capture import proof
from mergedriver.mdhelpers import commit_all, ex, make_repo, record, run_git, write_record

pytestmark = pytest.mark.sr("SR-260")

REASON = "the second pin is never written"


def _requirements(root: Path, words: str) -> None:
    for rid, title in (("SR-001", "links pin both ends"), ("SR-002", "pins are listed")):
        write_record(root, record(rid, title, statement=f"{title}{words}.", examples=[ex(1)]))


@pytest.mark.parametrize("level", ["block", "warn"])
def test_the_merge_check_gives_the_reason_of_a_failed_check(tmp_path: Path, level: str) -> None:
    root = make_repo(tmp_path / "main")
    _requirements(root, "")
    commit_all(root, "requirements")
    feat = tmp_path / "feat"
    run_git(root, "worktree", "add", "-q", "-b", "feat-x", str(feat))
    _requirements(feat, ", always")     # both are changed intents, so both owe a proof
    commit_all(feat, "reword")
    proof.record_verdict(open_core(feat), "SR-001", "not verified", REASON, "https://x.test/run")
    commit_all(feat, "the evaluator's verdict")
    (root / "notes.txt").write_text("main side\n", encoding="utf-8")
    commit_all(root, "main side")
    machine = levels.machine_file()
    machine.parent.mkdir(parents=True, exist_ok=True)
    machine.write_text(f"merge.proof: {level}\n", encoding="utf-8")
    run_git(root, "merge", "--no-commit", "--no-ff", "--no-verify", "feat-x")

    text = "\n".join(check(open_core(root)).lines)

    lists = text.split("iaso: what holds it:")[0]       # the last lines name them again
    failed, unchecked = lists.split("not checked yet (1):")     # two counts, two lists
    assert "checked and not passed (1):" in failed and REASON in failed, text
    assert "links pin both ends" in failed and "links pin both ends" not in unchecked, text
    assert "pins are listed" in unchecked and "1 checked and not passed, 1 not checked yet" \
        in unchecked, text


@pytest.mark.sr("SR-706")
@pytest.mark.parametrize("level", ["silent", "off"])
def test_silent_only_counts_an_unshown_proof_and_off_does_not_look(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, level: str) -> None:
    """The evaluator, 2027-01-02: silent printed the finding, off looked for it all the same."""
    from iaso.boundary import premerge

    root = make_repo(tmp_path / "main")
    _requirements(root, "")
    commit_all(root, "requirements")
    run_git(root, "checkout", "-q", "-b", "feat-x")
    _requirements(root, ", always")
    commit_all(root, "reword")
    run_git(root, "checkout", "-q", "main")
    machine = levels.machine_file()
    machine.parent.mkdir(parents=True, exist_ok=True)
    machine.write_text(f"merge.proof: {level}\n", encoding="utf-8")
    read = []
    monkeypatch.setattr(premerge, "_behaviour_changed", lambda *a: read.append(a) or True)
    run_git(root, "merge", "--no-commit", "--no-ff", "--no-verify", "feat-x")

    report = check(open_core(root))

    text = "\n".join(report.lines)
    assert "links pin both ends" not in text and "merge.proof" not in text, text
    assert bool(read) is (level == "silent")
