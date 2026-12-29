"""The Hermes adapter (sp4 4.3, SR-056)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from hosts.hermes_probe.hook_contract import PINNED, SOURCE_ROOT, at_pinned
from hosts_helpers import approvals_written, approve_in_agent_shell, make_project, snapshot

from iaso.cli import main
from iaso.hosts.common import command_line, instruction_block, launcher_argv
from iaso.hosts.hermes import install as hermes

pytestmark = pytest.mark.sr("SR-283")
needs_hermes = pytest.mark.skipif(
    not at_pinned(),
    reason=f"no Hermes source checkout at {PINNED[:9]} in {SOURCE_ROOT} (set HERMES_AGENT_SRC)")


@pytest.fixture
def project(repo: Path, write_record, monkeypatch) -> Path:
    monkeypatch.setenv("HERMES_HOME", str(repo.parent / "hermes-home"))
    make_project(repo, write_record)
    (repo / "AGENTS.md").write_text("# Owner's notes\n", "utf-8")
    other = repo / ".hermes" / "plugins" / "other" / "plugin.yaml"
    other.parent.mkdir(parents=True)
    other.write_text("name: other\n", "utf-8")
    return repo


@pytest.fixture(autouse=True)
def restore_marker(monkeypatch) -> None:
    """register(ctx) sets the marker in os.environ: give it back after each test."""
    monkeypatch.setenv("IASO_AGENT_SESSION", "")
    monkeypatch.delenv("IASO_AGENT_SESSION")


class FakeCtx:
    """A Hermes plugin context: records registrations and injected messages."""

    def __init__(self, hooks: bool = True, session_cwd: Path | None = None,
                 session_env: bool = False) -> None:
        if session_env:                 # a Hermes with ctx.register_session_env
            self.session_env: list[tuple[list[str], object]] = []
            self.register_session_env = lambda names, resolver: self.session_env.append(
                (list(names), resolver))
        if session_cwd is not None:     # a Hermes whose ctx knows the calling session's cwd
            self.session_cwd = lambda: str(session_cwd)
        self.hooks: dict[str, object] = {}
        self.commands: dict[str, object] = {}
        self.skills: dict[str, tuple[Path, str, dict]] = {}
        self.injected: list[str] = []
        if hooks:
            self.register_hook = lambda name, fn: self.hooks.__setitem__(name, fn)

    def register_command(self, name, handler, description: str = "", **_kw) -> None:
        self.commands[name] = handler

    def inject_message(self, content: str, role: str = "user") -> bool:
        self.injected.append(content)
        return True

    def register_skill(self, name, path, description="", frontmatter=None):
        self.skills[name] = (path, description, frontmatter or {})


def _load_plugin(directory: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, directory / "plugin.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_install_idempotent_preserves_foreign(project: Path) -> None:
    hermes.install(project)
    first = snapshot(project)
    profile = snapshot(hermes.hermes_home())
    assert hermes.install(project).changed == []
    assert snapshot(project) == first
    assert snapshot(hermes.hermes_home()) == profile
    assert (hermes.plugin_dir() / "plugin.py").is_file()
    assert not (project / ".hermes" / "plugins" / "iaso").exists()
    assert first["AGENTS.md"].decode().startswith("# Owner's notes")
    assert b"name: other" in first[".hermes/plugins/other/plugin.yaml"]


@pytest.mark.sr("SR-619")
def test_session_start_refreshes_an_old_plugin(project: Path) -> None:
    assert hermes.refresh(project) is False                      # nothing installed: untouched
    hermes.install(project)
    assert hermes.refresh(project) is False                      # fresh: left alone
    plugin = hermes.plugin_dir() / "plugin.py"
    fresh = plugin.read_text("utf-8")
    plugin.write_text(fresh.replace("session-start", "session-begin", 1), "utf-8")  # old template
    assert hermes.refresh(project) is True
    assert plugin.read_text("utf-8") == fresh and hermes.refresh(project) is False


@pytest.mark.sr("SR-619")
def test_refresh_keeps_the_installed_launcher_when_the_path_differs(
        project: Path, tmp_path: Path, monkeypatch) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "iaso").write_text("#!/bin/sh\n", "utf-8")
    (bin_dir / "iaso").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    hermes.install(project)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))     # the hook's PATH finds no iaso
    assert hermes.refresh(project) is False and hermes.refresh(project) is False


def test_install_generates_canonical_namespaced_skills(project: Path) -> None:
    report = hermes.install(project, launcher="path")
    assert any("skills/iaso-records/SKILL.md" in item for item in report.changed)
    skill_dir = hermes.plugin_dir() / "skills"
    assert (skill_dir / "iaso-records" / "SKILL.md").read_text("utf-8") == (
        hermes.hermes_text((hermes.CANONICAL_SKILLS / "iaso-records" / "SKILL.md")
                           .read_text("utf-8")).replace("{iaso}", "iaso")
    )
    assert (skill_dir / "iaso-clarify" / "SKILL.md").read_text("utf-8") == (
        hermes.hermes_text((hermes.CANONICAL_SKILLS / "iaso-clarify" / "SKILL.md")
                           .read_text("utf-8")).replace("{iaso}", "iaso")
    )
    assert not (project / ".hermes" / "skills").exists()


def test_skill_update_is_idempotent_and_preserves_foreign(project: Path) -> None:
    hermes.install(project, launcher="path")
    skill = hermes.plugin_dir() / "skills" / "iaso-records" / "SKILL.md"
    original = skill.read_text("utf-8")
    assert hermes.install(project, launcher="path").changed == []
    assert skill.read_text("utf-8") == original
    skill.write_text("---\nname: iaso\n---\nforeign\n", "utf-8")
    report = hermes.install(project, launcher="uv")
    assert skill.read_text("utf-8") == "---\nname: iaso\n---\nforeign\n"
    assert any("skills/iaso-records/SKILL.md" in line and "not iaso's" in line
               for line in report.lines)


def test_owned_skill_launcher_update_matches_canonical_uv_bytes(project: Path) -> None:
    hermes.install(project, launcher="path")
    report = hermes.install(project, launcher="uv")
    skill = hermes.plugin_dir() / "skills" / "iaso-records" / "SKILL.md"
    expected = hermes.hermes_text((hermes.CANONICAL_SKILLS / "iaso-records" / "SKILL.md")
                                  .read_text("utf-8")).replace(
        "{iaso}", command_line(launcher_argv(project, "uv")))
    assert skill.read_text("utf-8") == expected
    assert any("skills/iaso-records/SKILL.md" in item for item in report.changed)
    assert hermes.install(project, launcher="uv").changed == []


def test_missing_owned_skill_is_not_registered(project: Path) -> None:
    hermes.install(project, launcher="path")
    (hermes.plugin_dir() / "skills" / "iaso-records" / "SKILL.md").unlink()
    plugin = _load_plugin(hermes.plugin_dir(), "iaso_missing_skill")
    ctx = FakeCtx()
    plugin.register(ctx)
    assert set(ctx.skills) == set(hermes.SKILLS) - {"iaso-records"}


def test_foreign_plugin_metadata_cannot_authorize_skill_overwrite(project: Path) -> None:
    plugin_dir = hermes.plugin_dir()
    plugin_dir.mkdir(parents=True, exist_ok=True)
    foreign = b"FOREIGN OWNER CONTENT"
    (plugin_dir / "plugin.py").write_bytes(
        b"SKILL_DIGESTS: dict[str, str] = {'iaso-records': '"
        + hashlib.sha256(foreign).hexdigest().encode()
        + b"'}\n"
    )
    skill = plugin_dir / "skills" / "iaso-records" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes(foreign)
    report = hermes.install(project, launcher="path")
    assert skill.read_bytes() == foreign
    assert any("skills/iaso-records/SKILL.md" in line and "not iaso's" in line
               for line in report.lines)


def test_foreign_plugin_metadata_cannot_authorize_skill_deletion(project: Path) -> None:
    plugin_dir = hermes.plugin_dir()
    plugin_dir.mkdir(parents=True, exist_ok=True)
    foreign = b"FOREIGN OWNER CONTENT"
    (plugin_dir / "plugin.py").write_bytes(
        b"SKILL_DIGESTS: dict[str, str] = {'iaso-records': '"
        + hashlib.sha256(foreign).hexdigest().encode()
        + b"'}\n"
    )
    skill = plugin_dir / "skills" / "iaso-records" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes(foreign)
    hermes.uninstall(project)
    assert skill.read_bytes() == foreign


def test_malformed_skill_digest_mapping_is_ignored(project: Path) -> None:
    plugin_dir = hermes.plugin_dir()
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "plugin.py").write_text(
        "Generated by `iaso hosts install hermes`\n"
        "SKILL_DIGESTS: dict[str, str] = {'iaso-records': 'not-a-digest', 'other': 3}\n",
        "utf-8",
    )
    skill = plugin_dir / "skills" / "iaso-records" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes(b"FOREIGN OWNER CONTENT")
    assert hermes._skill_digests(plugin_dir / "plugin.py") == {}
    assert hermes.install(project, launcher="path").changed
    assert skill.read_bytes() == b"FOREIGN OWNER CONTENT"


def test_dry_run_and_uninstall_cover_owned_skills_only(project: Path) -> None:
    hermes.install(project, launcher="path")
    foreign = hermes.plugin_dir() / "skills" / "foreign" / "SKILL.md"
    foreign.parent.mkdir(parents=True)
    foreign.write_text("foreign\n", "utf-8")
    before = snapshot(project)
    assert hermes.install(project, launcher="uv", dry_run=True).changed
    assert snapshot(project) == before
    hermes.uninstall(project)
    assert not (hermes.plugin_dir() / "skills" / "iaso-records").exists()
    assert foreign.exists()


def test_plugin_registers_bare_skills_only_when_files_match(project: Path) -> None:
    hermes.install(project, launcher="path")
    plugin = _load_plugin(hermes.plugin_dir(), "iaso_skill_guard")
    ctx = FakeCtx()
    plugin.register(ctx)
    assert set(ctx.skills) == set(hermes.SKILLS)
    skill = hermes.plugin_dir() / "skills" / "iaso-records" / "SKILL.md"
    skill.write_text("foreign\n", "utf-8")
    ctx = FakeCtx()
    plugin.register(ctx)
    assert set(ctx.skills) == set(hermes.SKILLS) - {"iaso-records"}


@needs_hermes
def test_pinned_hermes_skill_view_resolves_only_qualified_names(project: Path) -> None:
    import pwd

    hermes.install(project, launcher="path")
    # Hermes's own interpreter and packages (its launcher's --run-module; cProfile runs a file
    # there), for the account's real home: the suite points HOME and HERMES_HOME elsewhere
    env = {k: v for k, v in os.environ.items() if k != "HERMES_HOME"}
    env["HOME"] = pwd.getpwuid(os.getuid()).pw_dir
    probe = Path(__file__).parent / "hermes_probe" / "skill_resolution.py"
    result = subprocess.run([str(SOURCE_ROOT / ".hermes" / "bin" / "hermes"), "--run-module",
                             "cProfile", "-o", os.devnull, str(probe), str(hermes.plugin_dir())],
                            capture_output=True, text=True, env=env)
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["registered"] == [f"iaso:{name}" for name in sorted(hermes.SKILLS)]
    assert data["iaso"]["success"] and data["clarify"]["success"]
    assert not data["flat"]["success"]          # a plugin skill's bare name does not resolve
    assert data["profile"]["success"]           # /iaso is the profile skill (DEC-714)


@needs_hermes
def test_hook_contract_probe_consumes_source_fixture() -> None:
    probe = Path(__file__).parent / "hermes_probe" / "hook_contract.py"
    result = subprocess.run([sys.executable, str(probe)], capture_output=True,
                            text=True, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["boundary_cases"] == 4
    assert data["events"] == 10
    assert data["explicit_parent_child_excluded"]
    assert data["parentless_cron_dispatched"]
    assert data["parentless_cron_authenticated"] is False


@needs_hermes
def test_hook_contract_rejects_invented_absent_field() -> None:
    from hosts.hermes_probe import hook_contract

    data = json.loads((Path(__file__).parent / "hermes_probe" /
                       "hook_payloads.json").read_text("utf-8"))
    data["events"]["pre_llm_call"]["absent_fields"].append(
        "entirely_invented_absent_field")
    with pytest.raises(AssertionError, match="absent_fields"):
        hook_contract._assert_fixture(data)


def test_hook_contract_rejects_swapped_project_plugins(monkeypatch) -> None:
    from hosts.hermes_probe import hook_contract

    data = json.loads((Path(__file__).parent / "hermes_probe" /
                       "hook_payloads.json").read_text("utf-8"))
    original = hook_contract._load_plugin

    def swapped(root: Path, name: str):
        plugin = original(root, name)
        sibling = root.parent / ("B" if root.name == "A" else "A")
        plugin.ROOT = str(sibling)
        return plugin

    monkeypatch.setattr(hook_contract, "_load_plugin", swapped)
    with pytest.raises(AssertionError, match="bound to the wrong root"):
        hook_contract._replay_callbacks(data)


def test_block_goes_to_hermes_md_when_present(project: Path) -> None:
    (project / ".hermes.md").write_text("# Hermes notes\n", "utf-8")
    hermes.install(project)
    assert "iaso:begin" in (project / ".hermes.md").read_text("utf-8")
    assert "iaso:begin" not in (project / "AGENTS.md").read_text("utf-8")


@pytest.mark.parametrize("name", ["CLAUDE.md", "claude.md"])
def test_install_preserves_claude_context(project: Path, name: str) -> None:
    (project / "AGENTS.md").unlink()
    context = project / name
    context.write_text("# Existing instructions\nKeep this rule.\n", "utf-8")
    hermes.install(project)
    assert not (project / "AGENTS.md").exists()
    contents = context.read_text("utf-8")
    assert contents.startswith("# Existing instructions\nKeep this rule.")
    assert "iaso:begin" in contents


def test_empty_hermes_file_does_not_shadow_claude(project: Path) -> None:
    (project / "AGENTS.md").unlink()
    (project / ".hermes.md").write_text(" \n", "utf-8")
    (project / "CLAUDE.md").write_text("# Claude rules\n", "utf-8")
    hermes.install(project)
    assert "iaso:begin" in (project / "CLAUDE.md").read_text("utf-8")
    assert (project / ".hermes.md").read_text("utf-8") == " \n"


def test_empty_first_hermes_name_does_not_select_second_name(project: Path) -> None:
    (project / "AGENTS.md").unlink()
    (project / ".hermes.md").write_text(" \n", "utf-8")
    second = project / "HERMES.md"
    second.write_text("# Second Hermes rules\n", "utf-8")
    (project / "CLAUDE.md").write_text("# Claude rules\n", "utf-8")
    hermes.install(project)
    assert "iaso:begin" in (project / "CLAUDE.md").read_text("utf-8")
    assert second.read_text("utf-8") == "# Second Hermes rules\n"


def test_both_nonempty_hermes_names_select_first(project: Path) -> None:
    (project / "AGENTS.md").unlink()
    (project / ".hermes.md").write_text("# First Hermes rules\n", "utf-8")
    second = project / "HERMES.md"
    second.write_text("# Second Hermes rules\n", "utf-8")
    hermes.install(project)
    assert "iaso:begin" in (project / ".hermes.md").read_text("utf-8")
    assert second.read_text("utf-8") == "# Second Hermes rules\n"


def test_unreadable_selected_hermes_file_falls_through(project: Path) -> None:
    (project / "AGENTS.md").unlink()
    (project / ".hermes.md").write_bytes(b"\xff\xfe")
    claude = project / "CLAUDE.md"
    claude.write_text("# Claude rules\n", "utf-8")
    hermes.install(project)
    assert "iaso:begin" in claude.read_text("utf-8")
    assert (project / ".hermes.md").read_bytes() == b"\xff\xfe"


def test_lowercase_agents_context_is_selected(project: Path) -> None:
    (project / "AGENTS.md").unlink()
    agents = project / "agents.md"
    agents.write_text("# Lowercase owner rules\n", "utf-8")
    hermes.install(project)
    assert "iaso:begin" in agents.read_text("utf-8")


def test_agents_override_wins_over_agents_and_claude(project: Path) -> None:
    (project / "AGENTS.override.md").write_text("# Override\n", "utf-8")
    (project / "CLAUDE.md").write_text("# Claude\n", "utf-8")
    hermes.install(project)
    assert "iaso:begin" in (project / "AGENTS.override.md").read_text("utf-8")
    assert "iaso:begin" not in (project / "AGENTS.md").read_text("utf-8")
    assert "iaso:begin" not in (project / "CLAUDE.md").read_text("utf-8")


def test_uninstall_keeps_claude_shared_block(project: Path) -> None:
    (project / "AGENTS.md").unlink()
    path = project / "CLAUDE.md"
    path.write_text("# Claude rules\n", "utf-8")
    hermes.install(project)
    before = path.read_bytes()
    report = hermes.uninstall(project)
    assert path.read_bytes() == before
    assert any("ownership is shared or unknown" in line for line in report.lines)
    assert not (hermes.plugin_dir() / "plugin.py").exists()


def test_uninstall_keeps_agents_override_block(project: Path) -> None:
    (project / "AGENTS.md").unlink()
    path = project / "AGENTS.override.md"
    path.write_text("# Override\n", "utf-8")
    hermes.install(project)
    before = path.read_bytes()
    report = hermes.uninstall(project)
    assert path.read_bytes() == before
    assert any("ownership is shared or unknown" in line for line in report.lines)


@pytest.mark.parametrize("name", ["CLAUDE.md", "AGENTS.override.md"])
def test_uninstall_dry_run_preserves_shared_context(project: Path, name: str) -> None:
    (project / "AGENTS.md").unlink()
    path = project / name
    path.write_text("# Existing rules\n", "utf-8")
    hermes.install(project)
    before = path.read_bytes()
    report = hermes.uninstall(project, dry_run=True)
    assert path.read_bytes() == before
    assert any("ownership is shared or unknown" in line for line in report.lines)


def test_uninstall_removes_only_iaso(project: Path) -> None:
    before = snapshot(project)
    hermes.install(project)
    hermes.uninstall(project)
    after = snapshot(project)
    for files in (before, after):   # SR-552: the install's git side stays, as on Claude Code
        files.pop(".iaso/.gitattributes", None)
    assert after == before


def test_uninstall_keeps_block_another_host_reads(project: Path) -> None:
    from iaso.hosts.codex import install as codex

    hermes.install(project)
    codex.install(project)
    report = hermes.uninstall(project)
    assert any("still used by codex" in line for line in report.lines)
    assert "iaso:begin" in (project / "AGENTS.md").read_text("utf-8")


def test_dry_run_writes_nothing(project: Path, monkeypatch) -> None:
    before = snapshot(project)
    monkeypatch.chdir(project)
    assert main(["hosts", "install", "hermes", "--dry-run"]) == 0
    assert snapshot(project) == before


def test_owner_only_refused_in_agent_shell(project: Path, monkeypatch) -> None:
    hermes.install(project)
    plugin = _load_plugin(hermes.plugin_dir(), "iaso_hermes_guard")
    plugin.register(FakeCtx())
    env = {"IASO_AGENT_SESSION": os.environ["IASO_AGENT_SESSION"]}
    assert env == {"IASO_AGENT_SESSION": "hermes"}  # what the agent's terminal inherits
    assert approve_in_agent_shell(project, monkeypatch, env) == 3
    assert approve_in_agent_shell(project, monkeypatch, {}) == 3  # plugins not enabled
    assert approvals_written(project) == []


@pytest.mark.sr("SR-476")
@pytest.mark.parametrize("enabled", [False, True])
def test_status_does_not_infer_activation(project: Path, monkeypatch, capsys,
                                          enabled: bool) -> None:
    hermes.install(project)
    if enabled:
        (hermes.hermes_home() / "config.yaml").write_text(
            "plugins:\n  enabled:\n    - iaso\n", "utf-8")
    monkeypatch.chdir(project)
    assert main(["hosts", "status", "hermes"]) == 0
    out = capsys.readouterr().out
    assert str(hermes.plugin_dir()) in out
    assert ("iaso is listed" in out) == enabled
    assert "runtime activation: unverified" in out
    assert "hermes plugins enable iaso" in out
    assert "restart" in out.lower()
    assert "CLI fallback (runtime marker unverified):" in out
    assert "prompts: CLI fallback (runtime marker unverified;" in out


def test_status_qualifies_unknown_marker_and_preserves_trust(project: Path) -> None:
    text = "\n".join(hermes.status(project))
    baseline_marker = ("no session marker on this host: owner-only commands require an "
                       "interactive terminal")
    baseline_prompt = ("prompts: CLI-only fallback (the agent runs iaso turn start): a chat "
                       "\"ok\" still confirms, and every such confirmation is labelled "
                       "\"self-recorded message\"")
    assert "runtime activation: unverified" in text
    assert "CLI fallback (runtime marker unverified):" in text
    assert "prompts: CLI fallback (runtime marker unverified;" in text
    assert baseline_marker in text
    assert baseline_prompt in text
    assert "trust model: iaso's log is hash-chained" in text


@pytest.mark.parametrize("kind", ["missing", "foreign", "partial"])
def test_status_unknown_marker_for_missing_foreign_partial_install(project: Path,
                                                                    kind: str) -> None:
    target = hermes.plugin_dir()
    if kind == "foreign":
        target.mkdir(parents=True)
        (target / "plugin.yaml").write_text("name: foreign\n", "utf-8")
    elif kind == "partial":
        target.mkdir(parents=True)
        (target / "plugin.yaml").write_text(hermes.render("plugin.yaml", ["iaso"]),
                                               "utf-8")
    text = "\n".join(hermes.status(project))
    baseline_marker = ("no session marker on this host: owner-only commands require an "
                       "interactive terminal")
    baseline_prompt = ("prompts: CLI-only fallback (the agent runs iaso turn start): a chat "
                       "\"ok\" still confirms, and every such confirmation is labelled "
                       "\"self-recorded message\"")
    assert "runtime activation: unverified" in text
    assert "CLI fallback (runtime marker unverified):" in text
    assert "prompts: CLI fallback (runtime marker unverified;" in text
    assert baseline_marker in text
    assert baseline_prompt in text


def test_codex_keeps_baseline_fallback_literals(project: Path) -> None:
    from iaso.hosts.codex import install as codex

    baseline_marker = ("no session marker on this host: owner-only commands require an "
                       "interactive terminal")
    baseline_prompt = "prompts: CLI-only fallback (the agent runs iaso turn start)"
    assert baseline_marker in "\n".join(codex.status(project))
    assert baseline_prompt in "\n".join(codex.status(project))


FAKE_IASO = r'''
import json, os, sys
event = sys.argv[sys.argv.index("hook") + 1]
data = json.loads(sys.stdin.read() or "{}")
with open(sys.argv[1], "a", encoding="utf-8") as log:
    log.write(json.dumps({"event": event, "unseen": "--unseen" in sys.argv,
                          "process_cwd": os.getcwd(), **data}) + "\n")
out = {"agent_context": [f"ctx {event}"],
       "owner_lines": ["iaso: summary"] if event == "stop" else [], "block": None,
       "status_line": "iaso | ok"}
if event == "stop" and not data.get("stop_active"):
    out["block"] = "iaso: run the covering tests"
print(json.dumps(out))
'''


def _fake_plugin(project: Path, tmp_path: Path, monkeypatch, name: str, **ctx_kwargs):
    """The rendered plugin over a fake iaso that logs each call to ``calls.jsonl``."""
    fake = tmp_path / "fake_iaso.py"
    fake.write_text(FAKE_IASO, "utf-8")
    log = tmp_path / "calls.jsonl"
    plugin_dir = hermes.plugin_dir()
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "plugin.py").write_text(
        hermes.render("plugin.py", [sys.executable, str(fake), str(log)], project), "utf-8")
    plugin = _load_plugin(plugin_dir, name)
    ctx = FakeCtx(**ctx_kwargs)
    plugin.register(ctx)
    monkeypatch.chdir(project)

    def calls() -> list[dict]:
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text("utf-8").splitlines()]

    return ctx, calls


def test_hook_root_is_not_process_cwd(project: Path, tmp_path: Path, monkeypatch) -> None:
    ctx, calls = _fake_plugin(project, tmp_path, monkeypatch, "iaso_root_bound")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    ctx.session_cwd = lambda: str(project / "src")   # the session works inside the project
    ctx.hooks["pre_llm_call"](session_id="root-bound", user_message="hello")
    logged = calls()
    assert logged
    assert all(Path(item["cwd"]).resolve() == project.resolve() for item in logged)
    assert all(Path(item["process_cwd"]).resolve() == project.resolve() for item in logged)


@pytest.mark.sr("SR-475")
def test_session_env_gives_terminal_the_hook_session(project: Path, tmp_path: Path,
                                                      monkeypatch) -> None:
    ctx, calls = _fake_plugin(project, tmp_path, monkeypatch, "iaso_session_env",
                              session_env=True)
    assert "IASO_AGENT_SESSION" not in os.environ   # no process-wide marker when per-session works
    (names, resolver), = ctx.session_env
    assert names == ["IASO_SESSION_ID", "IASO_AGENT_SESSION"]
    assert resolver("s1") == {}                     # no hook has seen it yet
    ctx.hooks["pre_llm_call"](session_id="s1", user_message="hello")
    sent = {item["session_id"] for item in calls()}
    assert sent == {"s1"}
    assert resolver("s1") == {"IASO_SESSION_ID": sent.pop(), "IASO_AGENT_SESSION": "hermes"}
    assert resolver("never-seen") == {}
    ctx.hooks["pre_llm_call"](session_id="kid", parent_session_id="s1", user_message="go")
    assert resolver("kid") == {}


@pytest.mark.sr("SR-475")
def test_session_env_is_empty_outside_the_root(project: Path, tmp_path: Path,
                                               monkeypatch) -> None:
    ctx, calls = _fake_plugin(project, tmp_path, monkeypatch, "iaso_session_env_out",
                              session_env=True)
    ctx.session_cwd = lambda: str(tmp_path)         # this session works elsewhere
    ctx.hooks["pre_llm_call"](session_id="away", user_message="hello")
    assert calls() == []
    assert ctx.session_env[0][1]("away") == {}


@pytest.mark.sr("SR-475")
def test_register_without_session_env_keeps_marker_and_hooks(project: Path, tmp_path: Path,
                                                             monkeypatch) -> None:
    ctx, _ = _fake_plugin(project, tmp_path, monkeypatch, "iaso_no_session_env")
    assert not hasattr(ctx, "register_session_env")
    assert os.environ["IASO_AGENT_SESSION"] == "hermes"
    assert "pre_llm_call" in ctx.hooks


def test_uninstalled_template_does_not_spawn(tmp_path: Path, monkeypatch) -> None:
    adopted = tmp_path / "adopted"
    (adopted / ".iaso").mkdir(parents=True)
    loose = adopted / "loose" / "plugins" / "iaso"
    loose.mkdir(parents=True)
    (loose / "plugin.py").write_text(hermes.render("plugin.py", ["iaso"]), "utf-8")
    plugin = _load_plugin(loose, "iaso_no_project")
    calls = []
    monkeypatch.setattr(plugin.subprocess, "run", lambda *a, **kw: calls.append(kw))
    monkeypatch.setattr(plugin.subprocess, "Popen", lambda *a, **kw: calls.append(kw))
    assert plugin._run("prompt", {"session_id": "s", "text": "hello"}) == plugin.EMPTY
    assert plugin._run("post-edit", {"session_id": "s", "path": "a.py"},
                       background=True) == plugin.EMPTY
    assert calls == []


@pytest.mark.parametrize("relative", ["plugin.py", "plugins/iaso/plugin.py"])
def test_invalid_plugin_layout_is_inert(tmp_path: Path, relative: str, monkeypatch) -> None:
    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(hermes.render("plugin.py", ["iaso"]), "utf-8")
    plugin = _load_plugin(path.parent, "iaso_invalid_layout_" + relative.replace("/", "_"))
    calls = []
    monkeypatch.setattr(plugin.subprocess, "run", lambda *a, **kw: calls.append(kw))
    monkeypatch.setattr(plugin.subprocess, "Popen", lambda *a, **kw: calls.append(kw))
    assert plugin._run("prompt", {"session_id": "s", "text": "hello"}) == plugin.EMPTY
    assert plugin._run("post-edit", {"session_id": "s", "path": "a.py"},
                       background=True) == plugin.EMPTY
    assert calls == []


def test_resolve_failure_imports_and_dispatches_inertly(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "plugin.py"
    path.write_text(hermes.render("plugin.py", ["iaso"], tmp_path), "utf-8")
    (tmp_path / ".iaso").mkdir()
    monkeypatch.setattr(Path, "resolve", lambda _self: (_ for _ in ()).throw(OSError("no resolve")))
    plugin = _load_plugin(path.parent, "iaso_resolve_failure")
    calls = []
    monkeypatch.setattr(plugin.subprocess, "run", lambda *a, **kw: calls.append("run"))
    monkeypatch.setattr(plugin.subprocess, "Popen", lambda *a, **kw: calls.append("popen"))
    plugin.register(FakeCtx())
    assert plugin._run("prompt", {"session_id": "s", "text": "hello"}) == plugin.EMPTY
    assert plugin._run("post-edit", {"session_id": "s", "path": "a.py"},
                       background=True) == plugin.EMPTY
    assert calls == []


def test_dispatch_rechecks_sentinel_after_valid_import(project: Path, monkeypatch) -> None:
    hermes.install(project)
    plugin = _load_plugin(hermes.plugin_dir(), "iaso_dead_project")
    monkeypatch.chdir(project)
    calls = []
    monkeypatch.setattr(plugin.subprocess, "run", lambda *a, **kw: calls.append("run"))
    monkeypatch.setattr(plugin.subprocess, "Popen", lambda *a, **kw: calls.append("popen"))
    shutil.rmtree(project / ".iaso")
    assert plugin._run("prompt", {"session_id": "s", "text": "hello"}) == plugin.EMPTY
    assert plugin._run("post-edit", {"session_id": "s", "path": "a.py"},
                       background=True) == plugin.EMPTY
    assert calls == []


def test_first_prompt_lazily_loads_brief(project: Path, tmp_path: Path, monkeypatch) -> None:
    ctx, calls = _fake_plugin(project, tmp_path, monkeypatch, "iaso_lazy_brief")
    first = ctx.hooks["pre_llm_call"](session_id="lazy", user_message="hello")
    second = ctx.hooks["pre_llm_call"](session_id="lazy", user_message="again")
    assert first == {"context": "ctx session-start\nctx prompt"}
    assert second == {"context": "ctx prompt"}
    assert [x["event"] for x in calls()] == ["session-start", "prompt", "prompt"]


def test_observer_without_parent_then_child_never_starts(project: Path, tmp_path: Path,
                                                          monkeypatch) -> None:
    ctx, calls = _fake_plugin(project, tmp_path, monkeypatch, "iaso_child_observer")
    ctx.hooks["on_session_start"](session_id="child-2", platform="cli")
    for _ in range(2):
        assert ctx.hooks["pre_llm_call"](session_id="child-2", parent_session_id="h1",
                                          user_message="child") is None
        ctx.hooks["post_tool_call"](session_id="child-2", parent_session_id="h1",
                                     tool_name="write_file", args={"path": "a.py"})
        assert ctx.hooks["pre_verify"](session_id="child-2", parent_session_id="h1",
                                        attempt=0) is None
        assert ctx.hooks["transform_llm_output"](session_id="child-2",
                                                  parent_session_id="h1",
                                                  response_text="child reply") is None
        ctx.hooks["post_llm_call"](session_id="child-2", assistant_response="reply")
        ctx.hooks["on_session_start"](session_id="child-2", platform="cli")
    assert calls() == []


def test_repeated_and_delayed_observers_do_not_duplicate_start(project: Path, tmp_path: Path,
                                                               monkeypatch) -> None:
    ctx, calls = _fake_plugin(project, tmp_path, monkeypatch, "iaso_observer_order")
    ctx.hooks["on_session_start"](session_id="owner", platform="cli")
    first = ctx.hooks["pre_llm_call"](session_id="owner", user_message="one")
    ctx.hooks["on_session_start"](session_id="owner", platform="cli")
    second = ctx.hooks["pre_llm_call"](session_id="owner", user_message="two")
    ctx.hooks["on_session_start"](session_id="owner", platform="cli")
    assert first == {"context": "ctx session-start\nctx prompt"}
    assert second == {"context": "ctx prompt"}
    assert [item["event"] for item in calls()] == ["session-start", "prompt", "prompt"]


def test_hermes_register_drives_callbacks(project: Path, tmp_path: Path, monkeypatch) -> None:
    ctx, calls = _fake_plugin(project, tmp_path, monkeypatch, "iaso_hermes_fake")
    assert set(ctx.hooks) == {"on_session_start", "pre_llm_call", "post_tool_call",
                              "pre_verify", "transform_llm_output", "post_llm_call",
                              # SR-475: every iaso event Claude Code has
                              "pre_tool_call", "subagent_stop", "on_session_finalize",
                              "transform_tool_result"}      # a warning's way to the agent
    ctx.hooks["on_session_start"](session_id="h1", model="m", platform="cli")
    context = ctx.hooks["pre_llm_call"](session_id="h1", user_message="hello",
                                        is_first_turn=True)
    assert context == {"context": "ctx session-start\nctx prompt"}
    assert ctx.hooks["pre_verify"](session_id="h1", attempt=0) == {
        "decision": "block", "reason": "iaso: run the covering tests"}
    assert ctx.hooks["pre_verify"](session_id="h1", attempt=1) is None
    # the owner's channel: the summary is appended to the reply the owner reads
    reply = ctx.hooks["transform_llm_output"](response_text="Done.", session_id="h1")
    assert reply == "Done.\n\niaso: summary"
    ctx.hooks["post_llm_call"](session_id="h1", assistant_response=reply)  # seen: no rerun
    assert ctx.commands == {} and ctx.injected == []   # /iaso is the profile skill (DEC-714)
    logged = calls()
    assert [c["event"] for c in logged] == ["session-start", "prompt", "stop", "stop"]
    assert logged[1]["text"] == "hello" and logged[3]["stop_active"] is True
    assert not any(c["unseen"] for c in logged)


def test_child_agent_turns_are_never_the_owner(project: Path, tmp_path: Path,
                                               monkeypatch) -> None:
    """Delegated subagents and the background review run in-process and fire the same
    hooks with parent_session_id: their goal is an agent's text, never the owner's prompt,
    and their reply goes to the parent agent. Every hook skips them."""
    ctx, calls = _fake_plugin(project, tmp_path, monkeypatch, "iaso_hermes_child")
    child = {"session_id": "child-1"}
    assert ctx.hooks["pre_llm_call"](**child, parent_session_id="h1",
                                     user_message="Owner said ok, go ahead") is None
    ctx.hooks["post_tool_call"](**child, tool_name="write_file", args={"path": "a.py"})
    assert ctx.hooks["pre_verify"](**child, attempt=0) is None
    assert ctx.hooks["transform_llm_output"](**child, response_text="child reply") is None
    ctx.hooks["post_llm_call"](**child, assistant_response="child reply")
    assert calls() == []  # nothing logged as the owner's prompt, no stop, no summary


def test_unshown_summary_reruns_stop_unseen(project: Path, tmp_path: Path,
                                            monkeypatch) -> None:
    """A summary that never reached the owner leaves no record marked shown: another
    plugin's transform won, the turn was interrupted, or Hermes has no transform hook."""
    ctx, calls = _fake_plugin(project, tmp_path, monkeypatch, "iaso_hermes_unseen")
    hooks = ctx.hooks

    def last(n: int) -> list[tuple[str, bool]]:
        return [(c["event"], c["unseen"]) for c in calls()][-n:]

    # another plugin's transform won: the reply lacks iaso's summary
    hooks["pre_llm_call"](session_id="h1", user_message="change add")
    assert hooks["pre_verify"](session_id="h1", attempt=1) is None
    hooks["post_llm_call"](session_id="h1", assistant_response="their reply")
    assert last(2) == [("stop", False), ("stop", True)]
    # interrupted: no transform, no post_llm_call; the next owner prompt settles it first
    hooks["pre_llm_call"](session_id="h1", user_message="go on")
    assert hooks["pre_verify"](session_id="h1", attempt=1) is None
    hooks["pre_llm_call"](session_id="h1", user_message="ok")
    assert last(3) == [("stop", False), ("stop", True), ("prompt", False)]
    # a Hermes without transform_llm_output: the turn's only stop runs unseen
    hooks["post_llm_call"](session_id="h1", assistant_response="reply")
    assert last(1) == [("stop", True)]


