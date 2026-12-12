"""M4: the link and log-integrity gates (exit 1), the claims listed and never held (SR-260
EX-4), and the exit precedence 1, 5, 4 (sp3 5, SR-049)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from merge_helpers import commit, project, repin_all, write

from iaso import approvals
from iaso.api import open_core
from iaso.boundary import merge_report, render

pytestmark = pytest.mark.sr("SR-260")


@pytest.fixture
def confirmed(repo: Path) -> tuple[Path, str]:
    project(repo)
    approvals.approve(open_core(repo), ["SR-001", "SR-002", "INT-001"])
    return repo, commit(repo, "project")


def _text(report) -> str:
    return "\n".join(render(report))


def test_undeclared_path_is_named_and_does_not_hold(confirmed) -> None:
    """SR-049 EX-1, SR-260 EX-4: a commit claiming SR-002 changes a path SR-002 does not
    declare: named with the fix, not held on."""
    root, sha = confirmed
    write(root, "src/pkg/extra.py", "y = 1\n")
    commit(root, "extra\n\nSR: SR-002")
    report = merge_report(open_core(root), sha, run_full=False)
    assert [u["path"] for u in report.claims["undeclared"]] == ["src/pkg/extra.py"]
    # the claim never holds; the path no requirement owns does, on a branch no loop closed
    # (SR-200 EX-13), and the full run no one recorded yet (SR-254)
    assert report.exit == 1, _text(report)
    assert report.verification.get("full_pending")
    text = _text(report)
    assert "untraced source holds the merge:" in text and "log integrity: ok" in text
    assert "undeclared path src/pkg/extra.py" in text
    assert "iaso link SR-002 implemented_by src/pkg/extra.py" in text


def test_unclaimed_commit_with_required_trailer_is_listed(confirmed) -> None:
    root, sha = confirmed
    write(root, ".iaso/claims.yaml", "require_trailer: true\n")
    write(root, "src/pkg/mod.py", "def add(a, b):\n    return b + a\n")
    repin_all(root)
    commit(root, "no trailer")
    report = merge_report(open_core(root), sha, run_full=False)
    assert report.claims["unclaimed_commits"]
    assert report.exit == 5 and report.verification.get("full_pending")   # SR-254 only
    assert "no SR: trailer" in _text(report)


def test_stale_link_on_touched_record_exits_1(confirmed) -> None:
    """SR-049 EX-2: the implemented_by end moved and was not repinned."""
    root, sha = confirmed
    write(root, "src/pkg/mod.py", "def add(a, b):\n    return b + a\n")
    report = merge_report(open_core(root), sha, run_full=False)
    stale = [row for row in report.links if row["state"] == "stale"]
    assert [row["link"] for row in stale] == ["SR-001#1"]
    assert report.exit == 1
    text = _text(report)
    assert "stale link SR-001#1 implemented_by src/pkg/mod.py (target moved)" in text
    assert "iaso repin SR-001#1" in text


def test_dangling_link_exits_1(confirmed) -> None:
    root, sha = confirmed
    (root / "src" / "pkg" / "mod.py").unlink()
    report = merge_report(open_core(root), sha, run_full=False)
    assert any(row["state"] == "dangling" and row["link"] == "SR-001#1"
               for row in report.links)
    assert report.exit == 1
    assert "dangling link SR-001#1" in _text(report)


def test_exit_precedence_1_5_4(confirmed) -> None:
    """SR-049 EX-3, SR-260 EX-6: a failing confirmed acceptance test holds (5) beside an
    unconfirmed touched record and an undeclared path (listed); a broken log beats both."""
    root, sha = confirmed
    from iaso.verify import open_verify

    write(root, "src/pkg/mod.py", "def add(a, b):\n    return a - b\n")
    open_verify(open_core(root)).run(nodes=["tests/test_mod.py"])
    write(root, ".iaso/requirements/SR-002.md",
          "---\nid: SR-002\ntitle: Other\nstatement: Changed.\n---\n")
    write(root, "notes.txt", "n\n")
    repin_all(root)
    commit(root, "break add\n\nSR: SR-001\nSR: SR-002")
    report = merge_report(open_core(root), sha, run_full=False)
    assert report.failing and any(a["id"] == "SR-002" for a in report.awaiting)
    assert report.claims["undeclared"]   # notes.txt is undeclared: listed only
    assert report.exit == 5, _text(report)
    from logutil import entries, tamper

    index = next(i for i, e in enumerate(entries(root, "events"))
                 if "INT-001" in json.dumps(e["payload"]))
    tamper(root, "events", index, lambda t: t.replace("INT-001", "SR-009", 1))
    report = merge_report(open_core(root), sha, run_full=False)
    assert report.integrity and report.exit == 1
