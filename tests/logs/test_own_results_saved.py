"""In a work copy iaso commits its own conclusions itself, and nothing else: no forged entry, no
altered one, nothing of the agent's. Real git, a real work copy, two real processes."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from iaso import approvals, log, ownerstore, workcopy
from iaso.api import open_core
from iaso.boundary.landed import _records_only
from iaso.capture.proof import record_verdict
from logs.gitrepo import commit_all, run_git

TOKEN = "t" * 32
SR = ("---\nid: SR-001\ntitle: One\nstatement: s\nexamples:\n"
      "  - {id: EX-1, given: g, when: w, then: t}\n---\n")


@pytest.fixture
def copy(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A work copy on its own branch, and the token the session's worker holds there."""
    monkeypatch.setattr(log, "_WRITTEN", {})
    monkeypatch.setattr(log, "_RECORDS", {})
    monkeypatch.setattr(log, "OWNER_HOOK", False)
    (repo / ".iaso/requirements/SR-001.md").write_text(SR, encoding="utf-8")
    (repo / "code.txt").write_text("one\n", encoding="utf-8")
    commit_all(repo, "start")
    made = workcopy.make(repo, "fix", "x", {"session": "s"}, free_gb=100)
    lock = made / ".iaso/session/s/worker.lock"
    lock.parent.mkdir(parents=True)
    lock.write_text(json.dumps({"token": TOKEN}), encoding="utf-8")
    return made


def payload(root: Path) -> dict:
    return {"by": "auto-model", "session": "s", "prompt_digest": "sha256:" + "a" * 64,
            "records": approvals.approval_items(open_core(root), ["SR-001"])}


def judged(root: Path, monkeypatch: pytest.MonkeyPatch, kind: str = "approval") -> str:
    """What the worker writes; the repo-relative path of the entry."""
    monkeypatch.setenv("IASO_WORKER", TOKEN)
    entry = log.append(open_core(root).paths, "events", kind, payload(root) if kind == "approval"
                       else {**payload(root), "by": "owner-answer", "reason": "capture-error"})
    monkeypatch.delenv("IASO_WORKER")
    return f".iaso/log/{entry.name}"


def head(root: Path) -> str:
    return run_git(root, "rev-parse", "HEAD").stdout.strip()


def taken(root: Path, since: str) -> list[str]:
    return run_git(root, "diff", "--name-only", since, "HEAD").stdout.split()