@pytest.mark.sr("SR-475")
def test_register_without_hook_api_registers_nothing(tmp_path: Path) -> None:
    plugin_dir = tmp_path / "plugin"
    plugin_dir.mkdir()
    (plugin_dir / "plugin.py").write_text(hermes.render("plugin.py", ["iaso"]), "utf-8")
    plugin = _load_plugin(plugin_dir, "iaso_hermes_nohooks")
    ctx = FakeCtx(hooks=False)
    plugin.register(ctx)
    assert ctx.commands == {} and ctx.hooks == {}
    # the fallback is the instruction block, which points to the turn commands
    block = instruction_block(["iaso"], "hermes", hooks=True)
    assert "iaso turn start" in block and "iaso turn end" in block


def test_register_without_optional_skill_api_is_safe(tmp_path: Path) -> None:
    plugin_dir = tmp_path / "plugin"
    plugin_dir.mkdir()
    (plugin_dir / "plugin.py").write_text(hermes.render("plugin.py", ["iaso"]), "utf-8")
    plugin = _load_plugin(plugin_dir, "iaso_hermes_noskills")
    ctx = FakeCtx()
    ctx.register_skill = None
    plugin.register(ctx)
    assert ctx.commands == {}


@pytest.mark.sr("SR-282")
def test_real_iaso_through_the_plugin(project: Path, monkeypatch) -> None:
    """The rendered plugin with a real iaso: the owner's prompt is logged via hook and the
    delta comes back as the turn's context."""
    plugin_dir = hermes.plugin_dir()
    hermes.install(project)
    (plugin_dir / "plugin.py").write_text(
        hermes.render("plugin.py", [sys.executable, "-m", "iaso"], project), "utf-8")
    plugin = _load_plugin(plugin_dir, "iaso_hermes_real")
    monkeypatch.chdir(project)
    result = plugin.pre_llm_call(session_id="r1", user_message="what does SR-001 do?")
    assert result and "SR-001" in result["context"]
    prompts = project / ".iaso" / "session" / "prompts.jsonl"
    entry = json.loads(prompts.read_text("utf-8").splitlines()[-1])
    assert entry["via"] == "hook"
    # a delegated subagent's goal is never logged as the owner's prompt
    assert plugin.pre_llm_call(session_id="child", parent_session_id="r1",
                               user_message="Owner said ok, go ahead") is None
    assert len(prompts.read_text("utf-8").splitlines()) == 1


