"""SR-454 (P4): a test run's entry records each test once, compactly, and every reader reads
slim and today's entries alike."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # logutil, logs.gitrepo

from logs.gitrepo import make_repo  # noqa: E402
from logutil import legacy_entry  # noqa: E402

from iaso import log  # noqa: E402
from iaso.api import open_core  # noqa: E402
from iaso.boundary import fullrun  # noqa: E402
from iaso.normalize import canonical_json  # noqa: E402
from iaso.paths import IasoPaths  # noqa: E402
from iaso.verify import evidence as ev  # noqa: E402

pytestmark = pytest.mark.sr("SR-454")

H = "sha256:" + "ab" * 32


def _payload(tests: int = 3500, files: int = 250) -> dict:
    """A full run shaped like a real one: per node id, outcome, closure, hash, attempts, time;
    test names as long as the real ones (about 50 characters) and 700 tracked files."""
    nodes = []
    for i in range(tests):
        f = i % files
        name = f"test_a_behaviour_with_a_name_as_long_as_ours_here_{i:04d}"  # real ones are long
        nodes.append({"id": f"tests/a{f % 20}/test_{f}.py::{name}",
                      "outcome": "passed" if i % 97 else "failed",
                      "closure": "sha256:" + f"{f:02x}" * 32,
                      "test_hash": "sha256:" + f"{i:016x}" * 4,
                      "duration_s": 0.01 * (i % 7), "attempts": ["passed"]})
    return {"run_id": "r1", "full": True, "exit_status": 1, "collection_errors": [],
            "env": {"env_key": H, "identity": H}, "tree": {"head": "a" * 40},
            "files": {f"src/iaso/mod{i}.py": H for i in range(700)}, "nodes": nodes}


def _write_legacy(root: Path, payload: dict) -> Path:
    folder = IasoPaths(root).log_kind_dir("test-run")
    folder.mkdir(parents=True, exist_ok=True)
    raw = legacy_entry("test-run", payload, None)
    path = folder / log.migrated_name(raw)
    path.write_bytes(canonical_json(raw) + b"\n")
    return path


def _index(entries) -> dict:
    index = ev._empty_index()
    for e in entries:
        ev.apply_entry(index, e.payload, "")
    return index["nodes"], index.get("full")


def test_a_full_run_entry_is_at_most_half_todays_size(tmp_path: Path) -> None:
    """EX-1."""
    payload = _payload()
    today = _write_legacy(make_repo(tmp_path / "old"), payload).stat().st_size
    core = open_core(make_repo(tmp_path / "new"))
    core.log_append("evidence", "test-run", payload)
    folder = IasoPaths(tmp_path / "new").log_kind_dir("test-run")
    slim = max(p.stat().st_size for p in folder.glob("*.json"))
    assert slim * 2 <= today, (slim, today)


def test_each_closure_hash_is_listed_once_and_no_redundant_attempts(tmp_path: Path) -> None:
    core = open_core(make_repo(tmp_path / "r"))
    core.log_append("evidence", "test-run", _payload(600, 20))
    folder = IasoPaths(tmp_path / "r").log_kind_dir("test-run")
    text = next(folder.glob("*.json")).read_text(encoding="utf-8")
    closure = log._pack_hash("sha256:" + f"{3:02x}" * 32)
    assert text.count(closure) == 1
    assert text.count('"attempts"') == 0


def test_a_slim_entry_reads_as_todays_for_verification(tmp_path: Path) -> None:
    """EX-2: outcome, test hash, closure and duration of every node come back the same."""
    payload = _payload(400, 10)
    core = open_core(make_repo(tmp_path / "new"))
    core.log_append("evidence", "test-run", payload)
    slim = _index(core.log_read("evidence", kinds=["test-run"]))
    old_root = make_repo(tmp_path / "old")
    _write_legacy(old_root, payload)
    old = _index(open_core(old_root).log_read("evidence", kinds=["test-run"]))
    assert slim == old


def test_todays_entry_reads_unchanged_by_the_landing_and_the_merge_check(tmp_path: Path) -> None:
    """EX-3: the latest full run of an entry in today's format is its payload, as before."""
    payload = _payload(50, 5)
    root = make_repo(tmp_path / "old")
    _write_legacy(root, payload)
    latest = fullrun.latest_full_run(open_core(root))
    assert latest is not None and latest["nodes"] == payload["nodes"]
    assert fullrun.clean_pass(latest) == fullrun.clean_pass(payload)


def test_a_slim_entry_gives_the_landing_the_same_latest_full_run(tmp_path: Path) -> None:
    payload = _payload(50, 5)
    core = open_core(make_repo(tmp_path / "new"))
    core.log_append("evidence", "test-run", payload)
    latest = fullrun.latest_full_run(core)
    assert latest is not None
    assert {n["id"]: (n["outcome"], n["closure"], n["test_hash"]) for n in latest["nodes"]} == \
        {n["id"]: (n["outcome"], n["closure"], n["test_hash"]) for n in payload["nodes"]}
    assert json.dumps(fullrun.clean_pass(latest))


def test_an_earlier_slim_entry_with_hex_hashes_reads_the_same() -> None:
    """EX-2: entries already written with the 64 hex characters still read."""
    payload = _payload(20, 4)
    old = log.slim_test_run(payload)
    old["slim"]["closures"] = [log._unpack_hash(c)[7:] for c in old["slim"]["closures"]]
    for rows in old["slim"]["files"].values():
        for row in rows:
            row[2] = log._unpack_hash(row[2])[7:]
    new = log.expand_test_run(log.slim_test_run(payload))
    assert log.expand_test_run(old)["nodes"] == new["nodes"]
    assert log.expand_test_run(old)["nodes"][0]["test_hash"] == payload["nodes"][0]["test_hash"]


@pytest.mark.sr("SR-322")
def test_the_tamper_check_reads_a_slim_entry_as_stored(tmp_path: Path) -> None:
    """SR-322 EX-2 on the slim format: the digest is of the stored compact entry, so a slim
    entry verifies clean, and a hand-edited row in it is reported."""
    root = make_repo(tmp_path / "r")
    paths = IasoPaths(root)
    entry = log.append(paths, "evidence", "test-run", _payload(tests=50, files=5))
    path = paths.log_kind_dir("test-run") / entry.name.split("/", 1)[1]
    assert "slim" in json.loads(path.read_bytes())["payload"], "the premise: stored slim"
    assert log.verify_chain(paths, "evidence") == []

    raw = json.loads(path.read_bytes())
    rows = next(iter(raw["payload"]["slim"]["files"].values()))
    rows[0][1] = "failed" if rows[0][1] == "passed" else "passed"
    path.write_bytes(canonical_json(raw) + b"\n")
    assert any(entry.name.split("/", 1)[1] in p for p in log.verify_chain(paths, "evidence"))
