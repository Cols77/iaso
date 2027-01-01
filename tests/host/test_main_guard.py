"""SR-384: in an adopted repository's main checkout the pre-tool hook refuses an agent's writes
(edit tools, writing shell commands, git commit outside a merge, iaso's record writers) and
tells it to work on a branch in a worktree; worktrees, reads, ignored files and paths outside
the repository stay open, and the end-of-turn hook holds no stale link there."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from conftest import git
from host.test_stop_stale import (  # noqa: F401 - fixtures
    CHANGED,
    _block,
    edit,
    judge_reachable_tests_fail,
    project,
    run_stop,
    start_turn,
)

from iaso.hosts.claude_code import pretool

pytestmark = [pytest.mark.sr("SR-384"), pytest.mark.main_guard]


@pytest.fixture
def main(repo: Path) -> Path:
    (repo / ".gitignore").write_text("scratch/\n.iaso/wt/\n", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "app")
    return repo


@pytest.fixture
def worktree(main: Path, tmp_path: Path) -> Path:
    path = tmp_path / "wt"
    git(main, "worktree", "add", "-q", "-b", "feature", str(path))
    return path


def call(cwd: Path, tool: str, **tool_input: str) -> dict:
    root = cwd
    return pretool.decide(root, "s1", tool, tool_input, {"cwd": str(cwd)})


def bash(root: Path, command: str, cwd: Path | None = None) -> dict:
    return pretool.decide(root, "s1", "Bash", {"command": command},
                          {"cwd": str(cwd or root)})


def refused(answer: dict) -> bool:
    out = answer.get("hookSpecificOutput", {})
    return out.get("permissionDecision") == "deny" and "worktree" in out["permissionDecisionReason"]


def test_ex1_an_edit_tool_in_mains_checkout_is_refused_naming_a_worktree(main: Path) -> None:
    edit_call = {"file_path": str(main / "src" / "app.py"), "old_string": "1", "new_string": "2"}
    assert refused(pretool.decide(main, "s1", "Edit", edit_call, {"cwd": str(main)}))
    rel = {"file_path": "src/new.py", "content": "y\n"}
    assert refused(pretool.decide(main, "s1", "Write", rel, {"cwd": str(main)}))


def test_the_refusal_tells_the_agent_to_announce_commit_and_offer_the_merge(main: Path) -> None:
    """report-bc8932e2: the refusal is all the agent hears, so it names the duties: tell the
    user where the work is, one branch per request, commit there, offer the merge."""
    answer = pretool.decide(main, "s1", "Write", {"file_path": "notes/a.md", "content": "y\n"},
                            {"cwd": str(main)})
    assert refused(answer)
    assert set(answer) == {"hookSpecificOutput"}    # no line of its own for the owner (SR-373)
    reason = answer["hookSpecificOutput"]["permissionDecisionReason"]
    assert "tell the user" in reason and "not in main yet" in reason
    assert "folder and branch" in reason
    assert "one branch per request" in reason and "already made for this request" in reason
    assert "Commit the work there" in reason
    assert "offer to merge it into main" in reason


def test_ex2_a_command_that_changes_into_a_worktree_goes_ahead(main: Path,
                                                               worktree: Path) -> None:
    command = f"cd {worktree} && echo y > src/app.py && git add -A && git commit -qm x"
    assert bash(main, command) == {}
    edit_call = {"file_path": str(worktree / "src" / "app.py"), "old_string": "1",
                 "new_string": "2"}
    assert pretool.decide(main, "s1", "Edit", edit_call, {"cwd": str(main)}) == {}
    assert pretool.decide(worktree, "s1", "Edit", edit_call, {"cwd": str(worktree)}) == {}


def test_ex2_a_commit_in_a_worktree_is_not_refused(main: Path, worktree: Path) -> None:
    assert bash(worktree, "git commit -qm x") == {}
    assert bash(main, f"cd {worktree} && git commit -qm x") == {}


def test_ex3_a_redirect_git_add_or_iaso_capture_is_refused(main: Path) -> None:
    assert refused(bash(main, "echo y > src/app.py"))
    assert refused(bash(main, "echo y >> src/app.py"))
    assert refused(bash(main, "printf y | tee src/app.py"))
    assert refused(bash(main, "git add -A"))
    assert refused(bash(main, "uv run --no-sync iaso capture --stdin"))
    assert refused(bash(main, "iaso link SR-001 implemented_by src/app.py"))
    assert refused(bash(main, "sed -i s/1/2/ src/app.py"))
    assert refused(bash(main, "rm src/app.py"))
    assert refused(bash(main, "touch src/new.py"))
    assert refused(bash(main, "cd src && mkdir pkg"))


def test_ex4_git_commit_is_refused_unless_a_merge_is_in_progress(main: Path) -> None:
    assert refused(bash(main, "git commit -m x"))
    git(main, "checkout", "-q", "-b", "side")
    (main / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    git(main, "commit", "-qam", "side")
    git(main, "checkout", "-q", "main")
    git(main, "merge", "--no-commit", "--no-ff", "side")
    assert bash(main, "git commit -m merged") == {}
    git(main, "merge", "--abort")
    assert refused(bash(main, "git commit -m x"))


def test_a_branch_switch_in_mains_checkout_is_refused(main: Path) -> None:
    """report-592b94e3: `git checkout -b` in main's checkout ended the guard (it covers the
    default branch only) and every later edit went through; leaving the default branch there is
    refused like any other write, a file restore or staying on main is not."""
    git(main, "branch", "-q", "side")
    git(main, "tag", "v1")
    for command in ("git checkout -b fix-seven-issues", "git checkout -B x", "git switch -c x",
                    "git switch --create x", "git checkout --detach", "git checkout side",
                    "git switch side", "cd src && git checkout side", "git switch -",
                    "git checkout -", "git checkout HEAD~0^{commit}", "git checkout v1",
                    "git checkout -t side", "git checkout --track=direct side"):
        assert refused(bash(main, command)), command
    for command in ("git checkout -- src/app.py", "git checkout src/app.py",
                    "git checkout HEAD -- src/app.py", "git checkout HEAD src/app.py",
                    "git checkout HEAD", "git checkout main", "git switch main"):
        assert bash(main, command) == {}, command


def test_ex5_reads_tests_merges_and_scratch_files_go_ahead(main: Path, tmp_path: Path) -> None:
    (main / "scratch").mkdir()
    for command in ("cat src/app.py", "git status", "git log -1", "git diff",
                    "uv run --no-sync iaso status", "uv run --no-sync iaso tests run",
                    "git merge feature", "git merge --abort", "git checkout -- src/app.py",
                    "git worktree list", "git branch -a", "grep -n x src/app.py 2>/dev/null",
                    "rm -rf scratch/x", f"echo y > {tmp_path.as_posix()}/out.txt",
                    "echo y > scratch/out.txt", "echo y > /dev/null 2>&1", "mkdir -p /tmp/zz-sr384",
                    "iaso show SR-001"):
        assert bash(main, command) == {}, command
    edit_call = {"file_path": str(main / "scratch" / "a.txt"), "content": "y"}
    assert call(main, "Write", **edit_call) == {}
    outside = {"file_path": str(tmp_path / "elsewhere.txt"), "content": "y"}
    assert call(main, "Write", **outside) == {}
    nested = main / ".iaso" / "wt" / "x"
    nested.mkdir(parents=True)
    git(main, "worktree", "add", "-q", "-b", "nested", str(nested))
    inside = {"file_path": str(nested / "src" / "app.py"), "content": "y"}
    assert call(main, "Write", **inside) == {}


def test_a_redirect_to_tmp_is_allowed(main: Path) -> None:
    assert bash(main, "echo y > /tmp/sr384-scratch.txt") == {}


def test_record_command_help_goes_ahead_in_mains_checkout(main: Path) -> None:
    assert bash(main, "cat src/app.py; iaso decide --help; iaso proof --help") == {}
    assert bash(main, "uv run --no-sync iaso capture -h") == {}
    assert refused(bash(main, "iaso decide --help > src/app.py"))
    assert refused(bash(main, "iaso proof --plan=--help"))
    assert refused(bash(main, "iaso capture --stdin; iaso proof --help"))


def test_ex6_guard_main_false_turns_the_guard_off(main: Path) -> None:
    config = main / ".iaso" / "config.yaml"
    config.write_text(config.read_text(encoding="utf-8") + "\nmerge:\n  guard_main: false\n",
                      encoding="utf-8")
    edit_call = {"file_path": str(main / "src" / "app.py"), "old_string": "1", "new_string": "2"}
    assert pretool.decide(main, "s1", "Edit", edit_call, {"cwd": str(main)}) == {}
    assert bash(main, "git add -A") == {}


def test_ex7_the_owner_by_hand_never_meets_the_guard(main: Path) -> None:
    """The owner's terminal runs no hook, and iaso installs no git hook for this guard."""
    (main / "src" / "app.py").write_text("x = 3\n", encoding="utf-8")
    git(main, "commit", "-qam", "owner edit")
    hooks = subprocess.run(["git", "-C", str(main), "rev-parse", "--git-path", "hooks"],
                           capture_output=True, text=True, check=True).stdout.strip()
    assert not any("guard_main" in p.read_text(encoding="utf-8", errors="ignore")
                   for p in (main / hooks).glob("*") if p.is_file())


