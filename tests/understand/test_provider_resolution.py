"""INT-143, SR-462, SR-463, SR-465: a model run uses the provider of the coding agent the work
comes from; no other subscription is borrowed; only the owner's own user-level settings (in
``$IASO_HOME/config.yaml``: ``understand.dispatch`` and ``understand.roles``) switch provider.
The commands are fakes that log their starts. A session's agent is recorded by its SessionStart
hook (``providers.record_agent`` is the writer the hook calls)."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from iaso.api import Core
from iaso.contracts import DispatchError, NoModel, host_unavailable
from iaso.hosts.claude_code import session_start
from iaso.understand import dispatch
from iaso.understand.dispatch import providers
from understand.providers_helpers import JOB, SCHEMA, fake_commands, started, write_yaml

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


def _hook(repo: Path, hook_input, session: str, monkeypatch, *, agent: str,
          leaked: bool = False) -> None:
    """The session's SessionStart hook, as its agent runs it (Codex sets the session marker)."""
    if agent == "codex":
        monkeypatch.setenv(MARKER, "codex")
    if leaked:
        monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(repo))
    payload = hook_input("SessionStart", session_id=session)
    assert session_start.main(stdin=io.StringIO(payload), stdout=io.StringIO(), root=repo,
                              verify=None) == 0
    for name in (MARKER, "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_PROJECT_DIR"):
        monkeypatch.delenv(name, raising=False)       # the job runs later, elsewhere


def _record(repo: Path, session: str, agent: str) -> None:
    providers.record_agent(Core(repo), session, agent)


def _run(core: Core, **options) -> list[str]:
    steps: list[str] = []
    dispatch.configured(core, **options).run(JOB, system="S", user="U", schema=SCHEMA,
                                             on_step=steps.append)
    return steps


@pytest.mark.sr("SR-462")
def test_a_codex_sessions_job_runs_on_codex_and_claude_never_starts(
        world, hook_input, monkeypatch, tmp_path) -> None:
    bin_dir = _path(monkeypatch, fake_commands(tmp_path / "bin"))
    _hook(world, hook_input, "sc", monkeypatch, agent="codex")
    core = Core(world)
    assert providers.provider_of(core, session="sc") == ["codex"]
    _run(core, session="sc", model="haiku")
    assert started(bin_dir, "codex") and started(bin_dir, "claude") == []


@pytest.mark.sr("SR-462")
def test_a_claude_sessions_stage_runs_on_claude_and_codex_never_starts(
        world, hook_input, monkeypatch, tmp_path) -> None:
    bin_dir = _path(monkeypatch, fake_commands(tmp_path / "bin"))
    _hook(world, hook_input, "sa", monkeypatch, agent="claude-code")
    core = Core(world)
    assert providers.provider_of(core, session="sa", role="self-fix") == ["claude-code"]
    with pytest.raises(DispatchError):                 # the fake claude fails: it did start
        _run(core, session="sa", model="sonnet")
    assert started(bin_dir, "claude") and started(bin_dir, "codex") == []


@pytest.mark.sr("SR-462")
def test_each_session_of_one_repository_uses_its_own_agent(
        world, hook_input, monkeypatch, tmp_path) -> None:
    _path(monkeypatch, fake_commands(tmp_path / "bin"))
    _hook(world, hook_input, "sa", monkeypatch, agent="claude-code")
    _hook(world, hook_input, "sc", monkeypatch, agent="codex")
    core = Core(world)
    assert providers.provider_of(core, session="sa") == ["claude-code"]
    assert providers.provider_of(core, session="sc") == ["codex"]


@pytest.mark.sr("SR-462")
def test_another_agents_variables_do_not_decide(
        world, hook_input, monkeypatch, tmp_path) -> None:
    _path(monkeypatch, fake_commands(tmp_path / "bin"))
    _hook(world, hook_input, "sc", monkeypatch, agent="codex", leaked=True)
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")      # still there when the job runs
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(world))
    assert providers.provider_of(Core(world), session="sc") == ["codex"]


