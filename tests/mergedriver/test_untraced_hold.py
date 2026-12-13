"""SR-200 EX-7, EX-8, EX-13 to EX-15 (INT-155, DEC-756): a merge into the default branch from a
branch no intent loop closed holds on untraced source (exit 1, naming each path and the way to
resolve it); a branch a loop closed only lists it; a merge into a work branch never holds on it."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso.api import open_core
from iaso.boundary import merge_report, render
from mergedriver.mdhelpers import commit_all, make_repo, run_git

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
