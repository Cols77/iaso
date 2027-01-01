"""SR-200 EX-7, EX-8, EX-13 to EX-15 (INT-155, DEC-756): a merge into the default branch from a
branch no intent loop closed holds on untraced source (exit 1, naming each path and the way to
resolve it); a branch a loop closed only lists it; a merge into a work branch never holds on it."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso.api import open_core
from iaso.boundary import merge_report, render
from mergedriver.mdhelpers import commit_all, ex, link, make_repo, record, run_git

pytestmark = pytest.mark.sr("SR-200")

MUL = "def mul(a, b):\n    return a * b\n"


def _lanes(tmp_path: Path, files: dict[str, str], config: str = "") -> tuple[Path, str]:
    """main with the base, branch ``feat`` adding ``files`` (source no requirement owns), and
    main moved on, so the merge records a merge commit. Returns main and feat's head."""
    root = make_repo(tmp_path / "main")
    if config:
        (root / ".iaso" / "config.yaml").write_text(config, encoding="utf-8")
        commit_all(root, "config")
    run_git(root, "worktree", "add", "-q", "-b", "feat", str(tmp_path / "feat"))
    feat = tmp_path / "feat"
    for rel, text in files.items():
        (feat / rel).parent.mkdir(parents=True, exist_ok=True)
        (feat / rel).write_text(text, encoding="utf-8")
    head = commit_all(feat, "feat adds source")
    (root / "notes.txt").write_text("main side\n", encoding="utf-8")
    commit_all(root, "main side")
    return root, head


def _merge(root: Path, branch: str = "feat"):
    """The merge check of the merge of ``branch`` into the checked-out branch, read from the
    commit before it."""
    before = run_git(root, "rev-parse", "HEAD").stdout.strip()
    run_git(root, "merge", "--no-ff", "--no-verify", "-m", "merge feat", branch)
    return merge_report(open_core(root), before, run_full=False)


def test_ex13_a_branch_no_loop_closed_holds_the_merge_naming_the_path(tmp_path: Path) -> None:
    root, _ = _lanes(tmp_path, {"src/mul.py": MUL})
    report = _merge(root)
    text = "\n".join(render(report))
    assert report.exit == 1, text
    assert "src/mul.py" in text and "untraced" in text
    assert "requirement" in text and "trace.exempt" not in text      # the way to resolve it


def test_ex8_flat_layout_paths_hold_and_a_note_is_not_named(tmp_path: Path) -> None:
    root, _ = _lanes(tmp_path, {"mypkg/core.py": "x = 1\n", "mypkg/extra.py": "y = 2\n",
                                "tool.py": "print('tool')\n", "NOTES.txt": "notes\n"})
    report = _merge(root)
    text = "\n".join(render(report))
    assert report.exit == 1, text
    assert "mypkg/extra.py" in text and "tool.py" in text and "NOTES.txt" not in text


def test_ex14_a_branch_a_loop_closed_only_lists_the_untraced_path(tmp_path: Path) -> None:
    """The loop recorded its branch as closed (``intent-closed`` {intent, branch, head}, SR-506)."""
    root, head = _lanes(tmp_path, {"src/mul.py": MUL})
    open_core(root).log_append("events", "intent-closed",
                               {"intent": "INT-001", "branch": "feat", "head": head})
    report = _merge(root)
    assert report.exit != 1, "\n".join(render(report))
    assert "src/mul.py" in report.untraced      # still listed, never held


def test_a_close_with_no_receipt_lets_nothing_through(tmp_path: Path, monkeypatch) -> None:
    """A script can write the entry; only what iaso itself logged at the loop's end counts."""
    from iaso import log

    root, head = _lanes(tmp_path, {"src/mul.py": MUL})
    monkeypatch.setattr(log, "OWNER_HOOK", False)
    open_core(root).log_append("events", "intent-closed",
                               {"intent": "INT-001", "branch": "feat", "head": head})
    assert _merge(root).exit == 1