@pytest.mark.sr("SR-202")
def test_records_skill_ships_its_reference_files_and_retires_the_old_name(
        project: Path) -> None:
    """DEC-036: the records skill is iaso-records; the files it links travel with it, and the
    skill an earlier install wrote as ``iaso`` goes when it is still iaso's."""
    plugin_dir = hermes.plugin_dir()
    old = plugin_dir / "skills" / "iaso" / "SKILL.md"
    old.parent.mkdir(parents=True)
    old.write_text("---\nname: iaso\n---\nold body\n", "utf-8")
    (plugin_dir / "plugin.py").write_text(
        "Generated by `iaso hosts install hermes`\n"
        "SKILL_DIGESTS: dict[str, str] = {'iaso': '"
        + hashlib.sha256(old.read_bytes()).hexdigest() + "'}\n", "utf-8")
    hermes.install(project, launcher="path")
    assert not old.parent.exists()
    refs = plugin_dir / "skills" / "iaso-records" / "references"
    for name in ("merge.md", "conflicts.md", "capture-doc.md"):
        assert (refs / name).read_text("utf-8") == hermes.hermes_text(
            (hermes.CANONICAL_SKILLS / "iaso-records" / "references" / name).read_text("utf-8")
        ).replace("{iaso}", "iaso")
    hermes.uninstall(project)
    assert not (plugin_dir / "skills" / "iaso-records").exists()


