"""INT-161 P5, P6, P8 (SR-536, SR-537, SR-539): the test-run store is local and shared, the
owner's word lives in a store only the hooks write, and the merge check and pre-push use it.

New interface: ``iaso.ownerstore`` with ``record(root, entry)`` (the hooks' write) and
``holds(root, entry) -> bool``; ``premerge.owner_holds(root, base) -> list[str]`` naming what
the branch adds that the owner store lacks (an owner entry, an owner setting or waiver, a new
freeze path)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import git

from iaso import log
from iaso.paths import IasoPaths


def common_dir(root: Path) -> Path:
    return (root / git(root, "rev-parse", "--git-common-dir").strip()).resolve()


@pytest.fixture
def tree(repo: Path, tmp_path: Path) -> Path:
    (repo / ".gitignore").write_text(".iaso/wt/\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "ignore")
    path = tmp_path / "copy"
    git(repo, "worktree", "add", "-q", "-b", "side", str(path))
    return path


@pytest.mark.sr("SR-536")
def test_ex1_a_test_run_entry_lands_in_the_shared_untracked_store(repo: Path, tree: Path) -> None:
    folder = IasoPaths(tree).log_kind_dir("test-run")
    assert folder == IasoPaths(repo).log_kind_dir("test-run")   # one store for every copy
    assert folder.resolve().is_relative_to(common_dir(repo))
    before = git(tree, "status", "--porcelain", "--untracked-files=all")
    log.append(IasoPaths(tree), "evidence", "test-run", {"full": True, "slim": {}, "n": 1})
    assert git(tree, "status", "--porcelain", "--untracked-files=all") == before
    assert any(folder.iterdir())


@pytest.mark.sr("SR-536")
def test_ex2_the_other_log_kinds_stay_tracked(repo: Path) -> None:
    assert IasoPaths(repo).log_kind_dir("judgment").resolve().is_relative_to(repo.resolve())
    assert "test-run" not in git(repo, "ls-files", ".iaso/log")


@pytest.mark.sr("SR-537")
def test_ex1_a_shell_forged_owner_entry_is_not_the_owners(repo: Path) -> None:
    from iaso import ownerstore

    forged = {"by": "owner", "marker": "none", "kind": "approval", "text": "yes do it"}
    assert ownerstore.holds(repo, forged) is False


@pytest.mark.sr("SR-537")
def test_ex2_an_answer_through_the_hook_is_in_the_store_and_counts(repo: Path) -> None:
    from iaso import ownerstore

    entry = {"by": "owner", "kind": "answer", "text": "yes", "question": "Which?"}
    ownerstore.record(repo, entry)
    assert ownerstore.holds(repo, entry) is True
    assert (common_dir(repo) / "iaso-owner").is_dir()      # outside every work copy


@pytest.mark.sr("SR-537")
def test_the_owner_store_holds_nothing_in_the_tracked_tree(repo: Path) -> None:
    from iaso import ownerstore

    ownerstore.record(repo, {"by": "owner", "kind": "answer", "text": "x"})
    assert git(repo, "status", "--porcelain", "--untracked-files=all").strip() == ""


def _branch_adds(repo: Path, files: dict[str, str]) -> str:
    base = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "checkout", "-q", "-b", "forge")
    for name, text in files.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    git(repo, "add", "-A", "-f")
    git(repo, "commit", "-q", "-m", "forge")
    return base


@pytest.mark.sr("SR-539")
def test_ex1_a_forged_owner_entry_is_named_as_not_the_owners(repo: Path) -> None:
    from iaso.boundary import premerge

    entry = {"v": 1, "kind": "approval", "at": "2026-12-01T00:00:00Z", "marker": "none",
             "payload": {"by": "owner", "ids": ["SR-001"]}, "prev": None}
    entry["digest"] = log.entry_digest(entry)
    base = _branch_adds(repo, {".iaso/log/approval/20261201T000000.000001Z-ab.json":
                               json.dumps(entry) + "\n"})
    held = premerge.owner_holds(repo, base)
    assert held and "approval" in " ".join(held)


@pytest.mark.sr("SR-539")
def test_later_owner_answer_covers_both_approvals_of_the_same_choice(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso import ownerstore
    from iaso.boundary import premerge

    base = git(repo, "rev-parse", "HEAD").strip()
    paths = IasoPaths(repo)
    items = [{"id": "DEC-824", "hash": "sha256:" + "a" * 64}]
    choice = {"take": "both", "option": "both, combined"}
    payload = {"records": items, "choice": choice}

    def approval(at: int, details: dict, by: str = "owner") -> log.LogEntry:
        return log.append_many(paths, "events", [("approval", {**details, "by": by})],
                               at=at)[0]

    def snapshot() -> str:
        git(repo, "add", "-f", ".iaso/log")
        return git(repo, "write-tree").strip()

    now = 1797107900
    ownerstore.record(repo, approval(now, payload))
    monkeypatch.setattr(log, "OWNER_HOOK", False)
    first = approval(now + 1, payload)
    second = approval(now + 2, payload)
    reply = log.append_many(paths, "events", [("question-answer", {
        "question": "Which version?", "answer": choice["option"], "via": "question-tool",
    })], at=now + 3)[0]
    ownerstore.record(repo, reply)
    answer = {"answer": {"digest": reply.digest}}
    for offset, details in enumerate((
        {**payload, **answer},
        {**payload, **answer, "records": [{"id": "DEC-825", "hash": items[0]["hash"]}]},
        {**payload, **answer, "choice": {"take": "other", "option": "other"}},
        {**payload, **answer, "records": [{"id": "DEC-824", "hash": "sha256:" + "c" * 64}]},
    ), start=4):
        entry = approval(now + offset, details, by="owner-answer")
        if offset != 4:
            ownerstore.record(repo, entry)
    # A copied digest authenticates only the original entry.
    original = paths.log_kind_dir("approval") / Path(entry.name).name
    forged = json.loads(original.read_text(encoding="utf-8"))
    forged["payload"]["records"] = items
    original.with_name("forged.json").write_text(json.dumps(forged), encoding="utf-8")
    before = snapshot()
    held = premerge.owner_holds(repo, base, before)
    assert len(held) == 2
    assert first.name in held[0] and second.name in held[1]

    entry = approval(now + 8, {**payload, **answer}, by="owner-answer")
    ownerstore.record(repo, entry)
    assert premerge.owner_holds(repo, base, before) == held
    assert premerge.owner_holds(repo, base, snapshot()) == []


@pytest.mark.sr("SR-539")
def test_ex2_a_new_freeze_path_is_listed_and_held(repo: Path) -> None:
    from iaso.boundary import premerge

    base = _branch_adds(repo, {".iaso/config.yaml": "freeze:\n  - tests/mine\n"})
    assert any("tests/mine" in line for line in premerge.owner_holds(repo, base))


@pytest.mark.sr("SR-539")
def test_ex3_pre_push_checks_every_pushed_ref_not_only_head(repo: Path) -> None:
    from iaso.boundary import prepush

    head = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "checkout", "-q", "-b", "other")
    (repo / "o.txt").write_text("o\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "o")
    other = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "checkout", "-q", "main")   # HEAD is main: "other" is a pushed ref, not HEAD
    zero = "0" * 40
    lines = [f"refs/heads/main {head} refs/heads/main {zero}",
             f"refs/heads/other {other} refs/heads/other {zero}"]
    refs = [ref for ref, _base in prepush.hook_bases(repo, lines, "main")]
    assert refs == ["refs/heads/main", "refs/heads/other"]


@pytest.mark.sr("SR-539")
def test_a_pre_commit_check_is_built_and_switched_on_and_off(repo: Path) -> None:
    from iaso.boundary import premerge

    premerge.set_pre_commit_check(repo, True)
    assert premerge.pre_commit_check_on(repo) is True
    premerge.set_pre_commit_check(repo, False)
    assert premerge.pre_commit_check_on(repo) is False