def test_the_guard_never_fails_a_call(main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso import main_guard

    def boom(*args: object) -> None:
        raise RuntimeError("x")

    monkeypatch.setattr(main_guard, "main_checkout", boom)
    assert bash(main, "git add -A") == {}


def test_ex8_the_stop_hook_does_not_hold_for_a_stale_link_in_mains_checkout(
        project: Path, hook_input) -> None:  # noqa: F811
    start_turn(project)
    edit(project, "src/calc.py", CHANGED)
    assert _block(run_stop(project, hook_input)) is None
    git(project, "checkout", "-q", "-b", "side")   # control: on a branch the hold applies
    start_turn(project, turn_id="turn-2")
    edit(project, "src/calc.py", "def add(a, b):\n    return a + b + 0\n")
    assert _block(run_stop(project, hook_input)) is not None


def test_a_session_in_a_worktree_cannot_write_into_mains_checkout(repo: Path,
                                                                  tmp_path: Path) -> None:
    """The file's checkout decides, not where the session sits."""
    from conftest import git

    from iaso import main_guard

    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "work", str(wt))
    (wt / ".iaso").mkdir(exist_ok=True)
    data = {"cwd": str(wt)}
    assert main_guard.refusal(wt, "Write", {"file_path": str(repo / "app.py")}, data)
    assert not main_guard.refusal(wt, "Write", {"file_path": str(wt / "app.py")}, data)
    assert not main_guard.refusal(repo, "Write", {"file_path": str(wt / "app.py")},
                                  {"cwd": str(repo)})


