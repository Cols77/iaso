"""SR-376: an ordinary read orders the log without the judge entries, so its time does not grow with
them, and shows the same; every reader that uses those entries still gets them."""

from __future__ import annotations

import io
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from core.test_log_compaction import put
from mergedriver.mdhelpers import ex, record, write_record

from iaso import cli, log
from iaso.api import open_core
from iaso.hosts.claude_code import session_start

pytestmark = pytest.mark.sr("SR-376")
SESSION = "11111111-2222-3333-4444-555555555555"


@pytest.fixture
def judged(repo: Path) -> Path:
    """A live record with one judge entry of every kind of use, and other entries around them."""
    write_record(repo, record("SR-001", "a rule in use", statement="s", examples=[ex(1)]))
    put(repo, "prompt", {"text": "a wish", "digest": "sha256:" + "1" * 64})
    for payload in (
            {"action": "fidelity", "subject": "SR-001", "verdict": "drifts", "tier": "accept",
             "confidence": 0.9, "backend": "host-agent", "fingerprint": "f", "note": "",
             "requirement_hash": open_core(repo).index()["SR-001"].hash, "end_hashes": {}},
            {"action": "contradiction", "subject": "SR-001", "verdict": "no", "pair": "p",
             "confidence": 0.8, "backend": "judge:m-1", "model_version": "m-1"},
            {"action": "conflict-compatibility", "subject": "IC-1", "pair": ["a", "b"],
             "verdict": "likely compatible", "backend": "judge:m-1"}):
        put(repo, "judgment", payload)
    put(repo, "job-note", {"kind": "k", "job": "j", "detail": "d"}, at="2026-10-02T10:00:00Z")
    return repo


def _start(repo: Path) -> str:
    out = io.StringIO()
    data = {"session_id": SESSION, "cwd": str(repo), "source": "startup",
            "hook_event_name": "SessionStart", "transcript_path": ""}
    assert session_start.main(stdin=io.StringIO(json.dumps(data)), stdout=out, root=repo,
                              verify=None) == 0
    # with nothing to report it says nothing: what it kept for the status line is compared too
    kept = json.loads((repo / ".iaso/session/status.json").read_text("utf-8"))
    return out.getvalue() + json.dumps({k: v for k, v in kept.items() if k != "at"})


@pytest.mark.parametrize("read", ["brief", "status", "session start"])
def test_an_ordinary_read_shows_the_same_and_opens_no_judge_entry(
        judged: Path, read: str, capsys, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_start, "hook_budget", lambda name: (lambda root: 8000.0))

    def shown() -> str:
        shutil.rmtree(judged / ".iaso" / "session", ignore_errors=True)   # it saw nothing yet
        if read == "session start":
            return _start(judged)
        assert cli.main([read, "--root", str(judged)]) == 0
        return capsys.readouterr().out

    lean = shown()
    paths = open_core(judged).paths
    rows = json.loads(paths.log_chain_pack("events-lean").read_text("utf-8"))["files"]
    assert rows and not [n for n in rows if n.startswith("judgment/")]
    assert not paths.log_chain_pack("events").exists(), "a full read was made too"
    real = log.chain_order
    monkeypatch.setattr(log, "chain_order", lambda *a, **k: real(*a, **{**k, "bulk": True}))
    assert lean and shown() == lean
    assert paths.log_chain_pack("events").exists()


def test_every_user_of_the_judge_entries_still_sees_them(judged: Path, capsys) -> None:
    """Drift, the clarify gate, conflict cards and the judge's status, after a brief left the
    list without them behind."""
    from iaso.capture.autoapprove import _last_model_version
    from iaso.judgment.decider import DeciderBackend
    from iaso.judgment.fidelity import latest_judgments
    from iaso.mergedriver import conflicts
    from iaso.understand.cmd_intent import _logged_verdicts

    assert cli.main(["brief", "--root", str(judged)]) == 0
    core = open_core(judged)
    assert set(latest_judgments(core)) == {"SR-001"}                    # drift
    assert _logged_verdicts(core, ["SR-001"])                           # the clarify gate
    kept = SimpleNamespace(core=core, model="m-1", fallback_model="m-2")
    DeciderBackend.keep_contradictions(kept)
    assert len(kept._kept) == 1
    card = SimpleNamespace(ic="IC-1", hashes={"ours": "a", "theirs": "b"})
    assert conflicts._cached_judgment(core, card)                       # conflict cards
    assert _last_model_version(core) == "m-1"                           # the judge's status


def test_the_merge_checks_coverage_is_the_same_after_a_brief_a_status_and_a_session_start(
        repo: Path, capsys) -> None:
    """It decides whether a landing is held: one requirement judged to fit (no row), one judged to
    drift and one never judged, the same rows before and after the readings that skip."""
    from iaso.boundary.fidelity import fidelity_rows
    from iaso.judgment import fidelity

    ids = ["SR-001", "SR-002", "SR-003"]
    (repo / "a.py").write_text("a = 1\n", encoding="utf-8")
    for i in ids:
        write_record(repo, record(i, f"rule {i}", statement="s", examples=[ex(1)],
                                  links=[{"kind": "implemented_by", "path": "a.py"}]))
    fidelity.judge(open_core(repo), "SR-001", "fits", "it does what it says")
    fidelity.judge(open_core(repo), "SR-002", "drifts", "it does something else")
    before = fidelity_rows(open_core(repo), ids)
    assert [(r["id"], r["state"]) for r in before] == [("SR-002", "drifts"),
                                                       ("SR-003", "unjudged")]
    for command in ("brief", "status"):
        assert cli.main([command, "--root", str(repo)]) == 0
        assert fidelity_rows(open_core(repo), ids) == before
    _start(repo)
    assert fidelity_rows(open_core(repo), ids) == before


def test_a_read_that_names_them_gets_them_and_the_chain_counts_them(judged: Path) -> None:
    """After an ordinary read too, alone or with other kinds; and a new entry chains to the latest
    of any kind even when the head pointer is gone."""
    last = put(judged, "judgment", {"subject": "SR-001"}, at="2026-10-03T10:00:00Z")
    core = open_core(judged)
    assert not [e for e in core.events() if e.kind == "judgment"]
    assert len(list(core.log_read("events", ["judgment"]))) == 4
    assert len(core.events_of(["judgment"])) == 4
    both = [e.kind for e in core.events_of(["judgment", "job-note"])]
    assert both == ["judgment"] * 3 + ["job-note", "judgment"]
    assert log.last_of(core.paths, "events", ("judgment",), lambda e: True).digest == last["digest"]
    core.paths.log_head.unlink(missing_ok=True)
    assert core.log_append("events", "job-note", {"kind": "k"}).prev == last["digest"]
