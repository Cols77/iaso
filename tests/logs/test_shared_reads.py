"""Case hook-question-answer-e98405d1: a hook reads the other checkouts' words once, however
many of its steps ask for them."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from conftest import git

from iaso import log
from iaso.api import open_core
from iaso.hosts.claude_code.hookio import run_hook
from iaso.paths import state_dir


@pytest.fixture
def words(repo: Path, tmp_path: Path) -> Path:
    """The file of the one answer logged in another checkout."""
    other = tmp_path / "other"
    git(repo, "worktree", "add", "-q", "-b", "other", str(other))
    open_core(other).log_append("events", "question-answer", {
        "session": "s2", "question": "Now or later?", "answer": "later"})
    (entry,) = (state_dir(other) / "log" / "question-answer").glob("*.json")
    return entry


def _said(repo: Path) -> list[str]:
    return [e.payload["answer"] for e in log.other_checkouts(
        open_core(repo).paths, ("question-answer",))]


def _hook(repo: Path, handler) -> None:
    run_hook("stop", handler, root=repo, stdout=io.StringIO(),
             stdin=io.StringIO(json.dumps({"session_id": "s1", "cwd": str(repo)})))


def test_a_hook_reads_another_checkouts_entry_once(
        repo: Path, words: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reads: list[str] = []
    real = log._read_file
    monkeypatch.setattr(log, "_read_file", lambda p: reads.append(Path(p).name) or real(p))
    said: list[list[str]] = []

    def handler(ctx) -> None:
        said.append(_said(repo))
        with log.shared_reads():        # a step's own block shares the hook's reads
            said.append(_said(repo))
        said.append(_said(repo))

    _hook(repo, handler)
    assert said == [["later"]] * 3
    assert reads.count(words.name) == 1
    _said(repo)
    assert reads.count(words.name) == 2, "nothing is kept once the hook ended"


def test_an_entry_caught_half_written_is_read_again_in_the_same_hook(
        repo: Path, words: Path) -> None:
    whole = words.read_text(encoding="utf-8")
    changed = json.loads(whole)
    changed["payload"]["answer"] = "now"        # no longer matches its digest
    said: list[list[str]] = []

    def handler(ctx) -> None:
        for text in (whole[:len(whole) // 2], json.dumps(changed), whole):
            words.write_text(text, encoding="utf-8")
            said.append(_said(repo))

    _hook(repo, handler)
    assert said == [[], [], ["later"]]


def test_the_questions_of_all_checkouts_are_found_in_one_look_at_each(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Case hook-question-answer-e98405d1: the answer hook listed every checkout's words again
    for each of the others, and asked git for the same branches once per checkout."""
    from iaso.understand import files, judge

    for n in range(4):
        tree = tmp_path / f"wt{n}"
        git(repo, "worktree", "add", "-q", "-b", f"b{n}", str(tree))
        files.write_json_atomic(judge.questions_path(tree, "s"), [
            {"key": key, "question": f"{key}?", "options": [], "records": [], "branch": branch}
            for key, branch in ((f"open {n}", "main"), (f"answered {n}", "main"),
                                (f"gone {n}", "no-such-branch"))])
        open_core(tree).log_append("events", "question-answer", {
            "session": "s", "question": "q?", "answer": "yes",
            "asked": {"key": f"answered {(n + 1) % 4}"}})       # answered in another checkout
    git(repo, "branch", "-M", "main")
    listed: list[str] = []
    git_calls: list[str] = []
    real_list, real_git = log._entry_files, judge._git
    monkeypatch.setattr(log, "_entry_files", lambda p: listed.append(str(p)) or real_list(p))
    monkeypatch.setattr(judge, "_git", lambda root, *a: (
        git_calls.append(a[0]) or real_git(root, *a)))
    core = open_core(repo)
    found = judge.unanswered_siblings(core, "s")
    assert sorted(q["key"] for _core, q, _mine in found) == [f"open {n}" for n in range(4)]
    assert git_calls == ["for-each-ref"]
    # one look from the others, and two of its own: its log's order, then the entries
    words = [p for p in listed if p.endswith("question-answer")]
    assert max(words.count(p) for p in set(words)) <= 3, words
    listed.clear()
    log.other_checkouts(core.paths, ("question-answer",))
    log.other_checkouts(core.paths, ("question-answer",))
    assert len(listed) == 8, "outside, each look is a fresh one"


def test_a_file_the_other_checkout_packed_is_not_opened(
        repo: Path, words: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    other = open_core(words.parents[3])
    log.read_kinds(other.paths, "events", ("question-answer",))
    pack = other.paths.log_kind_pack("question-answer")
    reads: list[str] = []
    real = log._read_file
    monkeypatch.setattr(log, "_read_file", lambda p: reads.append(Path(p).name) or real(p))
    assert _said(repo) == ["later"] and words.name not in reads
    # a pack that says other words than the entry's digest is not believed
    pack.write_text(pack.read_text(encoding="utf-8").replace('"later"', '"now"'), encoding="utf-8")
    assert _said(repo) == []
    # an entry that changed since is read from its file
    words.write_text(words.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert _said(repo) == ["later"] and words.name in reads


def test_a_pack_found_sound_is_not_checked_again_until_it_changes(
        repo: Path, words: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    other = open_core(words.parents[3])
    log.read_kinds(other.paths, "events", ("question-answer",))
    pack = other.paths.log_kind_pack("question-answer")
    checks: list[int] = []
    real = log.entry_digest
    monkeypatch.setattr(log, "entry_digest", lambda e: checks.append(1) or real(e))
    assert _said(repo) == ["later"] and checks
    checks.clear()
    assert _said(repo) == ["later"] and not checks      # as a next process reads it
    # other words under the same digest: the pack changed, so it is checked, and not believed
    pack.write_text(pack.read_text(encoding="utf-8").replace('"later"', '"now"'), encoding="utf-8")
    assert _said(repo) == [] and checks
    assert _said(repo) == [], "a pack found wrong is never noted as sound"
