"""SR-472 (INT-146): a proof the owner checks by hand is a guided check: one script, what
working and failure look like, and only their yes releases it."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso.api import open_core
from iaso.capture import proof
from iaso.capture.records import CaptureError
from iaso.evaluate import proofcheck

pytestmark = pytest.mark.sr("SR-472")

SR = "---\nid: SR-001\ntitle: Thing\nstatement: The thing works.\n---\n"
SCRIPT = "checks/thing.sh"


@pytest.fixture
def root(repo: Path, write_record) -> Path:
    write_record(repo, SR)
    proof.set_plan(open_core(repo), "SR-001", "run the thing", "command")
    (repo / "checks").mkdir()
    (repo / SCRIPT).write_text("echo thing\n", encoding="utf-8")
    return repo


def _offer(root: Path) -> dict:
    proof.set_guided(open_core(root), "SR-001", SCRIPT, "it prints thing", "nothing prints")
    return proof.ask(open_core(root), "SR-001", "s")["questions"][0]


def _answer(root: Path, question: dict, label: str) -> None:
    core = open_core(root)
    tag = proof.confirmation(core, "SR-001", question["question"],
                             [o["label"] for o in question["options"]])
    if label == proof.YES:     # the question-answer hook shares only a yes
        core.log_append("events", "proof-confirmed", {**tag, "answer": label})


def _owed(root: Path) -> tuple[list, list]:
    core = open_core(root)
    return (proof.not_shown(core, ["SR-001"]), proof.unconfirmed_proofs(core, ["SR-001"]))


def test_the_owner_gets_one_command_and_three_answers(root: Path) -> None:
    asked = _offer(root)
    assert f"bash {SCRIPT}" in asked["question"]
    assert "it prints thing" in asked["question"] and "nothing prints" in asked["question"]
    assert [o["label"] for o in asked["options"]] == [proof.YES, proof.NO, proof.COULDNT_RUN]


def test_only_a_yes_releases_done_and_the_merge(root: Path) -> None:
    asked = _offer(root)
    for label in (proof.NO, proof.COULDNT_RUN):
        _answer(root, asked, label)
        assert all(_owed(root))
    _answer(root, asked, proof.YES)
    assert _owed(root) == ([], [])


@pytest.mark.parametrize("change", ["script", "words"])
def test_the_yes_ends_when_the_script_or_the_words_change(root: Path, change: str) -> None:
    _answer(root, _offer(root), proof.YES)
    path = root / SCRIPT if change == "script" else next(
        (root / ".iaso" / "requirements").glob("SR-001*"))
    path.write_text(path.read_text(encoding="utf-8").replace("thing", "other"),
                    encoding="utf-8")
    assert all(_owed(root))


def test_no_guided_check_after_not_verified(root: Path) -> None:
    proof.record_verdict(open_core(root), "SR-001", "not verified", "broken", "checks")
    with pytest.raises(CaptureError, match="not verified"):
        _offer(root)


def _evaluated(root: Path, check: str) -> list[str]:
    def run(tree, name, subject, **kw):
        return proofcheck.Verdict(name, "could not check", "ran out of time", Path(),
                                  check=check, expect="it prints thing", failure="silence")

    proof.set_plan(open_core(root), "SR-001", None, None, None, True)   # the evaluator picked
    return proofcheck.lines(proofcheck.evaluate_proofs(open_core(root), ["SR-001"], run=run))


def test_the_evaluators_script_is_kept_and_offered(root: Path) -> None:
    line, = _evaluated(root, "echo thing\n")
    kept, = (root / ".iaso" / "proofs").glob("*-check.sh")
    assert kept.read_text(encoding="utf-8") == "echo thing\n"
    assert f"--guided {kept.relative_to(root).as_posix()}" in line and "--ask" in line


def test_without_a_script_the_agent_writes_it_and_the_merge_waits(root: Path) -> None:
    line, = _evaluated(root, "")
    assert "it left no script" in line and "The merge waits" in line
    assert all(_owed(root))
