"""The Codex adapter (sp4 4.1, SR-054)."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from fakecommand import write_command
from hosts_helpers import (
    approvals_written,
    approve_in_agent_shell,
    git,
    make_project,
    snapshot,
)

from iaso.cli import main
from iaso.hosts.codex import install as codex
from iaso.hosts.common import IS_WINDOWS, NO_MARKER_LINE, InstallError, shell_command

pytestmark = pytest.mark.sr("SR-283")

FOREIGN_HOOK = {"type": "command", "command": "echo mine"}
FOREIGN_TOML = '[mcp_servers.other]\ncommand = "other"\n'


@pytest.fixture
def project(repo: Path, write_record, tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))  # no user notify
    make_project(repo, write_record, decision=False)
    (repo / "AGENTS.md").write_text("# Owner's notes\n\nKeep it simple.\n", "utf-8")
    (repo / ".codex").mkdir()
    (repo / ".codex" / "hooks.json").write_text(json.dumps(
        {"hooks": {event: [{"hooks": [FOREIGN_HOOK]}]
                   for event in ("Stop", "PreToolUse", "PostToolUse")}}), "utf-8")
    (repo / ".codex" / "config.toml").write_text(FOREIGN_TOML, "utf-8")
    return repo


def _config(root: Path) -> dict:
    return tomllib.loads((root / ".codex" / "config.toml").read_text("utf-8"))


def test_install_idempotent_preserves_foreign(project: Path) -> None:
    codex.install(project)
    first = snapshot(project)
    assert codex.install(project).changed == []
    assert snapshot(project) == first
    agents = (project / "AGENTS.md").read_text("utf-8")
    assert agents.startswith("# Owner's notes\n\nKeep it simple.\n")
    assert agents.count("<!-- iaso:begin -->") == 1 and "turn start" in agents
    hooks = json.loads((project / ".codex" / "hooks.json").read_text("utf-8"))["hooks"]
    assert FOREIGN_HOOK in hooks["Stop"][0]["hooks"]
    for event, _ in codex.EVENTS:
        commands = [h["command"] for g in hooks[event] for h in g["hooks"]]
        ours = [c for c in commands if "--host codex" in c]
        assert len(ours) == 1 and "--format claude" in ours[0]
    config = _config(project)
    assert config["mcp_servers"]["other"]["command"] == "other"
    assert config["shell_environment_policy"]["set"]["IASO_AGENT_SESSION"] == "codex"
    assert "notify" not in config        # Codex ignores it in a project's config
    assert hooks["PreToolUse"][-1]["matcher"] == "^(Bash|apply_patch)$"
    assert hooks["PostToolUse"][-1]["matcher"] == "^request_user_input$"
    for event in ("SessionStart", "UserPromptSubmit", "Stop"):
        ours = [h["command"] for g in hooks[event] for h in g["hooks"] if "--host" in h["command"]]
        program = shlex.split(ours[0], posix=os.name != "nt")[0]   # keeps Windows backslashes
        if program != "uv" or shutil.which("uv"):    # report-a6fd219a: no uv, nothing to resolve
            assert Path(program).is_absolute()       # no PATH lookup by the host


@pytest.mark.sr("SR-619")
def test_session_start_refreshes_an_old_hook_file(project: Path, monkeypatch) -> None:
    codex.install(project)
    path = project / ".codex" / "hooks.json"
    data = json.loads(path.read_text("utf-8"))
    for event in ("PreToolUse", "PostToolUse"):
        data["hooks"].pop(event)
    path.write_text(json.dumps(data), "utf-8")
    assert codex.refresh(project) is True
    assert "PreToolUse" in codex.installed_events(project)
    assert codex.refresh(project) is False                        # fresh: left alone
    data = json.loads(path.read_text("utf-8"))
    data["hooks"]["Stop"][-1]["hooks"][-1]["command"] = "old-launcher hook stop --host codex"
    path.write_text(json.dumps(data), "utf-8")                   # an older command: also stale
    assert codex.refresh(project) is True and codex.refresh(project) is False


@pytest.mark.sr("SR-619")
def test_refresh_through_the_hook_is_stable_when_the_hooks_path_differs(
        project: Path, tmp_path: Path, monkeypatch, capsys) -> None:
    bin_dir = tmp_path / "bin"
    write_command(bin_dir, "iaso", "")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    codex.install(project)                       # the owner's shell finds iaso on its PATH
    path = project / ".codex" / "hooks.json"
    data = json.loads(path.read_text("utf-8"))
    data["hooks"].pop("PreToolUse")              # an old file: refresh has work to do
    path.write_text(json.dumps(data), "utf-8")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))   # the host's hook runs with another PATH
    monkeypatch.chdir(project)
    for _ in range(2):
        assert main(["hook", "session-start", "--host", "codex", "--root", str(project)]) == 0
        capsys.readouterr()
        after = path.read_text("utf-8")
    assert "PreToolUse" in after
    assert json.dumps(str(bin_dir / "iaso"))[1:-1] in after      # launcher kept
    assert main(["hook", "session-start", "--host", "codex", "--root", str(project)]) == 0
    assert path.read_text("utf-8") == after and "refreshed" not in capsys.readouterr().err


def test_hook_program_is_absolute(project: Path) -> None:
    """The app-server daemon runs hooks with systemd's PATH: a bare uv exits 127."""
    found = {"uv": "/home/me/.local/bin/uv"}
    assert codex.host_argv(project, ["uv", "run", "--no-sync", "iaso"], which=found.get) == [
        "/home/me/.local/bin/uv", "run", "--no-sync", "iaso"]
    assert codex.host_argv(project, [".venv/bin/python", "-m", "iaso"])[0] == (
        project.resolve() / ".venv/bin/python").as_posix()
    assert codex.host_argv(project, ["/opt/iaso"]) == ["/opt/iaso"]


