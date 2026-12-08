"""INT-143, SR-467: every model run is logged with its provider and model, a waiting job with
its provider and cause, and ``iaso models`` shows them to the owner. Fakes only."""

from __future__ import annotations

from pathlib import Path

import pytest
from evaluate.test_evaluate_on_codex import (  # noqa: F401  (fixtures and helpers)
    built,
    claude_starts,
    codex_session,
    install,
)

from iaso import cli
from iaso.api import Core
from iaso.config import model_of
from iaso.contracts import DispatchError, Job
from iaso.understand import dispatch
from understand.providers_helpers import SCHEMA, fake_commands, started, write_yaml

pytestmark = pytest.mark.sr("SR-467")
LIMIT = "You've hit your usage limit. Try again later."


@pytest.fixture
def world(tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name in ("IASO_FAKE_DISPATCH", "CLAUDE_PROJECT_DIR", "CLAUDE_CODE_ENTRYPOINT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("IASO_HOME", str(tmp_path / "home"))
    write_yaml(tmp_path / "home" / "config.yaml", {"understand": {"dispatch": "codex"}})
    return repo


def _job(kind: str) -> Job:
    return Job(id=f"{kind}-0123456789abcdef", kind=kind, session="sc", schema=f"{kind}.v1")


def _run(root: Path, job: Job, level: str = "haiku") -> None:
    dispatch.configured(Core(root), session="sc", model=level).run(
        job, system="S", user="U", schema=SCHEMA, on_step=lambda text: None)


def _shown(root: Path, capsys: pytest.CaptureFixture[str], *flags: str) -> str:
    capsys.readouterr()
    assert cli.main(["models", "--root", str(root), *flags]) == 0
    return capsys.readouterr().out


def _line(text: str, needle: str) -> str:
    found = [x for x in text.splitlines() if needle in x]
    assert found, f"{needle!r} is not listed in:\n{text}"
    return found[0]


def test_ex1_each_job_of_a_codex_session_is_listed_with_codex_and_its_model(
        world, monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.setenv("PATH", str(fake_commands(tmp_path / "bin", claude=False)))
    _run(world, _job("read"), "haiku")
    _run(world, _job("judge"), "opus")
    shown = _shown(world, capsys)
    config = Core(world).config
    read, judge = _line(shown, "read-0123456789abcdef"), _line(shown, "judge-0123456789abcdef")
    assert "codex" in read and model_of(config, "haiku", "codex") in read
    assert "codex" in judge and model_of(config, "opus", "codex") in judge
    assert "claude" not in shown.lower()


def test_ex1_the_listing_is_also_given_as_json(world, monkeypatch, tmp_path, capsys) -> None:
    import json

    monkeypatch.setenv("PATH", str(fake_commands(tmp_path / "bin", claude=False)))
    _run(world, _job("read"))
    rows = json.loads(_shown(world, capsys, "--json"))
    row = next(r for r in rows if r["job"] == "read-0123456789abcdef")
    assert row["provider"] == "codex" and row["model"] == model_of(Core(world).config,
                                                                   "haiku", "codex")


def test_a_self_fix_stage_is_listed_with_its_provider_and_model(
        world, monkeypatch, tmp_path, capsys) -> None:
    from iaso.selfdebug import FixerDispatcher

    monkeypatch.setenv("PATH", str(fake_commands(tmp_path / "bin", claude=False)))
    FixerDispatcher(schema=SCHEMA, session="sc", root=world)(
        round=1, worktree=world, model="sonnet")
    line = _line(_shown(world, capsys), "self-fix")
    assert "codex" in line and model_of(Core(world).config, "sonnet", "codex") in line


def test_ex2_a_job_that_waited_is_listed_waiting_with_its_provider_and_cause(
        world, monkeypatch, tmp_path, capsys) -> None:
    bin_dir = fake_commands(tmp_path / "bin", codex_fail=LIMIT)
    monkeypatch.setenv("PATH", str(bin_dir))
    with pytest.raises(DispatchError):
        _run(world, _job("read"))
    line = _line(_shown(world, capsys), "read-0123456789abcdef")
    assert "waiting" in line and "codex" in line and "usage limit" in line
    assert started(bin_dir, "claude") == []          # no other subscription was borrowed


def test_a_model_that_never_ran_lists_nothing_and_says_so(world, capsys) -> None:
    assert "no model" in _shown(world, capsys).lower()


def test_the_evaluator_of_a_codex_session_is_listed(built, codex_session, capsys) -> None:  # noqa: F811
    from iaso.api import open_core
    from iaso.evaluate import proofcheck

    install(codex_session)
    proofcheck.evaluate_proofs(open_core(built), ["SR-001"])
    assert claude_starts(codex_session) == 0
    line = _line(_shown(built, capsys), "evaluator")
    assert "codex" in line and model_of(open_core(built).config, "sonnet", "codex") in line


def test_a_default_model_the_account_lacks_is_listed_as_codexs_own_model(
        world, monkeypatch, tmp_path, capsys) -> None:
    bin_dir = fake_commands(tmp_path / "bin", claude=False, codex_reject_model="gpt-6-luna")
    monkeypatch.setenv("PATH", str(bin_dir))
    _run(world, _job("read"), "haiku")
    line = _line(_shown(world, capsys), "read-0123456789abcdef")
    assert "gpt-6-luna" not in line and "codex's own model" in line


def test_a_decision_model_call_is_listed_with_its_model(world, capsys) -> None:
    from iaso import modelruns

    modelruns.record(world, "judge-1", "judge", "decision-model", "heygen/x", "ran")
    line = _line(_shown(world, capsys), "judge-1")
    assert "decision-model" in line and "heygen/x" in line


def test_a_run_outside_any_repository_is_not_logged_and_does_not_fail() -> None:
    """batch ten (main 7660e5b7d7 + report-b2546e5d): a dispatcher built with no repository has
    no root; logging its failed run raised TypeError and hid the run's own error. ``record``
    never raises, as it says: with no root there is nothing to add to."""
    from iaso import modelruns

    modelruns.record(None, "j1", "read", "hermes", "x/y:free")
    modelruns.failed(None, "j1", "read", "hermes", "x/y:free", RuntimeError("boom"))
