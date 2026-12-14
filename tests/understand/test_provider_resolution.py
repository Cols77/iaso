"""INT-143, SR-462, SR-463, SR-465: a model run uses the provider iaso's settings name
(the owner's ``$IASO_HOME/config.yaml``, then the project's); no other subscription is borrowed.
The commands are fakes that log their starts. The provider comes from iaso's settings (the
owner's, then the project's), never from the agent a session was opened in."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso.api import Core
from iaso.contracts import DispatchError, NoModel, host_unavailable
from iaso.understand import dispatch
from iaso.understand.dispatch import providers
from understand.providers_helpers import (
    JOB,
    SCHEMA,
    fake_commands,
    started,
    write_command,
    write_yaml,
)

MARKER = "IASO_AGENT_SESSION"      # what a Codex session's shell carries (hosts.common)


@pytest.fixture
def world(tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """No agent variables, no fake-dispatch file, an empty iaso home."""
    for name in ("IASO_FAKE_DISPATCH", MARKER, "IASO_SESSION_ID", "CLAUDE_PROJECT_DIR",
                 "CODEX_THREAD_ID", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_ENTRYPOINT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("IASO_HOME", str(tmp_path / "home"))
    return repo


def _path(monkeypatch: pytest.MonkeyPatch, bin_dir: Path) -> Path:
    monkeypatch.setenv("PATH", str(bin_dir))
    return bin_dir


def _owner(tmp_path: Path, **understand) -> None:
    write_yaml(tmp_path / "home" / "config.yaml", {"understand": understand})


def _project(repo: Path, **understand) -> None:
    write_yaml(repo / ".iaso" / "config.yaml", {"understand": understand})


def _run(core: Core, **options) -> list[str]:
    steps: list[str] = []
    dispatch.configured(core, **options).run(JOB, system="S", user="U", schema=SCHEMA,
                                             on_step=steps.append)
    return steps


@pytest.mark.sr("SR-462")
def test_a_job_runs_on_the_owners_provider_and_claude_never_starts(
        world, monkeypatch, tmp_path) -> None:
    bin_dir = _path(monkeypatch, fake_commands(tmp_path / "bin"))
    _owner(tmp_path, dispatch="codex")
    core = Core(world)
    assert providers.provider_of(core, session="sc") == ["codex"]
    _run(core, session="sc", model="haiku")
    assert started(bin_dir, "codex") and started(bin_dir, "claude") == []


@pytest.mark.sr("SR-462")
def test_a_stage_runs_on_claude_when_the_owner_names_it_and_codex_never_starts(
        world, monkeypatch, tmp_path) -> None:
    bin_dir = _path(monkeypatch, fake_commands(tmp_path / "bin"))
    _owner(tmp_path, dispatch="claude-code")
    core = Core(world)
    assert providers.provider_of(core, session="sa", role="self-fix") == ["claude-code"]
    with pytest.raises(DispatchError):                 # the fake claude fails: it did start
        _run(core, session="sa", model="sonnet")
    assert started(bin_dir, "claude") and started(bin_dir, "codex") == []


@pytest.mark.sr("SR-463")
def test_a_codex_out_of_quota_waits_naming_codex_and_never_borrows_claude(
        world, monkeypatch, tmp_path) -> None:
    bin_dir = _path(monkeypatch, fake_commands(tmp_path / "bin",
                                               codex_fail="You've hit your usage limit"))
    _owner(tmp_path, dispatch="codex")
    with pytest.raises(DispatchError) as raised:
        _run(Core(world), session="sc", model="haiku")
    assert "codex" in str(raised.value) and "usage limit" in str(raised.value)
    assert host_unavailable(raised.value)               # so the job waits, not fails
    assert started(bin_dir, "claude") == []


@pytest.mark.sr("SR-463")
def test_no_setting_and_both_installed_uses_the_fixed_default_and_says_so_once(
        world, monkeypatch, tmp_path) -> None:
    bin_dir = _path(monkeypatch, fake_commands(tmp_path / "bin"))
    core = Core(world)
    names, notice = providers.resolve(core)
    assert names == ["claude-code"]
    assert "claude-code" in notice and "understand.dispatch" in notice
    lines: list[str] = []
    for _ in range(2):       # the fake claude fails: the notice comes before the run
        with pytest.raises(DispatchError):
            dispatch.configured(core).run(JOB, system="S", user="U", schema=SCHEMA,
                                          on_step=lines.append)
    assert sum("no provider is set" in line for line in lines) == 1
    assert started(bin_dir, "codex") == []


@pytest.mark.sr("SR-463")
def test_nothing_installed_and_nothing_set_says_which_setting(
        world, monkeypatch, tmp_path) -> None:
    _path(monkeypatch, fake_commands(tmp_path / "bin", codex=False, claude=False))
    with pytest.raises(NoModel) as raised:
        providers.provider_of(Core(world))
    assert "understand.dispatch" in str(raised.value)


@pytest.mark.sr("SR-463")
def test_no_agent_and_only_codex_installed_runs_on_codex(
        world, monkeypatch, tmp_path) -> None:
    bin_dir = _path(monkeypatch, fake_commands(tmp_path / "bin", claude=False))
    core = Core(world)
    assert providers.provider_of(core) == ["codex"]
    _run(core, model="haiku")
    assert started(bin_dir, "codex")


@pytest.mark.sr("SR-463")
def test_with_no_session_the_owners_default_comes_before_the_installed_one(
        world, monkeypatch, tmp_path) -> None:
    _path(monkeypatch, fake_commands(tmp_path / "bin"))
    write_yaml(tmp_path / "home" / "config.yaml", {"understand": {"dispatch": "codex"}})
    assert providers.provider_of(Core(world)) == ["codex"]


@pytest.mark.sr("SR-465")
def test_the_owners_own_setting_names_claude_for_the_evaluator_only(
        world, monkeypatch, tmp_path) -> None:
    _path(monkeypatch, fake_commands(tmp_path / "bin"))
    write_yaml(tmp_path / "home" / "config.yaml",
               {"understand": {"dispatch": "codex", "roles": {"evaluator": "claude-code"}}})
    core = Core(world)
    assert providers.provider_of(core, session="sc", role="evaluator") == ["claude-code"]
    assert providers.provider_of(core, session="sc", role="judge") == ["codex"]
    assert providers.provider_of(core, session="sc") == ["codex"]


@pytest.mark.sr("SR-465")
def test_the_owners_order_falls_to_codex_when_claude_is_out_of_quota(
        world, monkeypatch, tmp_path) -> None:
    bin_dir = fake_commands(tmp_path / "bin")
    # claude says its quota is used up
    write_command(bin_dir / "claude",
                  "import sys\nsys.stderr.write('usage limit reached\\n')\nsys.exit(1)\n")
    _path(monkeypatch, bin_dir)
    write_yaml(tmp_path / "home" / "config.yaml",
               {"understand": {"dispatch": "claude-code,codex"}})
    core = Core(world)
    assert providers.provider_of(core, session="sc") == ["claude-code", "codex"]
    steps = _run(core, session="sc", model="haiku")
    assert started(bin_dir, "codex")
    assert any("claude-code" in s and "codex" in s for s in steps)




@pytest.mark.sr("SR-465")
def test_the_owners_settings_beat_the_projects(world, monkeypatch, tmp_path) -> None:
    _path(monkeypatch, fake_commands(tmp_path / "bin"))
    _project(world, dispatch="claude-code")
    _owner(tmp_path, dispatch="codex")
    assert providers.provider_of(Core(world)) == ["codex"]


@pytest.mark.sr("SR-465")
def test_a_project_setting_alone_picks_the_provider(world, monkeypatch, tmp_path) -> None:
    _path(monkeypatch, fake_commands(tmp_path / "bin"))
    _project(world, dispatch="codex")
    assert providers.provider_of(Core(world)) == ["codex"]


@pytest.mark.sr("SR-465")
def test_a_role_setting_moves_only_that_role(world, monkeypatch, tmp_path) -> None:
    _path(monkeypatch, fake_commands(tmp_path / "bin"))
    _project(world, dispatch="codex")
    _owner(tmp_path, roles={"judge": "claude-code"})
    core = Core(world)
    assert providers.provider_of(core, role="judge") == ["claude-code"]
    assert providers.provider_of(core, role="evaluator") == ["codex"]


def _pick(tmp_path: Path, part: str, provider: str, model: str, **understand) -> None:
    _owner(tmp_path, parts={part: {"provider": provider, "model": model}}, **understand)


@pytest.mark.sr("SR-465")
def test_ex1_a_menu_pick_leads_but_the_owners_own_order_and_the_project_stay_below(
        world, monkeypatch, tmp_path) -> None:
    _path(monkeypatch, fake_commands(tmp_path / "bin"))
    _project(world, dispatch="codex")
    _pick(tmp_path, "evaluator", "claude-code", "opus")
    core = Core(world)
    # the owner's pick outranks the project's provider, and keeps it as the fallback
    assert providers.provider_of(core, role="evaluator") == ["claude-code", "codex"]
    assert providers.provider_of(core, role="judge") == ["codex"]   # every other job: codex


@pytest.mark.sr("SR-465")
def test_ex3_a_menu_pick_keeps_the_owners_ordered_fallback(
        world, monkeypatch, tmp_path) -> None:
    bin_dir = fake_commands(tmp_path / "bin")
    # claude says its quota is used up
    write_command(bin_dir / "claude",
                  "import sys\nsys.stderr.write('usage limit reached\\n')\nsys.exit(1)\n")
    _path(monkeypatch, bin_dir)
    _pick(tmp_path, "evaluator", "claude-code", "opus", dispatch="claude-code,codex")
    core = Core(world)
    assert providers.provider_of(core, role="evaluator") == ["claude-code", "codex"]
    steps = _run(core, session="sc", model="haiku", role="evaluator")
    assert started(bin_dir, "codex")
    assert all("opus" not in argv for argv in started(bin_dir, "codex"))   # its own model
    assert any("claude-code" in s and "codex" in s for s in steps)
