"""SR-296 EX-7 (a held merge finished by hand starts the landing), SR-320 EX-9 (a loop living in
the worktree keeps it), SR-329 (the tidy commit takes the shared log entries the landing wrote)."""

from __future__ import annotations

import io
import json
import sys
import time
from pathlib import Path

import pytest
from boundary.test_landing import debug_cases, decision, docs, head, land_branch
from core.test_log_compaction import put
from mergedriver.mdhelpers import commit_all, ex, record, run_git, write_record

from iaso.api import open_core
from iaso.boundary import landing, premerge
from iaso.boundary.premerge import install_land_hook, unstaged_iaso
from iaso.cli import main


@pytest.mark.sr("SR-296")
def test_ex7_a_held_merge_finished_with_git_commit_starts_the_landing(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IASO_FAKE_DISPATCH", "1")
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parents[2] / "src"))
    install_land_hook(repo, sys.executable)
    run_git(repo, "checkout", "-q", "-b", "feat")
    docs(repo, "x.txt")
    commit_all(repo, "feat")
    run_git(repo, "checkout", "-q", "main")
    run_git(repo, "merge", "-q", "--no-ff", "--no-commit", "feat")
    run_git(repo, "commit", "-q", "-m", "m")
    sha = head(repo)
    for _ in range(300):  # the landing job runs detached
        if landing.marker(repo, sha).exists():
            break
        time.sleep(0.1)
    assert landing.marker(repo, sha).exists()


def _gone(repo: Path, names: tuple[str, ...]) -> None:
    """The merge check installed as an adoption does it, then these hooks renamed away."""
    for install in (premerge.install_hook, premerge.install_commit_hook,
                    premerge.install_post_hook, premerge.install_land_hook):
        install(repo, sys.executable)
    assert premerge.disabled_hooks(repo) == []
    for name in names:
        path = premerge.hook_path(repo, name)
        path.rename(path.with_name(name + ".off"))


def _merge_by_hand(repo: Path, monkeypatch: pytest.MonkeyPatch,
                   check: bool = False) -> list[tuple[str, bool]]:
    """Merge a branch into main with no hook of git's; the landings started, checked or not."""
    started: list[tuple[str, bool]] = []
    monkeypatch.setattr(landing, "spawn",
                        lambda root, h, before, checked=False, unheld=(): started.append(
                            (h, checked)) or True)
    run_git(repo, "config", "iaso.mergeHold", "false")
    run_git(repo, "checkout", "-q", "-b", "feat")
    docs(repo, "x.txt")
    commit_all(repo, "feat")
    run_git(repo, "checkout", "-q", "main")
    run_git(repo, "merge", "-q", "--no-verify", "--no-ff", "--no-commit", "feat")
    if check:
        premerge._note_passed(repo)
    run_git(repo, "-c", "core.hooksPath=/nowhere", "commit", "-q", "--no-verify", "-m", "m")
    assert premerge.run_post_commit(repo) == 0
    return started


CHECKS = ("pre-merge-commit", "prepare-commit-msg")


@pytest.mark.sr("SR-260", "SR-296")
@pytest.mark.parametrize(("names", "mark"), [
    (CHECKS, "iaso"), ((*CHECKS, "post-merge", "post-commit"), "iaso"),
    # an older install: no mark, or one under the name iaso had then
    ((*CHECKS, "post-merge"), ""), ((*CHECKS, "post-commit"), ""),
    ((*CHECKS, "post-merge", "post-commit"), "formername")])
def test_a_merge_made_with_the_check_s_hooks_renamed_lands_unchecked_and_says_so(
        repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
        names: tuple[str, ...], mark: str) -> None:
    """report-8d97b508: the whole landing job starts (the owner: "full landing job for every
    merge"), as a merge no check covered; the landing, status and the push name the hooks."""
    _gone(repo, names)
    if mark != "iaso":
        run_git(repo, "config", "--unset", premerge.NO_FF_KEY)
    if mark == "formername":
        run_git(repo, "config", "formername.noFastForward", "true")
    assert _merge_by_hand(repo, monkeypatch) == [(head(repo), False)]
    assert "pre-merge-commit, prepare-commit-msg" in capsys.readouterr().out
    for args in (["status"], ["status", "--card"], ["merge-check", "--hook", "pre-push"]):
        monkeypatch.setattr(sys, "stdin", io.StringIO(""))
        main([*args, "--root", str(repo)])
        assert "pre-merge-commit, prepare-commit-msg" in capsys.readouterr().out, args