@pytest.mark.sr("SR-463")
def test_a_codex_out_of_quota_waits_naming_codex_and_never_borrows_claude(
        world, monkeypatch, tmp_path) -> None:
    bin_dir = _path(monkeypatch, fake_commands(tmp_path / "bin",
                                               codex_fail="You've hit your usage limit"))
    _record(world, "sc", "codex")
    with pytest.raises(DispatchError) as raised:
        _run(Core(world), session="sc", model="haiku")
    assert "codex" in str(raised.value) and "usage limit" in str(raised.value)
    assert host_unavailable(raised.value)               # so the job waits, not fails
    assert started(bin_dir, "claude") == []


@pytest.mark.sr("SR-463")
def test_no_agent_no_default_and_both_installed_says_which_setting(
        world, monkeypatch, tmp_path) -> None:
    _path(monkeypatch, fake_commands(tmp_path / "bin"))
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
def test_work_with_no_agent_follows_the_session_that_queued_it(
        world, monkeypatch, tmp_path) -> None:
    _path(monkeypatch, fake_commands(tmp_path / "bin"))
    _record(world, "sc", "codex")
    assert providers.provider_of(Core(world), session="sc") == ["codex"]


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
               {"understand": {"roles": {"evaluator": "claude-code"}}})
    _record(world, "sc", "codex")
    core = Core(world)
    assert providers.provider_of(core, session="sc", role="evaluator") == ["claude-code"]
    assert providers.provider_of(core, session="sc", role="judge") == ["codex"]
    assert providers.provider_of(core, session="sc") == ["codex"]


@pytest.mark.sr("SR-465")
def test_a_project_setting_does_not_switch_provider_and_is_said_once(
        world, monkeypatch, tmp_path) -> None:
    bin_dir = _path(monkeypatch, fake_commands(tmp_path / "bin"))
    write_yaml(world / ".iaso" / "config.yaml", {"understand": {"dispatch": "claude-code"}})
    _record(world, "sc", "codex")
    core = Core(world)
    assert providers.provider_of(core, session="sc") == ["codex"]
    steps = _run(core, session="sc", model="haiku") + _run(core, session="sc", model="haiku")
    said = [s for s in steps if "project" in s and "provider" in s]
    assert len(said) == 1                                # once, not at every job
    assert started(bin_dir, "claude") == []


@pytest.mark.sr("SR-465")
def test_the_owners_order_falls_to_codex_when_claude_is_out_of_quota(
        world, monkeypatch, tmp_path) -> None:
    bin_dir = fake_commands(tmp_path / "bin")
    claude = bin_dir / "claude"                         # claude says its quota is used up
    claude.write_text("#!/bin/sh\necho 'usage limit reached' >&2\nexit 1\n", encoding="utf-8")
    _path(monkeypatch, bin_dir)
    write_yaml(tmp_path / "home" / "config.yaml",
               {"understand": {"dispatch": "claude-code,codex"}})
    _record(world, "sc", "codex")
    core = Core(world)
    assert providers.provider_of(core, session="sc") == ["claude-code", "codex"]
    steps = _run(core, session="sc", model="haiku")
    assert started(bin_dir, "codex")
    assert any("claude-code" in s and "codex" in s for s in steps)


@pytest.mark.sr("SR-465")
def test_a_project_setting_does_not_pick_the_provider_of_agentless_work(
        world, monkeypatch, tmp_path) -> None:
    _path(monkeypatch, fake_commands(tmp_path / "bin"))
    write_yaml(world / ".iaso" / "config.yaml", {"understand": {"dispatch": "claude-code"}})
    with pytest.raises(NoModel):
        providers.provider_of(Core(world))


@pytest.mark.sr("SR-462")
def test_a_codex_hook_with_no_session_marker_still_records_codex(world, monkeypatch) -> None:
    """Codex's hooks run outside the shell that carries the marker; ``--host`` names them."""
    from iaso.contracts import TurnEvent
    from iaso.hosts import neutral

    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")
    neutral.handle_event(TurnEvent(kind="session-start", root=world, session_id="sx",
                                   host="codex"), verify=None)
    assert providers.agent_of(Core(world), "sx") == "codex"
