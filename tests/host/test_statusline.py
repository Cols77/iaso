"""H3: the status snapshot and the status line (spec 6.6, 12.5)."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from fakes import FakeVerify

from iaso.api import open_core
from iaso.contracts import FullPending, NodeEvidence, StatusSnapshot
from iaso.hosts.claude_code import snapshot, statusline

pytestmark = pytest.mark.sr("SR-263")

SR1 = "---\nid: SR-001\ntitle: One\nstatement: s1\n---\n"
SR2 = "---\nid: SR-002\ntitle: Two\nstatement: s2\n---\n"


def _snap(**fields) -> StatusSnapshot:
    base = dict(at="2026-10-06T04:00:00Z", requirements_total=14, requirements_confirmed=12,
                proposed=2, stale_links=1, dangling_links=0, tests="ok")
    base.update(fields)
    return StatusSnapshot(**base)


def _line(repo: Path, snap: StatusSnapshot | None) -> str:
    if snap is not None:
        snapshot.write_snapshot(repo, snap)
    out = io.StringIO()
    assert statusline.main(root=repo, stdin=io.StringIO(""), stdout=out) == 0
    return out.getvalue().strip()


def test_renders_line_from_snapshot(repo: Path) -> None:
    """The status line is the status card (sp5 4.1, SR-061)."""
    assert _line(repo, _snap()) == "iaso ▲ drift · SR 12/14 ok · 2 waiting on a judge · 1 stale"
    assert _line(repo, _snap(tests="regression", regressions=("t::a",), ask=1)) == (
        "iaso ✗ regression · SR 12/14 ok · 2 waiting on a judge · 1 stale · 1 question")
    assert "✗ failing" in _line(repo, _snap(tests="failing", failing=("a", "b")))
    assert "2 failing" in _line(repo, _snap(tests="failing", failing=("a", "b")))


def test_full_pending_shown_only_when_pending(repo: Path) -> None:
    assert "full pending" not in _line(repo, _snap(full_pending=False))
    assert _line(repo, _snap(full_pending=True, full_pending_reasons=("uv.lock",))) == (
        "iaso ▲ drift · SR 12/14 ok · 2 waiting on a judge · 1 stale · full pending "
        "(run: iaso tests run --full)")


def test_missing_snapshot(repo: Path) -> None:
    assert _line(repo, None) == "iaso | no status yet"
    (repo / ".iaso" / "session").mkdir(parents=True, exist_ok=True)
    (repo / ".iaso" / "session" / "status.json").write_text("{broken", encoding="utf-8")
    assert _line(repo, None) == "iaso | no status yet"


def test_root_from_status_line_input(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    snapshot.write_snapshot(repo, _snap())
    out = io.StringIO()
    stdin = io.StringIO(json.dumps({"workspace": {"project_dir": str(repo)}}))
    statusline.main(stdin=stdin, stdout=out)
    assert out.getvalue().startswith("iaso ▲ drift · SR 12/14 ok")


def test_snapshot_written_with_version(repo: Path) -> None:
    snapshot.write_snapshot(repo, _snap(failing=("x",)))
    data = json.loads((repo / ".iaso" / "session" / "status.json").read_text("utf-8"))
    assert data["v"] == 1 and data["failing"] == ["x"] and data["requirements_total"] == 14


def test_build_snapshot_from_core_and_verify(repo: Path, write_record) -> None:
    write_record(repo, SR1)
    write_record(repo, SR2)
    core = open_core(repo)
    verify = FakeVerify(pending=FullPending(True, ("uv.lock",)))
    snap = snapshot.build_snapshot(
        core, verify=verify,
        evidence={"t::a": NodeEvidence("t::a", "fresh-pass"),
                  "t::b": NodeEvidence("t::b", "fresh-fail", regression=True)},
        ask=1)
    assert snap.requirements_total == 2 and snap.requirements_confirmed == 0
    assert snap.proposed == 2
    assert snap.tests == "regression" and snap.regressions == ("t::b",)
    assert snap.full_pending and snap.full_pending_reasons == ("uv.lock",)
    assert snap.ask == 1


def test_snapshot_tests_states() -> None:
    def tests_of(*states: tuple[str, bool]) -> str:
        evidence = {f"n{i}": NodeEvidence(f"n{i}", s, regression=r)
                    for i, (s, r) in enumerate(states)}
        return snapshot.tests_state(evidence)[0]

    assert tests_of(("fresh-pass", False), ("flaky-pass", False)) == "ok"
    assert tests_of(("fresh-pass", False), ("fresh-fail", False)) == "failing"
    assert tests_of(("fresh-pass", False), ("none", False)) == "not-run"
    assert tests_of(("stale", False)) == "not-run"
    assert tests_of(("fresh-fail", True), ("fresh-fail", False)) == "regression"
    assert snapshot.tests_state(None)[0] == "unknown"
    assert snapshot.tests_state({})[0] == "unknown"


@pytest.mark.sr("SR-337")
def test_awaiting_counts_questions_and_no_card(repo: Path, write_record) -> None:
    """SR-337: ``awaiting`` in status.json, the band's "N await you": a judge question not
    answered on an unconfirmed record, in any session. A card left in a store counts for
    nothing (report-ec092f5e: the band said 73 while /iaso status said 29)."""
    from iaso.understand import judge

    write_record(repo, SR1)
    core = open_core(repo)
    asked = judge.questions_path(repo, "s1")
    asked.parent.mkdir(parents=True)
    asked.write_text(json.dumps([{"key": "k1", "question": "Which one?", "records": [
        {"id": "SR-001", "hash": core.index()["SR-001"].hash}]}]), encoding="utf-8")
    cards = repo / ".iaso" / "session" / "s2" / "cards.json"
    cards.parent.mkdir(parents=True)
    cards.write_text(json.dumps({"cards": [{"id": "clarify:SR-001", "status": "open"},
                                           {"id": "clarify:SR-002", "status": "closed"}]}),
                     encoding="utf-8")
    assert snapshot.build_snapshot(core).awaiting == 1
    from iaso.present.cards import awaiting_lines
    assert "1 question" in awaiting_lines(core, core.status())[0]    # the same as /iaso status
    snapshot.write_snapshot(repo, _snap())
    snapshot.refresh_counts(open_core(repo))  # the worker after a turn brings it up to date
    data = json.loads((repo / ".iaso" / "session" / "status.json").read_text("utf-8"))
    assert data["awaiting"] == 1


def test_judged_record_is_not_waiting_on_a_judge(repo: Path, write_record) -> None:
    """report-5d408743: a verdict of the current version confirms nothing, yet the record is
    no longer waiting on a judge, in status and in the review alike."""
    from iaso.present import review
    from iaso.present.cards import awaiting_lines

    write_record(repo, SR1)
    core = open_core(repo)
    assert snapshot.build_snapshot(core).proposed == 1
    assert any("waiting on a judge" in x for x in awaiting_lines(core, core.status()))
    from understand.fakes import as_worker

    with as_worker(repo, "s1"):     # a verdict is a worker-only kind
        core.log_append("events", "verdict", {"id": "SR-001",
                                              "hash": core.index()["SR-001"].hash,
                                              "verdict": "supported", "score": 0.9})
    core = open_core(repo)
    assert snapshot.build_snapshot(core).proposed == 0      # report-cf1d0c0d
    assert not any("waiting on a judge" in x for x in awaiting_lines(core, core.status()))
    assert not any("waiting on a judge" in x for x in review._awaiting(core, None))