@pytest.mark.sr("SR-260")
@pytest.mark.parametrize("case", ["intact", "never installed", "uninstalled",
                                  "an older install, uninstalled",
                                  "the owner's own pre-merge-commit"])
def test_nothing_is_said_when_no_check_was_disabled(
        repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
        case: str) -> None:
    if case == "the owner's own pre-merge-commit":
        own = premerge.hook_path(repo)
        own.parent.mkdir(parents=True, exist_ok=True)
        own.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        own.chmod(0o755)
        for install in (premerge.install_commit_hook, premerge.install_post_hook):
            install(repo, sys.executable)
    elif case != "never installed":
        _gone(repo, ())
    if case.startswith("an older install"):
        run_git(repo, "config", "--rename-section", "iaso", "formername")
    if case.endswith("uninstalled"):
        assert main(["merge-check", "--uninstall-pre-merge-commit", "--root", str(repo)]) == 0
        assert not premerge.ff_hold_state(repo)
    capsys.readouterr()
    assert _merge_by_hand(repo, monkeypatch, check=True) == [(head(repo), True)]
    assert "switched off" not in capsys.readouterr().out


def _tree_with_loop(repo: Path, tmp_path: Path) -> Path:
    tree = tmp_path / "wt-feat"
    run_git(repo, "worktree", "add", "-q", "-b", "feat", str(tree))
    docs(tree, "work.md")
    commit_all(tree, "work")
    path = tree / ".iaso" / "session" / "s9" / "intent" / "abc.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"intent": "INT-001", "stages": {"clarify": {"state": "open"}}}),
                    "utf-8")  # an adopted loop: it names no path and no branch
    return tree




def _entries(repo: Path) -> set[str]:
    out = run_git(repo, "status", "--porcelain", "--untracked-files=all", "--", ".iaso/log")
    return {line[3:] for line in out.stdout.splitlines()}


def _own(repo: Path, kind: str, payload: dict) -> str:
    """An entry the landing job's own process writes (``put`` stands for another session)."""
    from iaso.api import open_core

    return ".iaso/log/" + open_core(repo).log_append("events", kind, payload).name


@pytest.mark.sr("SR-329")
def test_ex1_ex2_the_tidy_commit_takes_only_the_landing_s_own_shared_entries(
        repo: Path) -> None:
    sha, before = land_branch(repo, lambda root: docs(root, "x.txt"))
    for n, kind in enumerate(["waiver", "approval", "prompt"] * 3):
        put(repo, kind, {"n": n})             # written by other sessions
    put(repo, "verdict", {"n": 1})
    own = _own(repo, "waiver", {"n": "landing"})
    landing.land(repo, sha, before)
    shown = run_git(repo, "show", "--name-only", "--format=", "HEAD").stdout.split()
    assert own in shown
    assert [p for p in shown if p.startswith(".iaso/log/") and "/archive" not in p] == [own]
    left = _entries(repo)                     # other sessions' entries wait for their commit
    assert sum("/waiver/" in p for p in left) == 3 and sum("/approval/" in p for p in left) == 3
    assert not any("/verdict/" in p for p in shown)
    assert list((repo / ".iaso" / "log" / "verdict").glob("*.json"))


@pytest.mark.sr("SR-329")
def test_ex3_main_s_own_uncommitted_shared_entries_do_not_hold_a_merge(repo: Path) -> None:
    put(repo, "waiver", {"n": 1})
    assert unstaged_iaso(repo) == []
    (repo / ".iaso" / "requirements").mkdir(exist_ok=True)
    (repo / ".iaso" / "requirements" / "SR-900.md").write_text("x\n", encoding="utf-8")
    assert unstaged_iaso(repo) == [".iaso/requirements/SR-900.md"]


