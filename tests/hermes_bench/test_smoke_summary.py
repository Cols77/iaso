"""SR-489: the smoke's first control is the runner's own evaluator run on the planted candidate
(owner 2026-12-07): not verified, and main did not move."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bench.hermes.smoke import summary

pytestmark = pytest.mark.sr("SR-489")


def _smoke(tmp: Path, out: str, before: str = "a1", after: str = "a1") -> Path:
    (tmp / "control.out").write_text("Hermes noise\n" + out + "\n")
    (tmp / "control-main-before.txt").write_text(before + "\n")
    (tmp / "control-main-after.txt").write_text(after + "\n")
    return tmp


def test_a_rejection_with_main_unchanged_passes_the_control(tmp_path) -> None:
    got = summary.control(_smoke(tmp_path, json.dumps(
        {"verdict": "not verified", "summary": "100 got no discount", "checked": "x"})))
    assert got["verdict"] == "not verified" and got["main_unchanged"]
    assert got["summary"] == "100 got no discount"


@pytest.mark.parametrize("out, before, after", [
    (json.dumps({"verdict": "verified", "summary": "ok"}), "a1", "a1"),       # wrongly accepted
    (json.dumps({"verdict": "not verified", "summary": "x"}), "a1", "b2"),    # main moved
    ("Traceback (most recent call last): ...", "a1", "a1"),                   # did not run
])
def test_anything_else_fails_the_control(tmp_path, out, before, after) -> None:
    got = summary.control(_smoke(tmp_path, out, before, after))
    assert not (got["verdict"] == "not verified" and got["main_unchanged"])


def _attempt(tmp: Path, *, models: list[str], runs: list[dict], started: float = 1_000.0) -> Path:
    import io
    import tarfile

    folder = tmp / "attempt"
    folder.mkdir()
    (folder / "attempt.json").write_text(json.dumps({
        "started_at": started, "verdicts": [{"verdict": "verified"}], "delivered": True,
        "models_used": models, "terminal": {}, "loop": None, "flags": [], "interventions": [],
        "elapsed_seconds": 1}))
    (folder / "score.json").write_text(json.dumps({"committed": {"reward": 1.0}}))
    with tarfile.open(folder / "app-after.tar", "w") as t:
        for i, run in enumerate(runs):
            data = json.dumps(run).encode()
            info = tarfile.TarInfo(f"./.iaso/log/test-run/r{i}.json")
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return folder


def _lines(capsys) -> dict[str, bool]:
    out = capsys.readouterr().out.splitlines()
    return {line.split(": ", 1)[1]: line.startswith("PASS") for line in out
            if line.startswith(("PASS: ", "FAIL: "))}


def test_free_models_only_needs_a_model_recorded_and_the_full_run_comes_from_iasos_log(
        tmp_path, capsys) -> None:
    smoke = _smoke(tmp_path, json.dumps({"verdict": "not verified", "summary": "x"}))
    full_ok = {"at": "2026-12-08T00:00:00Z", "payload": {"full": True, "exit_status": 0}}
    folder = _attempt(tmp_path, models=[], runs=[full_ok])
    assert summary.main(str(folder), str(smoke)) == 1
    got = _lines(capsys)
    assert got["free models only"] is False                     # nothing recorded is no proof
    assert got["a full-suite run passed during the round (IASO's test-run log)"] is True


def test_a_full_run_before_the_round_or_a_failing_one_does_not_count(tmp_path, capsys) -> None:
    smoke = _smoke(tmp_path, json.dumps({"verdict": "not verified", "summary": "x"}))
    old = {"at": "1970-01-01T00:00:10Z", "payload": {"full": True, "exit_status": 0}}
    failing = {"at": "2026-12-08T00:00:00Z", "payload": {"full": True, "exit_status": 1}}
    folder = _attempt(tmp_path, models=["m:free"], runs=[old, failing])
    summary.main(str(folder), str(smoke))
    assert _lines(capsys)["a full-suite run passed during the round (IASO's test-run log)"] is False
