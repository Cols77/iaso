"""Owner rule 2026-12-22: a new tracked record or log entry holds no home or temp path (the repo
root is dropped, another home folder is ``~``, a temp folder ``<tmp>``); old entries are not
touched."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso import log
from iaso.api import open_core
from iaso.capture import proof
from iaso.normalize import scrub_paths
from iaso.paths import IasoPaths

pytestmark = pytest.mark.sr("SR-253")

INT = "---\nid: INT-001\ntitle: Grounded\nquote: q\nreadback: Ground the work.\n---\n"
SR = "---\nid: SR-001\ntitle: Thing\nstatement: The thing works.\n---\n"


def test_scrub_paths_forms() -> None:
    root = Path("/work/repo")
    assert scrub_paths("see /work/repo/run/out.txt", root) == "see run/out.txt"
    assert scrub_paths("/home/colin/x/y.txt and /Users/bob/z", None) == "~/x/y.txt and ~/z"
    assert scrub_paths("C:/Users/jo/proj/a.txt", None) == "~/proj/a.txt"
    assert scrub_paths("C:\\Users\\jo\\proj", None) == "~\\proj"
    assert scrub_paths("/tmp/claude-1000/s/a.txt", None) == "<tmp>/claude-1000/s/a.txt"
    assert scrub_paths({"a": ["/home/c/b"], "n": 3}, None) == {"a": ["~/b"], "n": 3}
    assert scrub_paths("src/home/colin.py", None) == "src/home/colin.py"
    ours = "C:\\Users\\jo\\AppData\\Local\\Temp\\repo"       # as Windows writes a path
    assert scrub_paths(f"{ours}\\run\\a.txt and {ours}/b.txt", ours) == "run\\a.txt and b.txt"
    assert scrub_paths(f"{ours}\\a.txt", None) == "<tmp>\\repo\\a.txt"


def test_the_log_writer_keeps_no_machine_path(tmp_path: Path) -> None:
    paths = IasoPaths(tmp_path)
    paths.log_dir.mkdir(parents=True)
    entry = log.append(paths, "events", "repin", {
        "where": f"{tmp_path}/run/out.txt", "home": "/home/colin/.iaso/x",
        "tmp": "/tmp/claude-1000/s/y", "win": "C:/Users/jo/z", "n": 1})
    assert entry.payload["where"] == "run/out.txt"
    assert entry.payload["home"] == "~/.iaso/x"
    assert entry.payload["tmp"] == "<tmp>/claude-1000/s/y"
    assert entry.payload["win"] == "~/z"
    assert entry.payload["n"] == 1


@pytest.fixture
def core(repo: Path, write_record):
    write_record(repo, INT)
    write_record(repo, SR)
    (repo / "run").mkdir()
    (repo / "run" / "out.txt").write_text("ok\n", encoding="utf-8")
    c = open_core(repo)
    proof.set_plan(c, "SR-001", "run the thing", "command", evaluator=True)
    return open_core(repo)


def test_proof_evidence_keeps_no_machine_path(core) -> None:
    record = proof.set_evidence(core, "SR-001", "https://x.test/home/a", "ran /home/colin/p/out"
                                f" and {core.root}/run/out.txt", passed=True)
    evidence = proof.evidence_of(record)
    assert evidence["summary"] == "ran ~/p/out and run/out.txt"
    link = proof.set_evidence(open_core(core.root), "SR-001", "file:///home/colin/out.txt",
                              "ok", passed=True)
    assert proof.evidence_of(link)["where"] == "file://~/out.txt"


def test_the_evaluators_verdict_entry_keeps_no_machine_path(core) -> None:
    proof.record_verdict(core, "SR-001", "verified", "saw /tmp/claude-1000/s/a",
                         "file:///home/colin/run/out.txt")
    core = open_core(core.root)
    entry = [e for e in core.events() if e.kind == proof.VERIFIED][-1]
    assert entry.payload["where"] == "file://~/run/out.txt"
    assert proof.evidence_of(core.index()["SR-001"])["summary"] == "saw <tmp>/claude-1000/s/a"


def test_a_test_run_entry_is_left_to_its_own_checksum(tmp_path: Path) -> None:
    """A ``test-run`` payload is summed (``self``) before it is appended: the log keeps it as
    given, and the writer scrubs its text fields before the sum."""
    paths = IasoPaths(tmp_path)
    paths.log_dir.mkdir(parents=True)
    entry = log.append(paths, "evidence", "test-run", {"nodes": [], "aborted": "/home/colin/x"})
    assert entry.payload["aborted"] == "/home/colin/x"


def test_merge_evidence_repeats_are_still_recognised(core) -> None:
    from iaso.boundary.fullrun import record_merge_evidence

    payload = {"base": "b", "fork": "f", "head": "h", "head_tree": "t",
               "dirty": [f"{core.root}/a.py"], "full_run": "r", "touched": [], "confirmed": []}
    first = record_merge_evidence(core, dict(payload))
    assert record_merge_evidence(open_core(core.root), dict(payload)) == first
