"""INT-143, SR-464: four job sizes, a default model per provider for each, changed per provider
(``understand.models.<provider>.<level>``), and Codex's own model when the account lacks the
default (said once)."""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

import pytest
from fakecommand import system_path

from iaso.api import Core
from iaso.config import config_from_mapping, model_of
from iaso.understand import dispatch
from understand.providers_helpers import (
    JOB,
    SCHEMA,
    fake_commands,
    model_asked,
    started,
    write_yaml,
)

pytestmark = pytest.mark.sr("SR-464")
LEVELS = ("haiku", "sonnet", "opus", "fable")


def _config(**models):
    return config_from_mapping({"understand": {"models": models}} if models else {})


def test_codex_defaults_of_the_four_levels() -> None:
    config = _config()
    assert [model_of(config, level, "codex") for level in LEVELS] \
        == ["gpt-6-luna", "gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.2-astra"]


def test_report_482c4deb_hermes_gets_a_free_model_for_every_level() -> None:
    from iaso.hosts.hermes.models import DEFAULT_MODEL

    levels = {"haiku": "haiku", "sonnet": "sonnet", "opus": "sonnet", "fable": "sonnet"}
    capped = config_from_mapping({"understand": {"levels": levels}})   # a level names a level
    for config in (_config(), capped):
        assert {model_of(config, level, "hermes") for level in LEVELS} == {DEFAULT_MODEL}
    assert DEFAULT_MODEL.endswith(":free")
    assert model_of(capped, "opus", "codex") == "gpt-6.2-sol"
    assert model_of(_config(hermes={"haiku": "x/y"}), "haiku", "hermes") == "x/y"


def test_claude_defaults_are_the_claude_models() -> None:
    config = _config()
    assert [model_of(config, level, "claude-code") for level in LEVELS] == list(LEVELS)


def test_changing_the_codex_sonnet_model_leaves_claude_unchanged() -> None:
    config = _config(codex={"sonnet": "gpt-x"})
    assert model_of(config, "sonnet", "codex") == "gpt-x"
    assert model_of(config, "sonnet", "claude-code") == "sonnet"
    assert model_of(config, "haiku", "codex") == "gpt-6-luna"


def test_a_level_iaso_does_not_know_is_refused_naming_the_four() -> None:
    with pytest.raises(ValueError) as raised:
        config_from_mapping({"understand": {"models": {"codex": {"tiny": "gpt-x"}}}})
    text = str(raised.value)
    assert all(level in text for level in LEVELS)


@pytest.fixture
def codex_world(tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv("IASO_FAKE_DISPATCH", raising=False)
    monkeypatch.setenv("IASO_HOME", str(tmp_path / "home"))
    write_yaml(tmp_path / "home" / "config.yaml", {"understand": {"dispatch": "codex"}})
    return repo


def _run(core: Core, level: str, steps: list[str]) -> None:
    dispatch.configured(core, session="sc", model=level).run(
        JOB, system="S", user="U", schema=SCHEMA, on_step=steps.append)


def test_a_judge_job_runs_on_the_smallest_codex_model(codex_world, monkeypatch, tmp_path) -> None:
    bin_dir = fake_commands(tmp_path / "bin", claude=False)
    monkeypatch.setenv("PATH", str(bin_dir))
    _run(Core(codex_world), "haiku", [])
    assert model_asked(started(bin_dir, "codex")[0]) == "gpt-6-luna"


def test_a_fix_diagnosed_at_the_opus_level_runs_on_astra(
        codex_world, monkeypatch, tmp_path) -> None:
    bin_dir = fake_commands(tmp_path / "bin", claude=False)
    monkeypatch.setenv("PATH", str(bin_dir))
    _run(Core(codex_world), "opus", [])
    assert model_asked(started(bin_dir, "codex")[0]) == "gpt-6.2-astra"


def test_the_project_may_choose_the_models_of_a_provider(
        codex_world, monkeypatch, tmp_path) -> None:
    bin_dir = fake_commands(tmp_path / "bin", claude=False)
    monkeypatch.setenv("PATH", str(bin_dir))
    write_yaml(codex_world / ".iaso" / "config.yaml",
               {"understand": {"models": {"codex": {"sonnet": "gpt-x"}}}})
    _run(Core(codex_world), "sonnet", [])
    assert model_asked(started(bin_dir, "codex")[0]) == "gpt-x"


def test_an_account_without_the_default_falls_back_to_codexs_own_model_said_once(
        codex_world, monkeypatch, tmp_path) -> None:
    bin_dir = fake_commands(tmp_path / "bin", claude=False, codex_reject_model="gpt-6-luna")
    monkeypatch.setenv("PATH", str(bin_dir))
    core, steps = Core(codex_world), []
    _run(core, "haiku", steps)
    _run(core, "haiku", steps)
    calls = started(bin_dir, "codex")
    assert model_asked(calls[-1]) is None               # Codex's own model: no -m
    said = [s for s in steps if "gpt-6-luna" in s]
    assert len(said) == 1                               # once, not at every job


def test_a_model_chosen_for_claude_is_the_one_every_claude_run_starts_with(
        tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.evaluate import owner, proofcheck
    from iaso.selfdebug import FixerDispatcher

    monkeypatch.delenv("IASO_FAKE_DISPATCH", raising=False)
    monkeypatch.setenv("IASO_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")
    bin_dir = fake_commands(tmp_path / "bin", codex=False)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{system_path()}")
    write_yaml(repo / ".iaso" / "config.yaml",
               {"understand": {"models": {"claude-code": {"sonnet": "haiku", "haiku": "m-own"}}}})
    with contextlib.suppress(Exception):   # the fake claude gives no answer; its argv counts
        FixerDispatcher(root=repo)(round=1, worktree=repo, model="sonnet")
    argv = started(bin_dir, "claude")[0]
    assert argv[argv.index("--model") + 1] == "haiku"
    assert owner.ScriptedOwner(root=repo).dispatcher.model == "m-own"
    asked = []

    def claude(*_args, model, **_kw):
        asked.append(model)
        return {"error": "stop here"}

    proofcheck.evaluate(repo, "INT-1", "subject", claude=claude, binary="claude")
    assert asked == ["haiku"]