def test_uninstall_removes_only_iaso(project: Path) -> None:
    before = snapshot(project)
    codex.install(project)
    codex.uninstall(project)
    after = snapshot(project)
    assert after[".codex/config.toml"] == before[".codex/config.toml"]
    assert json.loads(after[".codex/hooks.json"]) == json.loads(before[".codex/hooks.json"])
    assert after["AGENTS.md"] == before["AGENTS.md"]


def test_dry_run_writes_nothing(project: Path, monkeypatch, capsys) -> None:
    before = snapshot(project)
    monkeypatch.chdir(project)
    assert main(["hosts", "install", "codex", "--dry-run"]) == 0
    assert "would change" in capsys.readouterr().out
    assert snapshot(project) == before


def test_owner_only_refused_in_agent_shell(project: Path, monkeypatch, capsys) -> None:
    codex.install(project)
    marker = _config(project)["shell_environment_policy"]["set"]
    assert approve_in_agent_shell(project, monkeypatch, marker) == 3
    assert approve_in_agent_shell(project, monkeypatch, {}) == 3  # no marker: no terminal
    assert approvals_written(project) == []


def test_status_names_missing_marker(project: Path, monkeypatch, capsys) -> None:
    (project / ".codex" / "config.toml").write_text(
        FOREIGN_TOML + '[shell_environment_policy]\ninherit = "core"\n', "utf-8")
    report = codex.install(project)
    assert any("session marker not set" in line for line in report.lines)
    assert "IASO_AGENT_SESSION" not in (project / ".codex" / "config.toml").read_text("utf-8")
    monkeypatch.chdir(project)
    assert main(["hosts", "status", "codex"]) == 0
    out = capsys.readouterr().out
    assert NO_MARKER_LINE in out and "tamper-evident" in out
    assert "UserPromptSubmit" in out


