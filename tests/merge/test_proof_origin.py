"""SR-721: what settles a proof the merge owes (the evaluator's yes, the owner's yes) counts, like
an approval, with iaso's receipt on this machine or once the shared main branch holds it. An entry
of the right shape that a script wrote settles nothing, and the merge and the push name it."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from merge_helpers import commit, git, repin_all, reword, write
from test_proof_owed_251bc353 import _feat

from iaso import levels, log, ownerstore
from iaso.api import open_core
from iaso.boundary import merge_report, premerge
from iaso.capture import proof
from iaso.understand import testchange

SRS = pytest.mark.sr("SR-721")


@pytest.fixture
def owed(repo: Path) -> Path:
    """A branch whose reworded requirement is shown working and waits for the evaluator."""
    _feat(repo)
    reword(repo)
    write(repo, "proof/run.txt", "$ run\nit printed 3\n")
    proof.set_plan(open_core(repo), "SR-001", "run it", "command", evaluator=True)
    repin_all(repo)
    proof.set_evidence(open_core(repo), "SR-001", "proof/run.txt", "it printed the sum",
                       passed=True)
    repin_all(repo)
    commit(repo, "reword SR-001\n\nSR: SR-001")
    return repo


def _script_writes(repo: Path, kind: str, payload: dict) -> str:
    """The entry, as iaso would write it, with no receipt; its path."""
    entry = {"v": 1, "kind": kind, "at": "2027-12-31T00:00:00Z", "marker": "none",
             "payload": payload, "prev": None}
    digest = log.entry_digest(entry)
    path = f".iaso/log/{kind}/20271231T000000.000001Z-{digest[7:15]}.json"
    write(repo, path, json.dumps({**entry, "digest": digest}) + "\n")
    git(repo, "add", "-A", "-f")
    git(repo, "commit", "-q", "--no-verify", "-m", "a script's entry\n\nSR: SR-001")
    return path


def _proof_payload(repo: Path, kind: str) -> dict:
    record = open_core(repo).index()["SR-001"]
    at = str(proof.evidence_of(record).get("at"))
    return {"record": "SR-001", "hash": record.hash, **{
        proof.VERIFIED: {"evidence_at": at, "where": "proof/run.txt"},
        "proof-confirmed": {"evidence_at": at, "answer": proof.YES},
        proof.SANDBOX_ALLOWED: {}}[kind]}


def _owes(repo: Path) -> list[str]:
    return [p["id"] for p in proof.unconfirmed_proofs(open_core(repo), ["SR-001"])]


@SRS
@pytest.mark.parametrize("hints_only", [False, True])
@pytest.mark.parametrize("kind", ownerstore.PROVES)
def test_a_proof_a_script_wrote_settles_nothing_and_is_named(
        owed: Path, monkeypatch: pytest.MonkeyPatch, kind: str, hints_only: bool) -> None:
    if hints_only:
        monkeypatch.setattr(levels, "level", lambda name, *a, **k: levels.BLOCK
                            if name in levels.FIXED else levels.WARN)
    assert _owes(owed) == ["SR-001"]
    path = _script_writes(owed, kind, _proof_payload(owed, kind))
    assert _owes(owed) == ["SR-001"]
    report = merge_report(open_core(owed), "main", run_full=False)
    [line] = report.owner_holds
    assert path in line and "SR-001" in line and "has no proof of origin" in line
    assert "forged" not in line and ("evaluate proof SR-001" if kind == proof.VERIFIED
                                     else "iaso proof SR-001 --ask") in line
    assert report.exit == 1
    assert "proofs with no proof of origin" in premerge.owner_lines(report)[0]
    main = git(owed, "rev-parse", "main").strip()
    assert premerge.owner_holds(owed, main, starts=[main], copy=False) == [line]      # a push
    # taken out as the line says, it holds nothing any more, and the proof is still owed
    git(owed, "rm", "-q", path)
    git(owed, "commit", "-q", "--no-verify", "-m", "take it out\n\nSR: SR-001")
    assert premerge.owner_holds(owed, main) == []


@SRS
@pytest.mark.parametrize("kind", ownerstore.PROVES)
def test_it_counts_once_the_shared_main_branch_holds_it(owed: Path, kind: str) -> None:
    """Real ones from another machine, or from before iaso kept receipts."""
    _script_writes(owed, kind, _proof_payload(owed, kind))
    main = git(owed, "rev-parse", "main").strip()
    git(owed, "update-ref", "refs/remotes/origin/main", "HEAD")
    assert _owes(owed) == [] and premerge.owner_holds(owed, main) == []


@SRS
def test_what_iaso_wrote_itself_holds_nothing(owed: Path) -> None:
    proof.record_verdict(open_core(owed), "SR-001", "verified", "it works", "proof/run.txt")
    repin_all(owed)
    commit(owed, "the evaluator's yes\n\nSR: SR-001")
    assert _owes(owed) == []
    assert premerge.owner_holds(owed, git(owed, "rev-parse", "main").strip()) == []


@SRS
def test_an_evaluators_no_is_not_undone_by_a_yes_a_script_wrote(owed: Path) -> None:
    proof.record_verdict(open_core(owed), "SR-001", "not verified", "it failed", "proof/run.txt")
    _script_writes(owed, proof.VERIFIED, _proof_payload(owed, proof.VERIFIED))
    core = open_core(owed)
    assert proof.evaluator_said_no(core, core.index()["SR-001"])


@pytest.mark.sr("SR-721", "SR-207")
def test_a_judges_reading_of_a_test_change_needs_its_receipt_too(owed: Path) -> None:
    """Without one it is not believed: the judge reads the change again."""
    payload = {"key": ["t", "a", "b"], "subject": "t", "verdict": "real", "probability": 0.99,
               "final": True, "level": "", "state": "", "reason": "needed"}
    _script_writes(owed, testchange.VERDICT_KIND, payload)
    assert testchange.verdicts(open_core(owed)) == {}
    open_core(owed).log_append("events", testchange.VERDICT_KIND, payload)     # the hook's receipt
    assert testchange.verdicts(open_core(owed))["t", "a", "b"]["real"]
