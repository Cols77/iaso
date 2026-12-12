"""INT-125: debug work copies are made without the committed log (SR-400), idle ones are
removed at a landing and by iaso debug prune (SR-401), and a new one is refused when the
disk is nearly full (SR-402). Git is real; the free space is stubbed."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from boundary.test_landing import docs, land_branch
from core.test_log_compaction import put
from mergedriver.mdhelpers import commit_all, run_git

from iaso import cli, debug, selfdebug
from iaso.boundary import landing

LOW = SimpleNamespace(total=100 * 10**9, used=98 * 10**9, free=2 * 10**9)
HIGH = SimpleNamespace(total=100 * 10**9, used=50 * 10**9, free=50 * 10**9)


@pytest.fixture(autouse=True)
def room(monkeypatch: pytest.MonkeyPatch) -> None:
    """The disk the tests run on may itself be short; a test that wants it short says so."""
    monkeypatch.setattr(shutil, "disk_usage", lambda p: HIGH)
    monkeypatch.setattr(selfdebug, "FLOOR_GB", 5)


@pytest.fixture
def main(repo: Path) -> Path:
    """A repository whose tracked log holds entry files, ready to make work copies from."""
    for n in range(30):
        put(repo, "test-run", {"n": n})
    commit_all(repo, "log")
    return repo


def copy(root: Path, case: str) -> Path:
    return selfdebug._worktree(root, case)[0]


def log_files(tree: Path) -> list[Path]:
    return list((tree / ".iaso" / "log").glob("**/*.json"))


def dirty(tree: Path) -> str:
    return run_git(tree, "status", "--porcelain").stdout


@pytest.mark.sr("SR-400")
def test_sr400_ex1_a_work_copy_has_the_code_and_records_but_no_log_entry_files(main: Path) -> None:
    tree = copy(main, "case-a")
    assert (tree / "README.md").exists() and (tree / ".iaso" / "config.yaml").exists()
    assert log_files(main) and log_files(tree) == [] and dirty(tree) == ""


@pytest.mark.sr("SR-400")
def test_sr400_ex2_iaso_runs_in_a_work_copy_with_a_cache_of_its_own(main: Path) -> None:
    tree = copy(main, "case-a")
    done = subprocess.run([sys.executable, "-m", "iaso", "status", "--root", str(tree)],
                          capture_output=True, text=True,
                          env={**os.environ, "PYTHONPATH": str(Path(__file__).parents[2] / "src")})
    assert done.returncode in (0, 1), done.stderr
    cache = tree / ".iaso" / "cache"
    assert cache.is_dir() and not cache.is_symlink()
    assert sum(f.stat().st_size for f in cache.rglob("*") if f.is_file()) < 1_000_000


@pytest.mark.sr("SR-400")
def test_sr400_ex3_a_copy_made_before_the_rule_is_reused_as_it_is(main: Path) -> None:
    old = main / ".iaso" / "wt" / "debug-case-a"
    run_git(main, "worktree", "add", "-q", "-b", "debug/case-a", str(old))
    assert log_files(old)
    assert copy(main, "case-a") == old and log_files(old)


@pytest.mark.sr("SR-401")
def test_sr401_ex1_a_landing_removes_an_idle_copy_and_names_it(main: Path) -> None:
    tree = copy(main, "case-a")
    sha, before = land_branch(main, lambda r: docs(r, "x.md"))
    line = landing.land(main, sha, before)
    assert not tree.exists() and "debug/case-a" in run_git(main, "branch").stdout
    assert "removed idle debug work copies debug-case-a" in str(line)


@pytest.mark.sr("SR-401")
def test_sr401_ex2_a_copy_for_an_open_problem_stays(main: Path) -> None:
    debug.open_case(main, id="case-a", kind="hook-error", target="stop", detail="boom")
    tree = copy(main, "case-a")
    assert landing.remove_idle(main) == ([], []) and tree.exists()


@pytest.mark.sr("SR-401")
def test_sr401_ex3_a_copy_with_uncommitted_changes_stays_and_is_named(main: Path) -> None:
    tree = copy(main, "case-a")
    (tree / "README.md").write_text("edited\n", encoding="utf-8")
    removed, kept = landing.remove_idle(main)
    assert removed == [] and tree.exists()
    assert kept == ["debug work copy debug-case-a is idle but kept: uncommitted changes"]


@pytest.mark.sr("SR-401")
def test_sr401_a_gone_copy_is_skipped_not_raised(main: Path) -> None:
    tree = copy(main, "case-a")
    shutil.rmtree(tree)
    assert landing.idle_debug_copies(main) == ([], [])


@pytest.mark.sr("SR-401")
def test_sr401_ex4_a_copy_with_an_unmerged_fix_is_untouched(main: Path) -> None:
    tree = copy(main, "case-a")
    docs(tree, "fix.md")
    commit_all(tree, "fix")
    assert landing.remove_idle(main) == ([], []) and tree.exists()
    assert cli.main(["debug", "prune", "--root", str(main)]) == 0 and tree.exists()


@pytest.mark.sr("SR-401")
def test_sr401_ex5_prune_removes_every_idle_copy_and_says_how_many(
        main: Path, capsys: pytest.CaptureFixture[str]) -> None:
    trees = [copy(main, c) for c in ("case-a", "case-b", "case-c")]
    assert cli.main(["debug", "prune", "--root", str(main)]) == 0
    assert not any(t.exists() for t in trees)
    out = capsys.readouterr().out
    assert "removed 3 idle work copies" in out and re.search(r"\(\d+ MB freed\)", out)


@pytest.mark.sr("SR-401")
def test_sr401_ex6_a_worktree_outside_the_debug_folder_is_untouched(main: Path,
                                                                     tmp_path: Path) -> None:
    other = tmp_path / "wt-feat"
    run_git(main, "worktree", "add", "-q", "-b", "feat", str(other))
    odd = main / ".iaso" / "wt" / "notes"
    run_git(main, "worktree", "add", "-q", "-b", "notes", str(odd))
    assert landing.remove_idle(main) == ([], []) and other.exists() and odd.exists()


@pytest.mark.sr("SR-402")
def test_sr402_ex1_below_the_floor_no_copy_is_made_and_the_idle_ones_are_named(
        main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    idle = copy(main, "case-a")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: LOW)
    with pytest.raises(selfdebug.DiskShort) as why:
        copy(main, "case-b")
    text = str(why.value)
    assert "2.0 GB free" in text and "debug-case-a" in text and "iaso debug prune" in text
    assert not (main / ".iaso" / "wt" / "debug-case-b").exists() and idle.exists()


@pytest.mark.sr("SR-402")
def test_sr402_ex2_with_room_the_copy_is_made(main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "disk_usage", lambda p: HIGH)
    assert copy(main, "case-b").exists()


@pytest.mark.sr("SR-402")
def test_sr402_ex3_below_the_floor_with_nothing_idle_says_so(
        main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "disk_usage", lambda p: LOW)
    with pytest.raises(selfdebug.DiskShort, match="no idle copy could be removed"):
        copy(main, "case-b")


@pytest.mark.sr("SR-402")
def test_sr402_ex4_an_existing_copy_is_reused_below_the_floor(
        main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tree = copy(main, "case-a")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: LOW)
    assert copy(main, "case-a") == tree


@pytest.mark.sr("SR-402")
def test_sr402_a_refused_fix_leaves_the_case_open(main: Path,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.api import open_core

    (main / "pyproject.toml").write_text('[project]\nname = "iaso"\n', "utf-8")
    (main / "src" / "iaso").mkdir(parents=True)
    (main / "src" / "iaso" / "__init__.py").write_text("", "utf-8")
    commit_all(main, "iaso-shaped")
    debug.open_case(main, id="case-a", kind="hook-error", target="stop", detail="boom")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: LOW)
    # a machine without claude would answer "waiting" before the disk is looked at
    monkeypatch.setattr("iaso.hosts.claude_code.claude_binary", lambda: "claude")
    out = selfdebug.fix(open_core(main), {"id": "case-a", "kind": "hook-error",
                                          "target": "stop", "detail": "boom"})
    assert out.state == "refused" and "floor is 5 GB" in out.detail
    assert [c["id"] for c in debug.open_cases(main)] == ["case-a"]


@pytest.mark.sr("SR-400")
def test_sr400_slim_strips_the_log_and_cache_of_a_clean_older_copy_and_skips_a_dirty_one(
        main: Path) -> None:
    clean, edited = (main / ".iaso" / "wt" / f"debug-case-{c}" for c in "ab")
    for tree, case in ((clean, "a"), (edited, "b")):
        run_git(main, "worktree", "add", "-q", "-b", f"debug/case-{case}", str(tree))
        (tree / ".iaso" / "cache").mkdir(exist_ok=True)
        (tree / ".iaso" / "cache" / "x").write_text("x" * 1000, encoding="utf-8")
    (edited / "README.md").write_text("edited\n", encoding="utf-8")
    done, skipped = landing.slim_copies(main)
    assert [n for n, _ in done] == ["debug-case-a"]
    assert skipped == ["debug-case-b: uncommitted changes"]
    assert log_files(clean) == [] and not (clean / ".iaso" / "cache").exists()
    assert dirty(clean) == "" and log_files(edited)          # git restores it, nothing shows


@pytest.mark.sr("SR-400")
def test_sr400_slim_runs_while_a_case_is_open(main: Path) -> None:
    # report-426bb621: the landing's slim step raised on a missing name once any case was open
    debug.open_case(main, id="case-a", kind="hook-error", target="stop", detail="boom")
    tree = main / ".iaso" / "wt" / "debug-case-a"
    run_git(main, "worktree", "add", "-q", "-b", "debug/case-a", str(tree))
    done, _ = landing.slim_copies(main)
    assert [n for n, _ in done] == ["debug-case-a"]      # no fixer runs on it: slimmed


@pytest.mark.sr("SR-401")
def test_sr401_an_idle_copy_holding_ignored_work_is_kept_and_one_holding_caches_goes(
        main: Path) -> None:
    # owner 2026-11-27: known caches and build output aside, ignored files keep an idle copy
    for case in "ab":
        tree = main / ".iaso" / "wt" / f"debug-case-{case}"
        run_git(main, "worktree", "add", "-q", "-b", f"debug/case-{case}", str(tree))
    exclude = main / ".git" / "info" / "exclude"
    exclude.write_text(exclude.read_text() + "notes/\n__pycache__/\n")
    work, cache = (main / ".iaso" / "wt" / f"debug-case-{c}" for c in "ab")
    (work / "notes").mkdir()
    (work / "notes" / "trial.txt").write_text("the only copy\n", encoding="utf-8")
    (cache / "__pycache__").mkdir()
    (cache / "__pycache__" / "x.pyc").write_bytes(b"")
    idle, kept = landing.idle_debug_copies(main)
    assert [t.name for t, _, _ in idle] == ["debug-case-b"]
    assert kept == ["debug work copy debug-case-a is idle but kept: ignored files that may be "
                    "work (notes/)"]


def _resolved(root: Path, case: str, **extra: str) -> None:
    debug._write_case(root, {"id": case, "kind": "report", "target": "flagged",
                             "detail": f"{case} went wrong", "state": "resolved", **extra})


def _ahead(root: Path, branch: str) -> int:
    return int(run_git(root, "rev-list", "--count", f"main..{branch}").stdout)


@pytest.mark.sr("SR-517")
def test_sr517_ex7_prune_saves_a_resolved_case_attempt_on_its_branch_and_removes_the_copy(
        main: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tree = copy(main, "case-a")
    _resolved(main, "case-a", proven="2026-12-01")
    (tree / "README.md").write_text("an attempt\n", encoding="utf-8")
    (tree / "fix.py").write_text("x = 1\n", encoding="utf-8")
    before = run_git(main, "rev-parse", "main").stdout
    assert cli.main(["debug", "prune", "--root", str(main)]) == 0
    assert not tree.exists() and _ahead(main, "debug/case-a") == 1
    saved = run_git(main, "show", "--name-only", "--format=", "debug/case-a").stdout.split()
    assert sorted(saved) == ["README.md", "fix.py"]
    assert run_git(main, "rev-parse", "main").stdout == before          # nothing reaches main
    out = capsys.readouterr().out
    assert "debug/case-a" in out and "landing coordinator" in out


@pytest.mark.sr("SR-517")
def test_sr517_ex8_a_landed_unproven_case_copy_and_its_changes_are_untouched(main: Path) -> None:
    tree = copy(main, "case-a")
    _resolved(main, "case-a", landed="abc123")
    (tree / "README.md").write_text("edited\n", encoding="utf-8")
    sha, before = land_branch(main, lambda r: docs(r, "x.md"))
    landing.land(main, sha, before)
    assert tree.exists() and (tree / "README.md").read_text(encoding="utf-8") == "edited\n"


@pytest.mark.sr("SR-517")
def test_sr517_ex9_a_resolved_case_copy_with_an_unmerged_commit_goes_and_its_branch_is_named(
        main: Path) -> None:
    tree = copy(main, "case-a")
    _resolved(main, "case-a", proven="2026-12-01")
    docs(tree, "fix.md")
    commit_all(tree, "fix")
    sha, before = land_branch(main, lambda r: docs(r, "x.md"))
    line = landing.land(main, sha, before)["line"]
    assert not tree.exists() and _ahead(main, "debug/case-a") == 1
    assert not (main / "fix.md").exists()                                # nothing merged
    assert "debug/case-a" in line and "landing coordinator" in line


@pytest.mark.sr("SR-517")
def test_sr517_a_resolved_copy_holding_an_open_case_of_its_own_is_kept(main: Path) -> None:
    tree = copy(main, "case-a")
    _resolved(main, "case-a", proven="2026-12-01")
    debug.open_case(tree, id="inner", kind="report", target="x", detail="a fixer started here")
    (tree / "README.md").write_text("an attempt\n", encoding="utf-8")
    sha, before = land_branch(main, lambda r: docs(r, "x.md"))
    line = landing.land(main, sha, before)["line"]
    assert tree.exists() and (tree / "README.md").read_text(encoding="utf-8") == "an attempt\n"
    assert "case-a" in line and _ahead(main, "debug/case-a") == 0


@pytest.mark.sr("SR-517")
def test_sr517_a_resolved_copy_with_only_its_own_log_files_dirty_is_removed_once(
        main: Path) -> None:
    tree = copy(main, "case-a")
    _resolved(main, "case-a", proven="2026-12-01")
    put(tree, "test-run", {"n": 99})            # an untracked log file of its own
    assert cli.main(["debug", "prune", "--root", str(main)]) == 0
    assert not tree.exists() and _ahead(main, "debug/case-a") == 0