def test_iaso_write_command_asking_for_help_is_not_refused(main: Path) -> None:
    assert not refused(bash(main, "uv run --no-sync iaso capture --help"))
    assert not refused(bash(main, "iaso decide -h"))
    assert refused(bash(main, "iaso capture --stdin"))


def test_untracked_iaso_dir_leaves_records_open_in_mains_checkout(main: Path) -> None:
    git(main, "rm", "-r", "-q", "--cached", "--ignore-unmatch", ".iaso")
    git(main, "commit", "-q", "--allow-empty", "-m", "untrack")
    assert bash(main, "iaso capture x") == {}
    edit_call = {"file_path": str(main / ".iaso" / "n.md"), "content": "y\n"}
    assert pretool.decide(main, "s1", "Write", edit_call, {"cwd": str(main)}) == {}
    assert refused(bash(main, "echo x > src/app.py"))        # code edits stay refused
    code_call = {"file_path": str(main / "src" / "app.py"), "content": "y\n"}
    assert refused(pretool.decide(main, "s1", "Write", code_call, {"cwd": str(main)}))


def test_a_command_that_only_reads_brings_no_hint(main: Path) -> None:
    """Where the guard blocks, inline code stays refused unless it is sure to only read."""
    from iaso import levels

    reads = "python3 - <<'E'\nprint(open('src/app.py').read())\nE"
    assert refused(bash(main, reads))
    assert not refused(bash(main, "iaso repin --all-stale --dry-run"))
    path = levels.machine_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("guard.main: warn\n", encoding="utf-8")
    assert bash(main, reads) == {} and "warn" not in levels.counts(main)["guard.main"]
    # a write word beside the code, or in a folder's name, is no write
    near = ("python3 - <<'E'\nimport glob\nprint(glob.glob('src/*'))\nE\n"
            "grep -rn 'def _write' ../rewrite-x")
    assert bash(main, near) == {} and "warn" not in levels.counts(main)["guard.main"]
    for code in ("open('src/app.py', 'w')", "Path('a').write_text('')", "os.remove('a')"):
        bash(main, f"python3 -c \"{code}\"")
    for mixed in ("cat src/app.py; rm src/app.py", "echo $(cat src/app.py) > src/app.py",
                  reads + "\ntouch src/b.py", "git log -1; git commit -m x",
                  "ls; python3 - <<'E'\nprint(1)\nopen('src/app.py', 'w')\nE"):
        bash(main, mixed)
    assert levels.counts(main)["guard.main"]["warn"] == 8


@pytest.mark.parametrize("code", [
    'import json,sys; print(json.loads(sys.stdin.read())["result"]["finding"])',
    'print(open("src/app.py").read().replace("a", "b"))',
    'import json, re\nfrom collections import Counter\n'
    'with open("a.json", encoding="utf-8") as f:\n'
    '    print(Counter(re.findall("x", json.load(f)["written"])))',
])
def test_ex5_inline_python_that_only_reads_goes_ahead_where_the_guard_blocks(
        main: Path, code: str) -> None:
    """2026-12-30: the first command was refused as an edit in a benchmark session."""
    assert bash(main, f"sed -n 4p /tmp/journal.jsonl | python3 -c '{code}'") == {}
    assert refused(bash(main, f"python3 -c '{code}' > src/app.py"))
    assert refused(bash(main, f"python3 -c '{code}' && sed -i s/1/2/ src/app.py"))


@pytest.mark.parametrize("code", [
    'open("src/app.py", "w").write("x")', 'open("src/app.py", mode="a")', 'm = "w"; open("a", m)',
    'o = open; o("a", "w")', 'open(*["a", "w"])', 'open("a", **{"mode": "w"})',
    'import os; os.remove("src/app.py")', 'import json, pathlib', 'from os import remove',
    'import json; json.codecs.open("a", "w")', 'import json; j = json; j.codecs.open("a", "w")',
    'from json import codecs', 'import sys; sys.modules["os"].remove("a")', 'exec("x")',
    '__import__("os").remove("a")', 'getattr(1, "x")', '().__class__', 'print("$X")', "x = = 1",
    '(x for x in []).gi_frame.f_builtins["open"]("a", "w")', "",
    'type(open("a").buffer.raw)("b", "w")',
])
def test_inline_python_that_may_write_stays_refused(main: Path, code: str) -> None:
    assert refused(bash(main, f"python3 -c '{code}'"))