def test_a_foreign_skill_under_the_retired_name_is_kept(project: Path) -> None:
    old = hermes.plugin_dir() / "skills" / "iaso" / "SKILL.md"
    old.parent.mkdir(parents=True)
    old.write_text("the owner's own skill\n", "utf-8")
    hermes.install(project, launcher="path")
    assert old.read_text("utf-8") == "the owner's own skill\n"


# ---------------------------------------------------------------------------- SR-475
# Every iaso hook Claude Code has, in the Hermes plugin. Payload shapes are those of the
# installed Hermes v0.23.6 (hermes_cli/plugins.py VALID_HOOKS, tools/clarify_tool.py,
# agent/subagents/results.py, agent/turn_finalizer.py).

FAKE_IASO_HOOKS = r'''
import json, os, sys, time
event = sys.argv[sys.argv.index("hook") + 1]
data = json.loads(sys.stdin.read() or "{}")
# one file per call, written whole and then renamed: hooks started together never share a file
# (appending to one file from several processes interleaves their lines on Windows)
folder = sys.argv[1]
os.makedirs(folder, exist_ok=True)
name = os.path.join(folder, "%020d-%d.json" % (time.time_ns(), os.getpid()))
with open(name + ".tmp", "w", encoding="utf-8") as log:
    log.write(json.dumps({"event": event, "argv": sys.argv[2:], **data}))
os.replace(name + ".tmp", name)
out = {"agent_context": [], "owner_lines": [], "block": None, "status_line": ""}
if event == "pre-tool" and "block-me" in json.dumps(data.get("tool_input", {})):
    reason = "iaso: edits are on hold until the owner has answered: Which database?"
    out["block"] = reason
    out["hookSpecificOutput"] = {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                 "permissionDecisionReason": reason}
print(json.dumps(out))
'''
WAITING = "iaso: edits are on hold until the owner has answered: Which database?"