def test_ex7_a_path_under_trace_exempt_is_untraced_and_held(tmp_path: Path) -> None:
    root, _ = _lanes(tmp_path, {"src/mul.py": MUL}, config='trace:\n  exempt: ["src/mul.py"]\n')
    report = _merge(root)
    assert report.exit == 1, "\n".join(render(report))
    assert "src/mul.py" in report.untraced
    assert "trace.exempt is retired" in "\n".join(render(report))


def test_ex15_a_merge_into_a_work_branch_is_not_held_on_untraced_source(tmp_path: Path) -> None:
    root, _ = _lanes(tmp_path, {"src/mul.py": MUL})
    run_git(root, "checkout", "-q", "-b", "work")
    report = _merge(root)
    assert report.exit != 1, "\n".join(render(report))


def _with_old_source(tmp_path: Path) -> tuple[Path, Path]:
    """main holding src/old.py, which no requirement owns, and the checkout of branch ``feat``."""
    root = make_repo(tmp_path / "main")
    (root / "src").mkdir(exist_ok=True)
    (root / "src/old.py").write_text(MUL, encoding="utf-8")
    commit_all(root, "old source nobody owns")
    run_git(root, "worktree", "add", "-q", "-b", "feat", str(tmp_path / "feat"))
    return root, tmp_path / "feat"


def _both_checks(root: Path):
    """The report's and the landing hook's answer on the merge of feat: (report, held paths)."""
    from iaso.boundary.premerge import _untraced

    before = run_git(root, "rev-parse", "HEAD").stdout.strip()
    report = _merge(root)
    core = open_core(root)
    changed = run_git(root, "diff", "--name-only", before, "HEAD").stdout.split()
    return report, _untraced(core, before, changed, ["feat"], True)


def test_a_deleted_file_nobody_owns_holds_nothing(tmp_path: Path) -> None:
    root, feat = _with_old_source(tmp_path)
    (feat / "src/old.py").unlink()
    commit_all(feat, "delete old source")
    report, held = _both_checks(root)
    assert held == [] and "src/old.py" not in report.untraced
    assert report.exit != 1, "\n".join(render(report))


def test_a_new_or_changed_file_still_holds_beside_a_deleted_one(tmp_path: Path) -> None:
    root, feat = _with_old_source(tmp_path)
    (root / "src/other.py").write_text("x = 1\n", encoding="utf-8")
    commit_all(root, "another file nobody owns")
    run_git(feat, "merge", "-q", "--no-verify", "main")
    (feat / "src/old.py").unlink()
    (feat / "src/other.py").write_text("x = 2\n", encoding="utf-8")
    (feat / "src/new.py").write_text("y = 1\n", encoding="utf-8")
    commit_all(feat, "delete one, change one, add one")
    report, held = _both_checks(root)
    assert sorted(held) == list(report.untraced) == ["src/new.py", "src/other.py"]
    assert report.exit == 1


def test_a_file_only_left_out_of_a_sparse_checkout_still_holds(tmp_path: Path) -> None:
    root, _ = _lanes(tmp_path, {"src/mul.py": MUL})
    before = run_git(root, "rev-parse", "HEAD").stdout.strip()
    run_git(root, "merge", "--no-ff", "--no-verify", "-m", "merge feat", "feat")
    run_git(root, "update-index", "--skip-worktree", "src/mul.py")
    (root / "src/mul.py").unlink()
    assert merge_report(open_core(root), before, run_full=False).untraced == ("src/mul.py",)


def test_a_deleted_file_a_requirement_still_links_to_is_a_broken_link(tmp_path: Path) -> None:
    root, feat = _with_old_source(tmp_path)
    rule = root / ".iaso/requirements/SR-007.md"
    rule.parent.mkdir(parents=True, exist_ok=True)
    rule.write_text(record("SR-007", "multiply", statement="It multiplies.", examples=[ex(1)],
                           links=[link("implemented_by", path="src/old.py")]), encoding="utf-8")
    commit_all(root, "a requirement links the file")
    run_git(feat, "merge", "-q", "--no-verify", "main")
    (feat / "src/old.py").unlink()
    commit_all(feat, "delete linked source")
    text = "\n".join(render(_both_checks(root)[0]))
    assert "dangling" in text and "SR-007" in text, text