@pytest.mark.sr("SR-704")
@pytest.mark.parametrize("kind", ["approval", "rejection"])
def test_what_the_judge_concluded_is_committed_and_the_agents_work_is_not(
        copy: Path, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    (copy / "code.txt").write_text("staged by the agent\n", encoding="utf-8")
    run_git(copy, "add", "code.txt")
    (copy / ".iaso/requirements/SR-001.md").write_text(SR + "more\n", encoding="utf-8")
    before, name = head(copy), judged(copy, monkeypatch, kind)
    assert log.commit_written() == []
    assert taken(copy, before) == [name]
    assert _records_only(copy, "HEAD", run_git(copy, "log", "-1", "--format=%s").stdout.strip())
    assert run_git(copy, "status", "--porcelain").stdout.splitlines() == [
        " M .iaso/requirements/SR-001.md", "M  code.txt"]
    run_git(copy, "commit", "-q", "--no-verify", "-m", "the agent's")
    assert taken(copy, before) == [name, "code.txt"]
    after = head(copy)
    assert log.commit_written(copy) == [] and head(copy) == after


@pytest.mark.sr("SR-704")
def test_a_verdict_of_the_evaluator_is_committed_whatever_it_says(
        copy: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for said in ("could not check", "not verified", "verified"):
        before = head(copy)
        record_verdict(open_core(copy), "SR-001", said, "seen", "https://example.com/run")
        assert log.commit_written() == []
        [name, *more] = taken(copy, before)
        assert name.split("/")[2] == {"could not check": "proof-unchecked"}.get(
            said, "proof-" + said.replace(" ", "-"))
        # SR-721: what another computer may count goes with its signature
        assert more == ([name + ".sig"] if said == "verified" and shutil.which("ssh-keygen")
                        else [])


@pytest.mark.sr("SR-704")
@pytest.mark.parametrize("way", ["written by a script", "changed after", "another one's digest",
                                 "written otherwise", "the owner's yes", "the owner's no",
                                 "an undo", "a false verdict"])
def test_a_forged_or_altered_entry_stays_unsaved(
        copy: Path, monkeypatch: pytest.MonkeyPatch, way: str) -> None:
    before = head(copy)
    real = copy / judged(copy, monkeypatch)
    raw = json.loads(real.read_text("utf-8"))
    core = open_core(copy)
    if way == "changed after":
        raw["payload"]["records"][0]["hash"] = "sha256:" + "0" * 64
        real.write_bytes(log.canonical_json(raw) + b"\n")
    elif way == "another one's digest":
        raw["at"] = "2030-01-01T00:00:00Z"
        real.write_bytes(log.canonical_json(raw) + b"\n")
    elif way == "written otherwise":
        real.write_text(json.dumps(raw, indent=1), encoding="utf-8")
    else:
        real.unlink()
        if way == "written by a script":
            raw["at"] = "2030-01-01T00:00:00Z"
            raw["digest"] = log.entry_digest(raw)
            real.write_bytes(log.canonical_json(raw) + b"\n")
        elif way == "a false verdict":
            core.log_append("events", "proof-verified", {"record": "SR-001"})
        else:       # with its receipt, even: they are the owner's to give
            kind = {"the owner's yes": "approval", "the owner's no": "rejection"}
            entry = core.log_append("events", kind.get(way, "revocation"), {
                **payload(copy), "by": "owner-words" if way == "the owner's no" else "owner"})
            ownerstore.record(copy, entry)
    assert log.commit_written(copy) == [] and head(copy) == before


@pytest.mark.sr("SR-704")
@pytest.mark.parametrize("busy", ["MERGE_HEAD", "rebase-merge", "no branch"])
def test_it_waits_for_a_merge_or_a_rebase_and_the_next_step_saves(
        copy: Path, monkeypatch: pytest.MonkeyPatch, busy: str) -> None:
    before = head(copy)
    folder = Path(run_git(copy, "rev-parse", "--absolute-git-dir").stdout.strip())
    if busy == "no branch":
        run_git(copy, "checkout", "-q", "--detach")
    else:
        (folder / busy).write_text(before + "\n", encoding="utf-8")
    name = judged(copy, monkeypatch)
    assert log.commit_written() == [] and head(copy) == before
    if busy == "no branch":
        run_git(copy, "checkout", "-q", "fix/x")
    else:
        (folder / busy).unlink()
    monkeypatch.setattr(log, "_WRITTEN", {})        # another process, which wrote nothing
    assert log.commit_written(copy) == [] and taken(copy, before) == [name]


@pytest.mark.sr("SR-704")
def test_two_steps_ending_at_once_lose_nothing(
        copy: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = head(copy)
    names = {judged(copy, monkeypatch) for _ in range(4)}
    said = "import sys; from iaso import log; print(log.commit_written(sys.argv[1]))"
    env = {**os.environ, "PYTHONPATH": str(Path(log.__file__).parents[1])}
    steps = [subprocess.Popen([sys.executable, "-c", said, str(copy)], env=env, text=True,
                              stdout=subprocess.PIPE) for _ in range(4)]
    assert {s.communicate(timeout=60)[0].strip() for s in steps} == {"[]"}
    assert set(taken(copy, before)) == names
    assert run_git(copy, "status", "--porcelain").stdout == ""


@pytest.mark.sr("SR-704")
def test_a_commit_the_agent_makes_meanwhile_is_kept(
        copy: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso import ownresults

    before, name, real = head(copy), judged(copy, monkeypatch), ownresults._git
    once = [True]

    def slow(root: Path, *args: str, **kw: object) -> str:
        if args[0] == "commit-tree" and once:
            once.clear()
            (copy / "code.txt").write_text("two\n", encoding="utf-8")
            run_git(copy, "commit", "-q", "--no-verify", "-a", "-m", "the agent's")
        return real(root, *args, **kw)

    monkeypatch.setattr(ownresults, "_git", slow)
    assert log.commit_written() == []
    assert taken(copy, before) == [name, "code.txt"]


@pytest.mark.sr("SR-704")
@pytest.mark.parametrize("since", ["iaso's own results", "code under the same subject"])
def test_a_test_run_still_counts_after_such_a_commit_and_after_no_other(
        copy: Path, monkeypatch: pytest.MonkeyPatch, since: str) -> None:
    """A run on the cloud began before the branch moved."""
    from iaso.boundary.fullrun import _evidence_tree

    core, tested = open_core(copy), run_git(copy, "rev-parse", "HEAD^{tree}").stdout.strip()
    if since == "iaso's own results":
        judged(copy, monkeypatch)
        assert log.commit_written() == []
    else:
        (copy / "code.txt").write_text("two\n", encoding="utf-8")
        run_git(copy, "commit", "-q", "--no-verify", "-a", "-m", log.RECORDS_SUBJECT)
    now = run_git(copy, "rev-parse", "HEAD^{tree}").stdout.strip()
    assert now != tested
    same = _evidence_tree(core, now) == _evidence_tree(core, tested)
    assert same is (since == "iaso's own results")
    assert _records_only(copy, "HEAD", log.RECORDS_SUBJECT) is same


@pytest.mark.sr("SR-704")
def test_iasos_title_on_an_agents_commit_opens_nothing(
        copy: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The agent gives its own commit the title of iaso's: code no requirement is named for,
    and an approval in the owner's name. Both are found as in any commit."""
    from iaso.boundary import premerge
    from iaso.claims import claims_check

    before = head(copy)
    own = Path(judged(copy, monkeypatch)).name
    assert log.commit_written() == []
    entry = open_core(copy).log_append("events", "approval", {**payload(copy), "by": "owner"})
    (copy / "code.txt").write_text("two\n", encoding="utf-8")
    run_git(copy, "add", "-A", "--sparse")
    run_git(copy, "commit", "-q", "--no-verify", "-m", log.RECORDS_SUBJECT)
    assert head(copy) in claims_check(copy, f"{before}..HEAD")["unclaimed_commits"]
    held = "\n".join(str(line) for line in premerge.owner_holds(copy, before))
    assert entry.name.split("/")[1] in held
    assert own not in held


@pytest.mark.sr("SR-704")
def test_a_change_with_no_record_is_still_seen_after_iasos_commit(
        copy: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.contracts import Target

    open_core(copy).add_link("SR-001", "implemented_by", Target(path="code.txt"))
    assert [s.state for s in open_core(copy).link_states()] != ["stale"]
    commit_all(copy, "linked")
    (copy / "code.txt").write_text("one\nand more\n", encoding="utf-8")
    before, name = head(copy), judged(copy, monkeypatch)
    assert log.commit_written() == []
    assert taken(copy, before) == [name]
    assert [s.state for s in open_core(copy).link_states()] == ["stale"]