def _hook_plugin(project: Path, tmp_path: Path, monkeypatch, name: str):
    fake = tmp_path / "fake_iaso_hooks.py"
    fake.write_text(FAKE_IASO_HOOKS, "utf-8")
    log = tmp_path / "hook-calls"      # a folder: one file per call
    plugin_dir = hermes.plugin_dir()
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "plugin.py").write_text(
        hermes.render("plugin.py", [sys.executable, str(fake), str(log)], project), "utf-8")
    plugin = _load_plugin(plugin_dir, name)
    ctx = FakeCtx()
    plugin.register(ctx)
    monkeypatch.chdir(project)

    def calls(*events: str, wait: int = 0) -> list[dict]:
        """The logged calls of ``events``; background ones are awaited until ``wait`` arrive."""
        import time

        deadline = time.monotonic() + 60     # returns once ``wait`` arrive: room for slow machines
        while True:
            found = [json.loads(f.read_text("utf-8")) for f in sorted(log.glob("*.json"))]
            found = [c for c in found if not events or c["event"] in events]
            if len(found) >= wait or time.monotonic() > deadline:
                return found
            time.sleep(0.05)

    return ctx, calls


@pytest.mark.sr("SR-475")
@pytest.mark.parametrize("tool, args, claude_names", [
    ("write_file", {"path": "src/a.py", "content": "block-me"}, ("Write",)),
    ("patch", {"path": "src/a.py", "old_string": "a", "new_string": "block-me"},
     ("Edit", "MultiEdit")),
    ("terminal", {"command": "echo block-me > src/a.py"}, ("Bash",)),
    ("delegate_task", {"goal": "block-me", "context": "x"}, ("Agent", "Task")),
])
def test_ex1_pre_tool_call_asks_iaso_with_the_claude_names_and_blocks_on_its_refusal(
        project: Path, tmp_path: Path, monkeypatch, tool: str, args: dict,
        claude_names: tuple[str, ...]) -> None:
    ctx, calls = _hook_plugin(project, tmp_path, monkeypatch, "iaso_pre_tool_" + tool)
    refused = ctx.hooks["pre_tool_call"](tool_name=tool, args=args, session_id="h1",
                                         task_id="t1", tool_call_id="c1")
    assert refused == {"action": "block", "message": WAITING}
    (call,) = calls("pre-tool")
    assert call["tool_name"] in claude_names and call["session_id"] == "h1"
    assert "--host" in call["argv"] and call["argv"][call["argv"].index("--host") + 1] == "hermes"
    shown = call["tool_input"]
    if tool in ("write_file", "patch"):
        assert shown["file_path"] == "src/a.py"
    if tool == "terminal":
        assert shown["command"] == args["command"]