def test_an_old_notify_line_is_removed(project: Path) -> None:
    (project / ".codex" / "config.toml").write_text(
        '# >>> iaso (iaso hosts install codex) >>>\nnotify = ["uv", "run", "iaso"]\n'
        '# <<< iaso <<<\n' + FOREIGN_TOML, "utf-8")
    codex.install(project)
    assert "notify" not in _config(project)


def _link_running_venv(project: Path) -> None:
    """``project/.venv`` names the venv running the tests (a junction on Windows)."""
    target = project / ".venv"
    if IS_WINDOWS:
        import _winapi

        _winapi.CreateJunction(sys.prefix, str(target))
    else:
        target.symlink_to(sys.prefix, target_is_directory=True)


def _installed_hook(project: Path, event: str, tool: str, args: dict, **extra) -> dict:
    hooks = json.loads((project / ".codex" / "hooks.json").read_text("utf-8"))["hooks"]
    command = hooks[event][-1]["hooks"][0]["command"]
    data = {"hook_event_name": event, "tool_name": tool, "tool_input": args,
            "session_id": "codex-thread", "cwd": str(project), **extra}
    result = subprocess.run(_platform_shells(command)[0], cwd=project, input=json.dumps(data),
                            capture_output=True, text=True, check=True, timeout=30)
    return json.loads(result.stdout or "{}")


def _git_writable(project: Path, on: bool) -> None:
    """``.git`` as Codex's workspace-write sandbox shows it to a command, or as it is."""
    for path in [project / ".git", *(project / ".git").rglob("*")]:
        path.chmod(path.stat().st_mode | 0o200 if on else path.stat().st_mode & ~0o222)


@pytest.mark.sr("SR-257")
@pytest.mark.skipif(IS_WINDOWS or getattr(os, "geteuid", lambda: 1)() == 0,
                    reason="needs a user whom file modes stop")
def test_a_capture_that_cannot_write_git_gets_its_ids_from_the_hook(
        project: Path, tmp_path: Path, capsys) -> None:
    """report-b9061526: Codex keeps .git read-only for the agent's commands; the trusted hook,
    which runs outside the sandbox, reserves what the command asked for, in any work copy."""
    from iaso import ids
    from iaso.cli import main
    from iaso.paths import IasoPaths

    _link_running_venv(project)
    codex.install(project, launcher="venv")
    work = tmp_path / "work"
    git(project, "worktree", "add", "-qb", "work", str(work))
    (work / "doc.json").write_text(json.dumps({
        "intent": {"quote": "Ship free", "readback": "Free shipping above 100"},
        "requirements": [{"title": "Free above 100", "statement": "Above 100 ships free"},
                         {"title": "Paid at 100", "statement": "100 pays shipping"}],
        "decisions": [{"title": "Limit", "question": "Is 100 free?", "chosen": "no",
                       "alternatives": ["yes"]}]}), "utf-8")

    def capture() -> int:
        _git_writable(project, False)
        try:
            return main(["capture", "--file", str(work / "doc.json"), "--root", str(work)])
        finally:
            _git_writable(project, True)

    def records() -> set[str]:
        return {p.stem for p in (work / ".iaso").glob("*s/[A-Z]*-*.md")}

    before = records()
    assert capture() == 2
    assert "run the same command again" in capsys.readouterr().err
    assert records() == before
    # another work copy takes the next number first: the reservation still skips it
    assert ids.reserve(IasoPaths(project), "requirement") == ["SR-002"]
    command = {"command": "iaso capture --file doc.json"}
    assert _installed_hook(project, "PreToolUse", "Bash", command, cwd=str(work)) == {}
    _installed_hook(project, "PreToolUse", "Bash", command, cwd=str(work))   # reserves once
    assert ids.reserve(IasoPaths(project), "requirement") == ["SR-005"]
    assert capture() == 0
    assert records() - before == {"INT-001", "SR-003", "SR-004", "DEC-001"}
    assert capture() == 2      # the request is used up: the same IDs never serve twice


