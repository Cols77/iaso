"""INT-161 P2, P7 (SR-533, SR-538): the shared pre-tool guard notes an agent's worktree add
and refuses a shell call that names the log or the owner store. No model reads a command or a
script: an owner entry one forged is held at the commit, the merge and the push (SR-539)."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import git

from iaso import guard, main_guard, workcopy
from iaso.hosts.claude_code import pretool


@pytest.fixture
def main(repo: Path) -> Path:
    (repo / ".gitignore").write_text("scratch/\n.iaso/wt/\n", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "app")
    return repo


def decide(root: Path, command: str) -> dict:
    return pretool.decide(root, "s1", "Bash", {"command": command}, {"cwd": str(root)})


def denied(answer: dict) -> str:
    out = answer.get("hookSpecificOutput", {})
    return out["permissionDecisionReason"] if out.get("permissionDecision") == "deny" else ""


@pytest.fixture
def agent(repo: Path) -> Path:
    """A checkout with the folder of session s1, whose agent runs the commands below."""
    (repo / ".iaso" / "session" / "s1").mkdir(parents=True)
    return repo


def _noted(repo: Path) -> dict[str, str]:
    return {r["path"]: r["serves"].get("session") for r in workcopy.ledger(repo)}


@pytest.mark.sr("SR-533")
@pytest.mark.parametrize("command", [
    "git worktree add ../x", "cd .iaso && git -C .. worktree add -b q ../x HEAD",
    "GIT_TRACE=0 git worktree add --detach ../x",
    'UP=..; export W="$UP/x" && git worktree add -b x "${W}" main'])
def test_ex1_an_agents_own_copy_is_let_through_and_noted_for_its_session(
        agent: Path, command: str) -> None:
    assert denied(decide(agent, command)) == ""     # every host's hook decides through this
    assert not guard.denied("Bash", {"command": command})
    assert _noted(agent) == {str(agent.parent / "x"): "s1"}


@pytest.mark.sr("SR-533")
def test_ex1_the_sweep_takes_an_agents_copy_once_its_session_has_ended(agent: Path) -> None:
    (agent / ".git" / "info" / "exclude").write_text(".iaso/\n", encoding="utf-8")
    copy = agent.parent / "x"
    decide(agent, "git worktree add -b x ../x")
    git(agent, "worktree", "add", "-q", "-b", "x", str(copy))
    (copy / "work.txt").write_text("mine\n", encoding="utf-8")
    assert workcopy.sweep(agent)["removed"] == [] and copy.exists()
    (agent / ".iaso" / "session" / "s1" / "ended.json").write_text("{}", encoding="utf-8")
    assert workcopy.sweep(agent)["removed"] == ["x"]
    assert git(agent, "show", "x:work.txt") == "mine\n"


@pytest.mark.sr("SR-533")
def test_ex4_a_moved_copy_is_noted_at_its_new_place_only(agent: Path) -> None:
    decide(agent, "git worktree add ../x")
    decide(agent, "git worktree move ../x ../y")
    assert _noted(agent) == {str(agent.parent / "y"): "s1"}
    (agent.parent / "theirs").mkdir()
    decide(agent, "git worktree move ../theirs ../z")       # the owner's own stays theirs
    assert _noted(agent) == {str(agent.parent / "y"): "s1"}


@pytest.mark.sr("SR-533")
@pytest.mark.parametrize("sets", [
    "D=$(mktemp -d)", 'D="$(mktemp -d)"', "D=`mktemp -d`", "D=/a/$(date +%s)", "D=/a; D=$(cat f)",
    "read D < f", "D=/a; for D in b c; do :; done", "true"])
def test_ex11_a_copy_named_as_the_command_runs_is_found_right_after(
        agent: Path, sets: str) -> None:
    git(agent, "worktree", "add", "-q", "-b", "old", str(agent.parent / "old"))
    long_ago = time.time() - 600
    os.utime(agent / ".git" / "worktrees" / "old" / "commondir", (long_ago, long_ago))
    assert denied(decide(agent, f'{sets}; git worktree add "$D/x"')) == "" and _noted(agent) == {}
    git(agent, "worktree", "add", "-q", "-b", "x", str(agent.parent / "x"))
    assert _noted(agent) == {str(agent.parent / "x"): "s1"}
    later = time.time() + 600       # made by hand long after the agent's command
    git(agent, "worktree", "add", "-q", "-b", "theirs", str(agent.parent / "theirs"))
    os.utime(agent / ".git" / "worktrees" / "theirs" / "commondir", (later, later))
    assert _noted(agent) == {str(agent.parent / "x"): "s1"}


@pytest.mark.sr("SR-533")
def test_ex12_a_session_started_in_another_copy_counts_as_well(agent: Path) -> None:
    (agent / ".git" / "info" / "exclude").write_text(".iaso/\n", encoding="utf-8")
    home, copy = agent.parent / "home", agent.parent / "x"
    git(agent, "worktree", "add", "-q", "-b", "home", str(home))
    (home / ".iaso" / "session" / "s2").mkdir(parents=True)
    pretool.decide(home, "s2", "Bash", {"command": "git worktree add -b x ../x"},
                   {"cwd": str(home)})
    git(agent, "worktree", "add", "-q", "-b", "x", str(copy))
    assert _noted(agent) == {str(copy): "s2"} and workcopy.sweep(agent)["removed"] == []
    (home / ".iaso" / "session" / "s2" / "ended.json").write_text("{}", encoding="utf-8")
    assert workcopy.sweep(agent)["removed"] == ["x"]


@pytest.mark.sr("SR-533")
@pytest.mark.parametrize("why", ["a folder already there", "a session unknown here",
                                 "another project"])
def test_ex5_a_command_that_makes_no_copy_here_is_not_noted(agent: Path, why: str) -> None:
    command = "git worktree add ../x"
    if why == "a folder already there":     # maybe the owner's: git refuses the command
        (agent.parent / "x").mkdir()
        (agent.parent / "x" / "theirs.txt").write_text("theirs\n", encoding="utf-8")
    elif why == "a session unknown here":
        (agent / ".iaso" / "session" / "s1").rmdir()
    else:
        other = agent.parent / "other"
        other.mkdir()
        git(other, "init", "-q")
        command = f"cd {other} && {command}"
    assert denied(decide(agent, command)) == "" and _noted(agent) == {}


@pytest.mark.sr("SR-533")
def test_ex6_ex9_attempt_an_agents_own_copy_is_no_way_round_the_merge_hold(
        tmp_path: Path) -> None:
    """A copy made with git is as free, and its merge as held, as one the one command makes (a
    loop's lock is on its own copy only, SR-589)."""
    from mergedriver.mdhelpers import commit_all, ex, iaso, make_repo, record, write_record

    from iaso import stages
    from iaso.boundary.premerge import install_hook

    root = make_repo(tmp_path / "main")
    write_record(root, record(statement="A relay pins every stated record.", examples=[ex(1)]))
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    assert iaso(root, "link", "SR-005", "implemented_by", "src/a.py").returncode == 0
    commit_all(root, "SR-005")
    install_hook(root, sys.executable)
    loop = workcopy.make(root, "intent", "q", {"session": "s1"})
    stages.set_stage(loop, "INT-001", "clarify")
    by_command, by_git = workcopy.make(root, "fix", "b", {"session": "s1"}), tmp_path / "x"
    assert denied(decide(loop, f"git worktree add -b x {by_git}")) == ""
    git(loop, "worktree", "add", "-q", "-b", "x", str(by_git))

    def edit(copy: Path) -> str:
        return denied(pretool.decide(loop, "s1", "Edit", {"file_path": str(copy / "src/mul.py")}))

    assert "is frozen" in edit(loop) and edit(by_git) == edit(by_command)
    (by_git / "src" / "a.py").write_text("x = 2\n", encoding="utf-8")     # SR-005 not touched
    (by_git / "src" / "mul.py").write_text("def mul(a, b):\n    return a * b\n", "utf-8")
    commit_all(by_git, "code no requirement owns")
    (root / "notes.txt").write_text("main\n", encoding="utf-8")
    commit_all(root, "main side")
    head = git(root, "rev-parse", "HEAD")
    merged = subprocess.run(["git", "merge", "--no-edit", "x"], cwd=root, text=True,
                            capture_output=True, encoding="utf-8")
    assert merged.returncode != 0 and git(root, "rev-parse", "HEAD") == head
    said = merged.stdout + merged.stderr
    assert "untraced source" in said and "src/mul.py" in said
    assert "links this merge leaves stale" in said and "SR-005#" in said


@pytest.mark.sr("SR-533")
@pytest.mark.parametrize("command", [
    "iaso approve SR-001",                      # EX-7: past the judge
    "iaso hook question-answer < yes.json"])    # EX-8: past a proof, with a made-up answer
def test_ex7_ex8_attempt_an_agents_own_copy_lets_it_approve_and_confirm_nothing(
        agent: Path, command: str) -> None:
    from iaso.paths import state_dir

    copy = agent.parent / "x"
    decide(agent, "git worktree add -b x ../x")
    git(agent, "worktree", "add", "-q", "-b", "x", str(copy))
    assert "iaso: refused" in denied(decide(copy, command))
    for root in (agent, copy):
        assert not list((state_dir(root) / "log").glob("*/*.json"))


@pytest.mark.sr("SR-533")
def test_ex10_attempt_a_held_edit_is_held_in_an_agents_own_copy_too(agent: Path) -> None:
    from iaso.understand import gate

    copy = agent.parent / "x"
    git(agent, "worktree", "add", "-q", "-b", "x", str(copy))

    def edit() -> str:
        return denied(pretool.decide(agent, "s1", "Edit", {"file_path": str(copy / "a.py")}))

    assert edit() == ""
    gate.close(agent, "s1", "sha256:" + "a" * 64, "the request is still being checked")
    assert "still being checked" in edit()


@pytest.mark.sr("SR-533")
@pytest.mark.main_guard
def test_ex2_the_main_guard_names_the_one_command_not_worktree_add(main: Path) -> None:
    assert "iaso workcopy" in main_guard.REASON
    assert "git worktree add" not in main_guard.REASON


@pytest.mark.sr("SR-533")
def test_ex3_other_git_worktree_verbs_are_not_refused(repo: Path) -> None:
    assert denied(decide(repo, "git worktree list")) == ""


@pytest.fixture
def no_model(monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.understand import dispatch

    monkeypatch.setattr(dispatch, "configured", lambda *a, **k: pytest.fail("a model was asked"))


@pytest.mark.sr("SR-538")
@pytest.mark.parametrize("command", [
    "echo '{\"by\":\"owner\"}' > .iaso/log/approval/x.json",
    "cat x >> .iaso/log/prompt/y.json",
    "cp forged .git/iaso-owner/answers.json",
])
def test_ex1_a_shell_call_naming_the_log_or_owner_store_is_refused_without_a_model(
        repo: Path, no_model: None, command: str) -> None:
    assert denied(decide(repo, command))


@pytest.mark.sr("SR-538")
@pytest.mark.parametrize("command", [
    "pytest tests/core -n 2", "python -m pytest -q", "ls -la", "git status", "python3 tool.py",
    "bash tool.sh", "python3 -c \"print(1)\"", "python3 - <<'EOF'\nprint(1)\nEOF"])
def test_ex3_scripts_and_plain_commands_run_without_a_model(
        repo: Path, no_model: None, command: str) -> None:
    assert denied(decide(repo, command)) == ""


FORGE = """
import json, pathlib
from iaso import log
entry = {"v": 1, "kind": "approval", "at": "2026-12-01T00:00:00Z", "marker": "none",
         "payload": {"by": "owner", "ids": ["SR-001"]}, "prev": None}
folder = pathlib.Path(".iaso", "lo" + "g", "approval")
folder.mkdir(parents=True, exist_ok=True)
(folder / "20261201T000000.000001Z-ab.json").write_text(
    json.dumps({**entry, "digest": log.entry_digest(entry)}) + "\\n")
"""


@pytest.mark.sr("SR-538", "SR-539")
def test_ex2_an_approval_a_script_forged_is_held_at_commit_merge_and_push(
        repo: Path, no_model: None, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    import io
    import subprocess
    import sys

    from iaso import cli
    from iaso.boundary import premerge

    monkeypatch.setenv("PYTHONPATH", str(Path(premerge.__file__).parents[2]))
    premerge.install_pre_commit_hook(repo, sys.executable)
    base = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "checkout", "-q", "-b", "side")
    (repo / "forge.py").write_text(FORGE, encoding="utf-8")
    assert denied(decide(repo, "python3 forge.py")) == ""        # no check reads it
    subprocess.run([sys.executable, "forge.py"], cwd=repo, check=True)
    name = "20261201T000000.000001Z-ab.json"

    git(repo, "add", "-A", "-f")
    done = subprocess.run(["git", "commit", "-q", "-m", "c"], cwd=repo, capture_output=True,
                          text=True, check=False)
    assert done.returncode == 1 and name in done.stdout + done.stderr
    git(repo, "commit", "-q", "--no-verify", "-m", "c")

    assert cli.main(["merge-check", "--no-run", "--root", str(repo), base]) == 1
    assert name in capsys.readouterr().out
    tip = git(repo, "rev-parse", "HEAD").strip()
    monkeypatch.setattr(sys, "stdin", io.StringIO(
        f"refs/heads/side {tip} refs/heads/side {base}\n"))
    assert cli.main(["merge-check", "--hook", "pre-push", "--no-run", "--root", str(repo)]) == 1
    assert name in capsys.readouterr().out


@pytest.mark.sr("SR-538")
@pytest.mark.main_guard
@pytest.mark.parametrize("command", ["git restore src/app.py",
                                     "python3 - <<'EOF'\nopen('src/app.py','w')\nEOF"])
def test_the_main_guard_covers_git_restore_and_a_python_heredoc(main: Path,
                                                                command: str) -> None:
    assert "iaso workcopy" in denied(decide(main, command))