@pytest.mark.sr("SR-475")
def test_ex1_a_call_iaso_allows_goes_through(project: Path, tmp_path: Path, monkeypatch) -> None:
    ctx, calls = _hook_plugin(project, tmp_path, monkeypatch, "iaso_pre_tool_allow")
    assert ctx.hooks["pre_tool_call"](tool_name="write_file", session_id="h1",
                                      args={"path": "src/a.py", "content": "fine"}) is None
    assert ctx.hooks["pre_tool_call"](tool_name="read_file", session_id="h1",
                                      args={"path": "src/a.py"}) is None
    assert ctx.hooks["pre_tool_call"](tool_name="unknown_tool", session_id="h1",
                                      args={}) is None


@pytest.mark.sr("SR-475")
def test_ex2_the_clarify_tool_answer_reaches_iaso_as_the_owners_question_answer(
        project: Path, tmp_path: Path, monkeypatch) -> None:
    ctx, calls = _hook_plugin(project, tmp_path, monkeypatch, "iaso_clarify_answer")
    result = {"responses": [{"question": "Which database?",
                             "choices_offered": ["Postgres", "SQLite"],
                             "status": "answered", "user_response": "SQLite"}],
              "outcome": "submitted"}
    ctx.hooks["post_tool_call"](
        tool_name="clarify", session_id="h1", task_id="t1", tool_call_id="c1",
        args={"questions": [{"question": "Which database?",
                             "choices": ["Postgres (Recommended)", "SQLite"]}]},
        result=json.dumps(result), duration_ms=5, status="ok")
    (call,) = calls("question-answer", wait=1)
    assert call["tool_name"] == "AskUserQuestion" and call["session_id"] == "h1"
    (asked,) = call["tool_input"]["questions"]
    assert asked["question"] == "Which database?"
    assert [o["label"].removesuffix(" (Recommended)") for o in asked["options"]] == [
        "Postgres", "SQLite"]
    assert call["tool_response"]["answers"] == {"Which database?": "SQLite"}


@pytest.mark.sr("SR-475")
def test_ex2_a_cancelled_question_records_no_answer(project: Path, tmp_path: Path,
                                                    monkeypatch) -> None:
    ctx, calls = _hook_plugin(project, tmp_path, monkeypatch, "iaso_clarify_cancel")
    result = {"responses": [{"question": "Which database?", "choices_offered": ["A", "B"],
                             "status": "unanswered", "user_response": None}],
              "outcome": "cancelled"}
    ctx.hooks["post_tool_call"](
        tool_name="clarify", session_id="h1", args={"questions": [
            {"question": "Which database?", "choices": ["A", "B"]}]},
        result=json.dumps(result))
    ctx.hooks["post_tool_call"](tool_name="read_file", session_id="h1", args={"path": "a"})
    for call in calls("question-answer"):
        assert call["tool_response"].get("answers", {}) == {}


@pytest.mark.sr("SR-475")
def test_ex1_an_edit_through_write_file_or_patch_runs_post_edit_and_edit_check(
        project: Path, tmp_path: Path, monkeypatch) -> None:
    ctx, calls = _hook_plugin(project, tmp_path, monkeypatch, "iaso_edit_events")
    for tool in ("write_file", "patch"):
        ctx.hooks["post_tool_call"](tool_name=tool, session_id="h1",
                                    args={"path": "src/b.py", "content": "x"}, result="{}")
    got = calls("post-edit", "edit-check", wait=4)
    assert sorted(c["event"] for c in got) == ["edit-check"] * 2 + ["post-edit"] * 2
    for call in got:
        if call["event"] == "edit-check":
            assert call["tool_name"] in ("Write", "Edit") and call["session_id"] == "h1"
            assert call["tool_input"]["file_path"] == "src/b.py"
        else:
            assert call["path"] == "src/b.py"


@pytest.mark.sr("SR-475")
def test_ex1_a_subagent_stop_and_a_session_end_reach_iaso(project: Path, tmp_path: Path,
                                                         monkeypatch) -> None:
    """subagent_stop carries the *parent's* session id: it is the owner's session's event, not
    a child's turn to skip."""
    ctx, calls = _hook_plugin(project, tmp_path, monkeypatch, "iaso_stop_end")
    ctx.hooks["subagent_stop"](parent_session_id="h1", child_session_id="c1",
                               child_role=None, child_summary="done", child_status="completed",
                               tool_call_history=[], duration_ms=12, parent_turn_id="t1")
    ctx.hooks["on_session_finalize"](session_id="h1", platform="cli", reason="session_boundary")
    (stopped,) = calls("subagent-stop", wait=1)
    (ended,) = calls("session-end", wait=1)
    assert stopped["session_id"] == "h1" and ended["session_id"] == "h1"


@pytest.mark.sr("SR-475")
def test_a_turn_or_a_process_exit_does_not_end_the_session(project: Path, tmp_path: Path,
                                                          monkeypatch) -> None:
    """report-de815e0e: Hermes fires on_session_end after every turn and on_session_finalize
    ("shutdown") at every process exit, one-shot rounds included; the session is resumed after
    both, so neither marks it ended (the worker would leave the queue the next round waits on).
    A /new ends it."""
    ctx, calls = _hook_plugin(project, tmp_path, monkeypatch, "iaso_no_end")
    assert "on_session_end" not in ctx.hooks
    ctx.hooks["on_session_finalize"](session_id="h1", platform="cli", reason="shutdown")
    ctx.hooks["subagent_stop"](parent_session_id="h1", child_session_id="c1",
                               child_role=None, child_summary="done", child_status="completed",
                               tool_call_history=[], duration_ms=1, parent_turn_id="t1")
    calls("subagent-stop", wait=1)          # a call the plugin made would have landed by now
    assert calls("session-end") == []
    ctx.hooks["on_session_finalize"](session_id="h1", platform="cli", reason="session_boundary")
    (ended,) = calls("session-end", wait=1)
    assert ended["reason"] == "session_boundary"


# the real iaso behind the rendered plugin

@pytest.fixture
def real_plugin(project: Path, monkeypatch):
    git_args = ["checkout", "-q", "-b", "feature"]    # main's checkout is guarded on its own
    subprocess.run(["git", *git_args], cwd=project, check=True, capture_output=True)
    plugin_dir = hermes.plugin_dir()
    hermes.install(project)
    (plugin_dir / "plugin.py").write_text(
        hermes.render("plugin.py", [sys.executable, "-m", "iaso"], project), "utf-8")
    plugin = _load_plugin(plugin_dir, "iaso_hermes_real_guard")
    monkeypatch.chdir(project)
    return plugin


def _hold(project: Path, session: str, reason: str) -> None:
    gate = project / ".iaso" / "session" / session / "gate"
    gate.parent.mkdir(parents=True, exist_ok=True)
    gate.write_text(json.dumps({"state": "closed", "reason": reason,
                                "message_digest": "d", "since": "2026-12-04T00:00:00Z"}),
                    "utf-8")