@pytest.mark.sr("SR-384")
def test_installed_tool_guard_uses_the_effective_checkout(project: Path, tmp_path: Path) -> None:
    _link_running_venv(project)
    codex.install(project, launcher="venv")
    worktree = tmp_path / "worktree"
    git(project, "worktree", "add", "-qb", "work", str(worktree))
    for tool, command in (
        ("Bash", "printf blocked > src/calc.py"),
        ("apply_patch", "*** Begin Patch\n*** Add File: src/new file.py\n+ok\n*** End Patch"),
        ("apply_patch", "*** Begin Patch\n  *** Add File: src/indented.py\n+ok\n*** End Patch"),
    ):
        args = {"command": command}
        blocked = _installed_hook(project, "PreToolUse", tool, args)["hookSpecificOutput"]
        assert blocked["permissionDecision"] == "deny"
        assert "worktree" in blocked["permissionDecisionReason"]
        assert _installed_hook(project, "PreToolUse", tool, args, cwd=str(worktree)) == {}
    move = ("*** Begin Patch\n*** Update File: src/calc.py\n"
            f"*** Move to: {project / 'src' / 'renamed.py'}\n*** End Patch")
    blocked = _installed_hook(project, "PreToolUse", "apply_patch", {"command": move},
                              cwd=str(worktree))["hookSpecificOutput"]
    assert blocked["permissionDecision"] == "deny"
    assert _installed_hook(project, "PreToolUse", "Bash", {"command": "cat src/calc.py"}) == {}


@pytest.mark.sr("SR-440")
def test_installed_answer_hook_requires_the_exact_native_question(project: Path) -> None:
    from iaso.api import open_core
    from iaso.capture import proof

    _link_running_venv(project)
    codex.install(project, launcher="venv")
    (project / "check.sh").write_text("printf working\n", encoding="utf-8")
    core = open_core(project)
    proof.set_guided(core, "SR-001", "check.sh", "It prints working", "It fails to run")
    args = proof.ask(core, "SR-001", "codex-thread")
    question = args["questions"][0]
    question["id"] = "guided_proof"
    response = json.dumps({"answers": {"guided_proof": {"answers": [proof.YES]}}})
    _installed_hook(project, "PostToolUse", "request_user_input_async", args,
                    tool_response=response)
    wrapper = json.dumps([{"question": question["question"], "answer": proof.YES,
                           "questionItemId": "async-question"}])
    _installed_hook(project, "UserPromptSubmit", "", {},
                    prompt=f"<send_user_message_question_reply>\n{wrapper}\n"
                           "</send_user_message_question_reply>")
    different = {"questions": [{**question, "question": "Did it work?"}]}
    _installed_hook(project, "PostToolUse", "request_user_input", different, tool_response=response,
                    session_id="another-thread")
    assert not proof.owner_confirmed(open_core(project), "SR-001")
    _installed_hook(project, "PostToolUse", "request_user_input", args, tool_response=response)
    assert proof.owner_confirmed(open_core(project), "SR-001")