@pytest.mark.sr("SR-329")
def test_ex4_another_session_s_entry_is_not_taken_by_a_later_landing(repo: Path) -> None:
    sha, before = land_branch(repo, lambda root: docs(root, "x.txt"))
    landing.land(repo, sha, before)
    run_git(repo, "checkout", "-q", "-b", "feat2")
    docs(repo, "y.txt")
    commit_all(repo, "feat2")
    run_git(repo, "checkout", "-q", "main")
    run_git(repo, "merge", "-q", "--no-ff", "--no-verify", "-m", "m2", "feat2")
    put(repo, "waiver", {"n": 1})             # another session, after the first tidy commit
    landing.land(repo, head(repo), sha)
    assert len([p for p in _entries(repo) if "/waiver/" in p]) == 1




def _another_merge(repo: Path) -> None:
    """A branch ``other`` whose merge into main can be left open."""
    run_git(repo, "checkout", "-q", "-b", "other")
    docs(repo, "other.txt")
    commit_all(repo, "other")
    run_git(repo, "checkout", "-q", "main")


def _tidying(repo: Path) -> tuple[str, str]:
    docs(repo, "docs/a.md")
    commit_all(repo, "before")
    _another_merge(repo)
    return land_branch(repo, decision("docs/a.md"))


OPEN = ("merge", "-q", "--no-ff", "--no-commit", "--no-verify", "other")


@pytest.mark.sr("SR-296")
def test_a_landing_stages_nothing_into_another_merge_left_open(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """landing:commit-76303288"""
    monkeypatch.setattr(landing, "MERGE_WAIT_S", 0.0)
    sha, before = _tidying(repo)
    run_git(repo, *OPEN)
    landing.land(repo, sha, before)
    # where no judge can be reached (GitHub's machines), the record waiting for one is a case too
    assert [c["id"] for c in debug_cases(repo, sha)
            if c["kind"] != "judge-waiting"] == ["landing:open-merge"]
    assert run_git(repo, "diff", "--cached", "--name-only").stdout.split() == ["other.txt"]


@pytest.mark.sr("SR-296")
def test_a_merge_that_begins_during_the_landing_leaves_no_failed_step(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """landing:commit-76303288: it takes what the landing had staged; nothing is left to commit."""
    write_record(repo, record("SR-001", "old rule", statement="s", examples=[ex(1)]))
    put(repo, "judgment", {"subject": "SR-001"})
    commit_all(repo, "before")
    _another_merge(repo)
    sha, before = land_branch(repo, lambda root: write_record(root, record(
        "SR-002", "new rule", statement="s", examples=[ex(1)],
        links=[{"kind": "supersedes", "to": "SR-001"}])))
    over, calls = landing._merge_over, []

    def wait(root: Path) -> bool:
        calls.append(1)
        if len(calls) == 2:     # the commit was refused: the other session finishes its merge
            run_git(repo, "commit", "-q", "--no-verify", "-m", "other")
        return over(root)

    monkeypatch.setattr(landing, "_merge_over", wait)
    # it begins after the compaction, which stages nothing itself
    monkeypatch.setattr(landing, "build_after_landing", lambda core: run_git(repo, *OPEN) and [])
    result = landing.land(repo, sha, before)
    assert len(calls) == 2 and result["archived"] == 1
    assert not [c for c in debug_cases(repo, sha) if c["kind"] == "landing-step"]
    changed = run_git(repo, "show", "--first-parent", "-m", "--name-only", "--format=",
                      "HEAD").stdout.split()
    assert "other.txt" in changed and ".iaso/log/judgment/archive.jsonl" in changed


@pytest.mark.sr("SR-377")
def test_a_file_gone_since_the_build_does_not_stop_its_staging(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """landing:build-0e099f36: git refuses the whole list for one path that is not there."""
    (repo / "build.py").write_text("open('version.txt', 'w').write('2')\n", encoding="utf-8")
    (repo / "version.txt").write_text("1", encoding="utf-8")
    (repo / ".iaso" / "config.yaml").write_text(
        'merge:\n  after_landing: ["{python}", build.py]\n', encoding="utf-8")
    commit_all(repo, "before")
    seen, dirty = [], landing._dirty

    def once(root: Path) -> set[str]:
        seen.append(1)
        return dirty(root) | ({"another-process.tmp"} if len(seen) == 2 else set())

    monkeypatch.setattr(landing, "_dirty", once)
    assert landing.build_after_landing(open_core(repo)) == ["version.txt"]
    assert run_git(repo, "diff", "--cached", "--name-only").stdout.split() == ["version.txt"]