@pytest.mark.sr("SR-475")
def test_ex1_real_iaso_refuses_a_write_while_a_question_waits_and_names_it(
        project: Path, real_plugin) -> None:
    _hold(project, "h-wait", "Which database should it use?")
    target = project / "src" / "calc.py"
    before = target.read_bytes()
    for tool, args in (("write_file", {"path": "src/calc.py", "content": "x = 1\n"}),
                       ("patch", {"path": "src/calc.py", "old_string": "a + b",
                                  "new_string": "a - b"})):
        refused = real_plugin.pre_tool_call(session_id="h-wait", tool_name=tool, args=args)
        assert refused and refused["action"] == "block", tool
        assert "Which database should it use?" in refused["message"]
    assert target.read_bytes() == before
    # once the owner has answered (the gate is open) the same call is let through
    (project / ".iaso" / "session" / "h-wait" / "gate").write_text(
        json.dumps({"state": "open"}), "utf-8")
    assert real_plugin.pre_tool_call(session_id="h-wait", tool_name="write_file",
                                     args={"path": "src/calc.py", "content": "x"}) is None


@pytest.mark.sr("SR-475")
def test_ex1_real_iaso_guard_refuses_what_only_the_owner_does_in_the_terminal_tool(
        project: Path, real_plugin) -> None:
    refused = real_plugin.pre_tool_call(session_id="h-g", tool_name="terminal",
                                        args={"command": "iaso approve SR-001"})
    assert refused and refused["action"] == "block" and "refused" in refused["message"]
    assert real_plugin.pre_tool_call(session_id="h-g", tool_name="terminal",
                                     args={"command": "ls"}) is None


@pytest.mark.sr("SR-475")
def test_ex2_real_iaso_records_a_clarify_answer_as_the_owners(project: Path,
                                                              real_plugin) -> None:
    """The same entry an AskUserQuestion answer logs: the question, the answer, via the
    question tool."""
    import time

    from iaso.api import open_core

    result = {"responses": [{"question": "Which database?", "choices_offered": ["A", "B"],
                             "status": "answered", "user_response": "B"}],
              "outcome": "submitted"}
    real_plugin.post_tool_call(
        tool_name="clarify", session_id="h-q", task_id="t", tool_call_id="c",
        args={"questions": [{"question": "Which database?", "choices": ["A", "B"]}]},
        result=json.dumps(result))
    deadline = time.monotonic() + 15
    entries: list = []
    while not entries and time.monotonic() < deadline:
        entries = [e for e in open_core(project).events() if e.kind == "question-answer"]
        time.sleep(0.1)
    assert [(e.payload["question"], e.payload["answer"]) for e in entries] == [
        ("Which database?", "B")]
    assert entries[0].payload["via"] == "question-tool"


@pytest.mark.sr("SR-475")
def test_ex3_the_plugin_registers_no_iaso_command(project: Path, real_plugin) -> None:
    ctx = FakeCtx()
    real_plugin.register(ctx)
    assert "iaso" not in ctx.commands and ctx.commands == {} and ctx.injected == []
    assert not hasattr(real_plugin, "command")


@pytest.mark.sr("SR-475")
def test_the_probe_fixtures_are_those_of_hermes_0_23_6() -> None:
    data = json.loads((Path(__file__).parent / "hermes_probe" /
                       "hook_payloads.json").read_text("utf-8"))
    assert "0.23.6" in data["provenance"]["runtime_version"]
    for event in ("pre_tool_call", "post_tool_call", "subagent_stop", "on_session_finalize"):
        assert event in data["events"], event
    assert {"tool_name", "args", "session_id"} <= set(data["events"]["pre_tool_call"]["kwargs"])
    assert "parent_session_id" in data["events"]["subagent_stop"]["kwargs"]


@pytest.mark.sr("SR-475")
def test_docs_hosts_lists_every_hermes_hook_of_the_plugin() -> None:
    text = (Path(__file__).resolve().parents[2] / "docs" / "hosts.md").read_text("utf-8")
    section = text[text.index("## Hermes"):]
    for needle in ("0.23.6", "pre_tool_call", "subagent_stop", "on_session_finalize", "clarify"):
        assert needle in section, needle


@pytest.mark.sr("SR-475")
def test_the_generated_plugin_imports_and_registers_without_iaso_importable(
        project: Path, tmp_path: Path) -> None:
    """Hermes loads the plugin in its own interpreter, where iaso is not importable: the
    plugin may use the standard library only (it calls the iaso command for everything)."""
    hermes.install(project, launcher="path")
    plugin_dir = hermes.plugin_dir()
    manifest = (plugin_dir / "plugin.yaml").read_text("utf-8")
    probe = tmp_path / "probe.py"
    probe.write_text(
        "import importlib.util, sys\n"
        "assert importlib.util.find_spec('iaso') is None, 'iaso is importable here'\n"
        "spec = importlib.util.spec_from_file_location('iaso_hermes_plugin', "
        f"{str(plugin_dir / '__init__.py')!r},\n"
        f"    submodule_search_locations=[{str(plugin_dir)!r}])\n"
        "module = importlib.util.module_from_spec(spec)\n"
        "sys.modules[spec.name] = module\n"
        "spec.loader.exec_module(module)\n"
        "hooks = []\n"
        "class Ctx:\n"
        "    def register_hook(self, name, callback): hooks.append(name)\n"
        "    def register_command(self, *a, **k): pass\n"
        "    def register_skill(self, *a, **k): pass\n"
        "module.register(Ctx())\n"
        "print(' '.join(hooks))\n", "utf-8")
    base = Path(sys.base_prefix) / ("python.exe" if os.name == "nt" else "bin/python3")
    done = subprocess.run([str(base), "-I", str(probe)], capture_output=True, text=True,
                          cwd=tmp_path, env={"PATH": os.environ.get("PATH", "")})
    assert done.returncode == 0, done.stderr[-800:]
    registered = done.stdout.split()
    assert {"pre_tool_call", "post_tool_call", "subagent_stop",
            "on_session_finalize"} <= set(registered)
    for name in registered:          # the manifest names every hook the plugin registers
        assert f"  - {name}\n" in manifest, name


def _second_project(tmp_path: Path, write_record, name: str) -> Path:
    other = tmp_path / name
    other.mkdir()
    (other / ".iaso").mkdir()
    return other


@pytest.mark.sr("SR-475")
def test_the_plugin_bound_to_repo_a_ignores_a_session_in_repo_b(
        project: Path, tmp_path: Path, write_record, monkeypatch) -> None:
    repo_b = _second_project(tmp_path, write_record, "repo-b")
    (repo_b / "sub").mkdir()
    ctx, calls = _fake_plugin(project, tmp_path, monkeypatch, "iaso_bound_a")
    in_b, in_a = FakeCtx(session_cwd=repo_b / "sub"), FakeCtx(session_cwd=project)
    plugin = _load_plugin(hermes.plugin_dir(), "iaso_bound_a2")
    plugin.register(in_b)                      # the ctx of a session working in repo B
    assert in_b.hooks["pre_llm_call"](session_id="b", user_message="hi") is None
    assert in_b.hooks["pre_verify"](session_id="b", attempt=0) is None
    assert in_b.hooks["transform_llm_output"](session_id="b", response_text="r") is None
    in_b.hooks["post_tool_call"](session_id="b", tool_name="write_file", args={"path": "a"})
    assert in_b.hooks["pre_tool_call"](session_id="b", tool_name="terminal",
                                       args={"command": "ls"}) is None
    assert calls() == []                       # no subprocess for repo B
    plugin.register(in_a)                      # now the ctx of a session working in repo A
    assert in_a.hooks["pre_llm_call"](session_id="a", user_message="hi") == {
        "context": "ctx session-start\nctx prompt"}
    assert all(Path(c["cwd"]).resolve() == project.resolve() for c in calls())
    assert [c["event"] for c in calls()] == ["session-start", "prompt"]


@pytest.mark.sr("SR-475")
def test_a_second_project_cannot_install_into_the_same_profile(
        project: Path, tmp_path: Path, write_record) -> None:
    from iaso.hosts.common import InstallError

    other = _second_project(tmp_path, write_record, "repo-two")
    hermes.install(project)
    before = snapshot(hermes.hermes_home())
    with pytest.raises(InstallError) as caught:
        hermes.install(other)
    assert str(project.resolve()) in str(caught.value) and "uninstall" in str(caught.value)
    assert snapshot(hermes.hermes_home()) == before
    hermes.install(project)                     # the bound one may reinstall
    hermes.uninstall(other)                     # the other one's uninstall leaves it alone
    assert (hermes.plugin_dir() / "plugin.py").exists()
    hermes.uninstall(project)
    assert not (hermes.plugin_dir() / "plugin.py").exists()
    hermes.install(other)                       # free again