@pytest.mark.sr("SR-466")
def test_the_stand_in_owners_answers_are_logged_only_in_its_session(
        project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.api import open_core
    from iaso.hosts.claude_code.ask_gate import STAND_IN_ENV, STAND_IN_TOOL

    _link_running_venv(project)
    codex.install(project, launcher="venv")
    codex.hear_stand_in(project)
    assert not codex.refresh(project)      # a session start keeps the hook
    hooks = json.loads((project / ".codex" / "hooks.json").read_text("utf-8"))["hooks"]
    assert STAND_IN_TOOL in hooks["PostToolUse"][0]["matcher"]
    args = {"questions": [{"question": "Which format?", "options": [
        {"label": "JSON", "description": "One object"},
        {"label": "Text", "description": "Lines"}]}]}
    data = {**args, "answers": {"Which format?": "JSON"}}
    result = {"content": [{"type": "text", "text": "answered"}], "structuredContent": data}

    def answers() -> list[str]:
        return [e.payload["answer"] for e in open_core(project).events()
                if e.kind == "question-answer"]

    monkeypatch.delenv(STAND_IN_ENV, raising=False)
    _installed_hook(project, "PostToolUse", STAND_IN_TOOL, args, tool_response=result)
    assert answers() == []                 # an agent's own tool of that name is nobody's word
    monkeypatch.setenv(STAND_IN_ENV, "1")
    _installed_hook(project, "PostToolUse", STAND_IN_TOOL, args, tool_response=result)
    assert answers() == ["JSON"]
    codex.uninstall(project)
    left = project / ".codex" / "hooks.json"
    assert not left.exists() or STAND_IN_TOOL not in left.read_text("utf-8")


def _platform_shells(command: str) -> list[list[str] | str]:
    if IS_WINDOWS:  # Codex runs hook commands through cmd or PowerShell
        return [f'cmd /d /s /c "{command}"',
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", command]]
    return [["sh", "-c", command]]


def test_hook_commands_run_in_the_platform_shell(project: Path) -> None:
    """Every hook command written to .codex/hooks.json runs as written in the platform shell
    (cmd and PowerShell on Windows), with the project's venv interpreter as the launcher."""
    _link_running_venv(project)
    codex.install(project, launcher="venv")
    hooks = json.loads((project / ".codex" / "hooks.json").read_text("utf-8"))["hooks"]
    ours = {name: next(h["command"] for g in hooks[name] for h in g["hooks"]
                       if "--host codex" in h["command"])
            for name, _ in codex.EVENTS}
    start = ours["SessionStart"]
    for name, event in codex.EVENTS:  # one renderer: the commands differ by event only
        assert ours[name] == start.replace(" session-start ", f" {event} ")
    assert "'" not in start
    env = {k: v for k, v in os.environ.items() if k != "IASO_AGENT_SESSION"}
    for shell in _platform_shells(start):
        result = subprocess.run(shell, cwd=project, input="{}", capture_output=True,
                                text=True, encoding="utf-8", env=env, timeout=120)
        assert result.returncode == 0, (shell, result.stdout, result.stderr)
        # SR-374: an empty project has nothing to say at session start (no counts)
        assert not result.stdout.strip() or "hookSpecificOutput" in result.stdout, (
            shell, result.stdout, result.stderr)
        assert not (project / ".iaso" / "session" / "errors.log").exists()


def test_windows_hook_command_refuses_what_cmd_and_powershell_cannot_both_run() -> None:
    assert shell_command([".venv/Scripts/python.exe", "-m", "iaso"], windows=True) == \
        ".venv\\Scripts\\python.exe -m iaso"
    with pytest.raises(InstallError, match="cmd and PowerShell"):
        shell_command(["C:/Program Files/py/python.exe", "-m", "iaso"], windows=True)


@pytest.mark.sr("SR-611")
def test_native_question_batch_duplicate_wording_and_retry(project: Path) -> None:
    from iaso.api import open_core

    _link_running_venv(project)
    codex.install(project, launcher="venv")
    args = {"questions": [
        {"id": key, "question": "Which setting?", "options": [
            {"label": "First", "description": "The first setting"},
            {"label": "Second", "description": "The second setting"},
        ]} for key in ("a", "b", "c")
    ]}
    response = {"answers": {"a": {"answers": ["First"]}, "b": {"answers": ["Second"]}}}
    for _ in range(2):
        _installed_hook(project, "PostToolUse", "request_user_input", args,
                        tool_response=response, tool_use_id="test-batch")
    events = [entry.payload for entry in open_core(project).events()
              if entry.kind == "question-answer"]
    assert {event["host_question_id"]: event["answer"] for event in events} == {
        "a": "First", "b": "Second",
    }
    assert len(events) == len({event["question_id"] for event in events}) == 2
