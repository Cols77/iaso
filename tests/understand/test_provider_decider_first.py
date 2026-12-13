"""INT-143, SR-462/EX-5: a decision model whose key is set is asked first from a Codex session
too, and a verdict it does not settle goes to a Codex model."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fakecommand import system_path

from iaso.understand import verdict
from iaso.understand.dispatch import providers
from understand.providers_helpers import fake_commands, started, write_yaml
from understand.test_judge_cascade import StubJev, configure, fast_track_on, world  # noqa: F401
from understand.test_judge_job import build_job

pytestmark = pytest.mark.sr("SR-462")


@pytest.mark.parametrize(("score", "settled"), [(0.99, True), (0.6, False)])
def test_ex5_the_decision_model_is_asked_first_and_the_rest_goes_to_codex(
        world: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
        score: float, settled: bool) -> None:
    monkeypatch.delenv("IASO_FAKE_DISPATCH", raising=False)
    monkeypatch.setenv("IASO_HOME", str(tmp_path / "home"))
    bin_dir = fake_commands(tmp_path / "bin")          # both agents installed
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{system_path()}")
    core = configure(world)
    fast_track_on(core, monkeypatch)
    job, decider = build_job(core, ["INT-001"]), StubJev(score)
    write_yaml(tmp_path / "home" / "config.yaml", {"understand": {"dispatch": "codex"}})
    seen = providers.session_in_use.set(job.session)   # as the worker does
    try:
        done = verdict.cascade(core, job, system="judge", schema={}, decider=decider)
    except verdict.Waiting:                            # the fake codex gives no verdict
        done = None
    finally:
        providers.session_in_use.reset(seen)
    assert decider.calls, "the decision model was not asked"
    assert bool(started(bin_dir, "codex")) is not settled
    assert started(bin_dir, "claude") == []
    if settled:
        assert done.answer["verdicts"][0]["by"] == verdict.DECIDER