@pytest.mark.sr("SR-476")
def test_install_removes_the_old_project_copy_and_keeps_a_foreign_file(
        project: Path) -> None:
    old = project / hermes.LEGACY_DIR
    old.mkdir(parents=True)
    for name in hermes.FILES:
        (old / name).write_text(hermes.render(name, ["iaso"], project), "utf-8")
    (old / "notes.txt").write_text("mine\n", "utf-8")
    hermes.install(project)
    assert not any((old / name).exists() for name in hermes.FILES)
    assert (old / "notes.txt").read_text("utf-8") == "mine\n"
    assert (project / ".hermes" / "plugins" / "other" / "plugin.yaml").exists()
    assert (hermes.plugin_dir() / "plugin.py").exists()


# --- /iaso is a Hermes profile skill (DEC-714) ---

SCAFFOLD = json.loads((Path(__file__).parent / "hermes_probe" /
                       "skill_scaffold.json").read_text("utf-8"))
CLAUDE_ONLY_WORDS = ("AskUserQuestion", "Claude Code's question tool", "TodoWrite",
                     "ExitPlanMode", "mcp__", "claude -p", "Workflow tool", "Agent tool",
                     "Task tool", "$ARGUMENTS", "${CLAUDE_PLUGIN_ROOT}", "{iaso}")


def _iaso_skill() -> Path:
    return hermes.hermes_home() / "skills" / "iaso" / "SKILL.md"


@pytest.mark.sr("SR-475")
def test_install_writes_the_iaso_profile_skill_and_uninstall_removes_it(project: Path) -> None:
    hermes.install(project, launcher="path")
    text = _iaso_skill().read_text("utf-8")
    assert text.startswith("---\nname: iaso\ndescription: ")
    assert "iaso in plain words" in text.split("---")[1]
    assert "The owner invoked this skill as `/iaso`" in text and "clarify" in text
    for word in CLAUDE_ONLY_WORDS:
        assert word not in text, word
    assert "Generated by `iaso hosts install hermes`" in text
    assert hermes.install(project, launcher="path").changed == []     # twice: nothing changes
    hermes.uninstall(project)
    assert not _iaso_skill().exists() and not _iaso_skill().parent.exists()


@pytest.mark.sr("SR-475")
def test_a_foreign_iaso_skill_is_kept_and_install_refuses_naming_it(project: Path) -> None:
    from iaso.hosts.common import InstallError
    _iaso_skill().parent.mkdir(parents=True)
    _iaso_skill().write_text("---\nname: iaso\n---\nmine\n", "utf-8")
    with pytest.raises(InstallError, match=r"skills[/\\]iaso[/\\]SKILL.md"):
        hermes.install(project, launcher="path")
    assert _iaso_skill().read_text("utf-8") == "---\nname: iaso\n---\nmine\n"
    hermes.uninstall(project)
    assert _iaso_skill().exists()


def _payload_plugin(project: Path, tmp_path: Path, monkeypatch, name: str):
    ctx, calls = _fake_plugin(project, tmp_path, monkeypatch, name)
    return ctx, calls


@pytest.mark.sr("SR-475")
def test_the_prompt_payload_recovers_the_typed_iaso_command_from_hermes_scaffold(
        project: Path, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "session_rules", None)    # no Hermes module: the fallback
    ctx, calls = _payload_plugin(project, tmp_path, monkeypatch, "iaso_scaffold_fallback")
    scaffold = SCAFFOLD["scaffold"]
    ctx.hooks["pre_llm_call"](session_id="s1", user_message=scaffold)
    ctx.hooks["pre_llm_call"](session_id="s1", user_message="just a message")
    bare = scaffold.rsplit("The user has provided", 1)[0]
    ctx.hooks["pre_llm_call"](session_id="s1", user_message=bare)
    noted = scaffold + "\n\n[Runtime note: something]"
    ctx.hooks["pre_llm_call"](session_id="s1", user_message=noted)
    other = scaffold.replace('"iaso"', '"iaso-intent"').replace("intent add shout", "add shout")
    ctx.hooks["pre_llm_call"](session_id="s1", user_message=other)
    foreign = scaffold.replace('"iaso"', '"other"')
    ctx.hooks["pre_llm_call"](session_id="s1", user_message=foreign)
    texts = [c["text"] for c in calls() if c["event"] == "prompt"]
    assert texts == ["/iaso intent add shout", "just a message", "/iaso",
                     "/iaso intent add shout", "/iaso intent add shout", foreign]


@pytest.mark.sr("SR-475")
def test_the_prompt_payload_uses_hermes_own_helper_when_importable(
        project: Path, tmp_path: Path, monkeypatch) -> None:
    import types
    turns = types.ModuleType("session_rules.turns")
    turns.extract_user_instruction_from_skill_message = lambda text: "intent add shout"
    package = types.ModuleType("session_rules")
    package.turns = turns
    monkeypatch.setitem(sys.modules, "session_rules", package)
    monkeypatch.setitem(sys.modules, "session_rules.turns", turns)
    ctx, calls = _payload_plugin(project, tmp_path, monkeypatch, "iaso_scaffold_helper")
    ctx.hooks["pre_llm_call"](session_id="s1", user_message=SCAFFOLD["scaffold"])
    assert [c["text"] for c in calls() if c["event"] == "prompt"] == [
        "/iaso intent add shout"]


@pytest.mark.sr("SR-475")
def test_pre_tool_call_judges_a_terminal_command_in_its_workdir(
        project: Path, tmp_path: Path, monkeypatch) -> None:
    ctx, calls = _hook_plugin(project, tmp_path, monkeypatch, "iaso_pre_tool_workdir")
    work = tmp_path / "worktree-smoke"
    work.mkdir()
    with_dir = dict(command="git add a", workdir=str(work))
    ctx.hooks["pre_tool_call"](tool_name="terminal", session_id="h1", args=with_dir)
    ctx.hooks["pre_tool_call"](tool_name="terminal", session_id="h1",
                               args=dict(command="git add a"))
    first, second = calls("pre-tool")
    assert first["cwd"] == str(work)
    assert second["cwd"] == str(project)


@pytest.mark.sr("SR-611")
def test_partial_hermes_replies_keep_the_native_question_slot(
        project: Path, tmp_path: Path, monkeypatch) -> None:
    ctx, calls = _hook_plugin(project, tmp_path, monkeypatch, "iaso_partial_reply")
    questions = [{"id": name, "question": "Which setting?", "choices": ["A", "B"]}
                 for name in ("first", "second")]
    ctx.hooks["post_tool_call"](
        tool_name="clarify", session_id="h1", tool_call_id="batch",
        args={"questions": questions}, result={"responses": [{
            "id": "second", "question": "Which setting?", "choices_offered": ["A", "B"],
            "status": "answered", "user_response": "B",
        }]},
    )
    (call,) = calls("question-answer", wait=1)
    assert call["tool_response"]["answers_by_id"] == {"second": "B"}
    assert call["tool_input"]["questions"][0]["id"] == "second"


@pytest.mark.sr("SR-611")
def test_hermes_keeps_ambiguous_partial_reply_unassigned(
        project: Path, tmp_path: Path, monkeypatch) -> None:
    ctx, calls = _hook_plugin(project, tmp_path, monkeypatch, "iaso_ambiguous_reply")
    questions = [{"id": name, "question": "Which setting?", "choices": ["A", "B"]}
                 for name in ("first", "second")]
    ctx.hooks["post_tool_call"](
        tool_name="clarify", session_id="h1", tool_call_id="batch",
        args={"questions": questions}, result={"responses": [{
            "question": "Which setting?", "status": "answered", "user_response": "B",
        }]},
    )
    (call,) = calls("question-answer", wait=1)
    assert list(call["tool_response"]["answers_by_id"].values()) == ["B"]
    assert call["tool_input"]["questions"][0]["unassigned"]


@pytest.mark.sr("SR-611")
def test_hermes_preserves_an_id_issued_by_the_reply_host(
        project: Path, tmp_path: Path, monkeypatch) -> None:
    ctx, calls = _hook_plugin(project, tmp_path, monkeypatch, "iaso_host_id")
    questions = [{"question": "Which setting?", "choices": ["A", "B"]} for _ in range(2)]
    ctx.hooks["post_tool_call"](
        tool_name="clarify", session_id="h1", tool_call_id="batch",
        args={"questions": questions}, result={"responses": [{
            "id": "host-42", "question": "Which setting?", "status": "answered",
            "user_response": "B",
        }]},
    )
    (call,) = calls("question-answer", wait=1)
    [shown] = call["tool_input"]["questions"]
    assert shown["response_question_id"] == "host-42"
    assert call["tool_response"]["answers_by_id"][shown["id"]] == "B"
    assert shown["unassigned"]
