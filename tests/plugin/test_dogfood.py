"""SR-315: in iaso's own repository (or one of its worktrees) the plugin's hooks run that
checkout's code; elsewhere they run the plugin's packaged copy."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.plugin.helpers import (
    env_with,
    hook_data,
    needs_sh,
    ready_home,
    recording_python,
    run_hook,
    slashes,
    write_script,
)

pytestmark = [needs_sh, pytest.mark.sr("SR-315")]


def iaso_checkout(root: Path) -> Path:
    """A folder shaped like iaso's own repository: records, iaso's source and the plugin."""
    (root / ".iaso").mkdir(parents=True)
    (root / ".iaso" / "config.yaml").write_text("{}\n", encoding="utf-8")
    (root / "src" / "iaso").mkdir(parents=True)
    (root / "src" / "iaso" / "__main__.py").write_text("", encoding="utf-8")
    (root / "plugin" / ".claude-plugin").mkdir(parents=True)
    (root / "plugin" / ".claude-plugin" / "plugin.json").write_text("{}", encoding="utf-8")
    return root


def checkout_python(venv: Path, log: Path) -> Path:
    """The checkout's own interpreter, faked: records its arguments and PYTHONPATH."""
    return write_script(venv / "bin" / "python", (
        f'printf "argv:%s\\n" "$*" >> "{slashes(log)}"\n'
        f'printf "pythonpath:%s\\n" "$PYTHONPATH" >> "{slashes(log)}"\n'
        "cat > /dev/null\n"))


def named(home: Path, checkout: Path) -> Path:
    """This machine's settings name ``checkout`` as iaso's own."""
    (home / "config.yaml").parent.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(f"understand:\n  iaso_source: {slashes(checkout)}\n",
                                      encoding="utf-8")
    return home


def bundled(tmp_path: Path) -> tuple[dict[str, str], Path]:
    log = tmp_path / "bundled.log"
    python = recording_python(tmp_path / "env" / "python", log)
    home = named(ready_home(tmp_path / "home", python), tmp_path / "iaso")
    return env_with(IASO_HOME=slashes(home)), log


def work_copy(main: Path, root: Path, listed: bool = True) -> Path:
    """``root`` points at ``main``'s git folder, and is ``listed`` there as git lists one."""
    tree, entry = iaso_checkout(root), main / ".git" / "worktrees" / "wt"
    entry.mkdir(parents=True)
    (tree / ".git").write_text(f"gitdir: {slashes(entry)}\n", encoding="utf-8")
    if listed:
        (entry / "gitdir").write_text(f"{slashes(tree / '.git')}\n", encoding="utf-8")
    return tree


def test_ex3_own_checkout_runs_its_own_code(tmp_path: Path) -> None:
    root = iaso_checkout(tmp_path / "iaso")
    log = tmp_path / "checkout.log"
    checkout_python(root / ".venv", log)
    env, bundled_log = bundled(tmp_path)
    env["CLAUDE_PROJECT_DIR"] = slashes(root)
    run_hook("prompt", root, hook_data("prompt"), env)
    text = log.read_text(encoding="utf-8")
    assert "argv:-P -m iaso hook prompt" in text
    assert f"pythonpath:{slashes(root / 'src')}" in text
    assert not bundled_log.exists()


def test_ex4_worktree_runs_the_worktrees_code(tmp_path: Path) -> None:
    main = iaso_checkout(tmp_path / "iaso")
    log = tmp_path / "checkout.log"
    checkout_python(main / ".venv", log)
    tree = work_copy(main, tmp_path / "wt")
    env, bundled_log = bundled(tmp_path)
    env["CLAUDE_PROJECT_DIR"] = slashes(tree)
    run_hook("stop", tree, hook_data("stop"), env)
    text = log.read_text(encoding="utf-8")
    assert "argv:-P -m iaso hook stop" in text
    assert f"pythonpath:{slashes(tree / 'src')}" in text
    assert not bundled_log.exists()


def test_ex5_another_project_runs_the_packaged_copy(tmp_path: Path) -> None:
    root = tmp_path / "app"
    (root / ".iaso").mkdir(parents=True)
    (root / ".iaso" / "config.yaml").write_text("{}\n", encoding="utf-8")
    log = tmp_path / "checkout.log"
    checkout_python(root / ".venv", log)
    env, bundled_log = bundled(tmp_path)
    env["CLAUDE_PROJECT_DIR"] = slashes(root)
    run_hook("prompt", root, hook_data("prompt"), env)
    assert "argv:-P -m iaso hook prompt" in bundled_log.read_text(encoding="utf-8")
    assert not log.exists()


@pytest.mark.parametrize("shape", ["a folder", "a clone", "points at iaso's git folder",
                                   "leads back to itself"])
def test_ex5_a_project_that_looks_like_iaso_never_has_its_own_code_run(tmp_path: Path,
                                                                     shape: str) -> None:
    """Every file iaso's repository is known by can be in any project, its .git too."""
    main = iaso_checkout(tmp_path / "iaso")
    root = tmp_path / "lookalike"
    if shape == "points at iaso's git folder":
        work_copy(main, root, listed=False)
    elif shape == "leads back to itself":
        (main / ".git" / "worktrees").mkdir(parents=True)
        (iaso_checkout(root) / "gitdir").write_text(f"{slashes(root / '.git')}\n", encoding="utf-8")
        back = f"{slashes(main)}/.git/worktrees/../../../lookalike"
        (root / ".git").write_text(f"gitdir: {back}\n", encoding="utf-8")
    else:
        iaso_checkout(root)
        if shape == "a clone":
            (root / ".git").mkdir()
    log = tmp_path / "checkout.log"
    for venv in (root / ".venv", main / ".venv"):
        checkout_python(venv, log)
    env, bundled_log = bundled(tmp_path)
    env["CLAUDE_PROJECT_DIR"] = slashes(root)
    for event in ("session-start", "prompt", "pre-tool", "stop"):
        out = run_hook(event, root, hook_data(event), env).stdout
        assert "packaged copy" not in out       # it is another project: nothing to explain
    assert "argv:-P -m iaso hook prompt" in bundled_log.read_text(encoding="utf-8")
    assert not log.exists()


def test_ex3_the_plugin_loaded_from_the_checkout_needs_no_setting(tmp_path: Path) -> None:
    import shutil

    from tests.plugin.helpers import PLUGIN

    root = iaso_checkout(tmp_path / "iaso")
    shutil.copytree(PLUGIN / "scripts", root / "plugin" / "scripts")
    log = tmp_path / "checkout.log"
    checkout_python(root / ".venv", log)
    env, bundled_log = bundled(tmp_path)
    (tmp_path / "home" / "config.yaml").unlink()
    env["CLAUDE_PROJECT_DIR"] = slashes(root)
    run_hook("prompt", root, hook_data("prompt"), env,
             hook=root / "plugin" / "scripts" / "iaso-hook")
    assert "argv:-P -m iaso hook prompt" in log.read_text(encoding="utf-8")
    assert not bundled_log.exists()


@pytest.mark.parametrize("event", ["session-start", "prompt"])
def test_ex6_checkout_without_an_environment_falls_back_and_says_so(tmp_path: Path,
                                                                     event: str) -> None:
    root = iaso_checkout(tmp_path / "iaso")
    env, bundled_log = bundled(tmp_path)
    env["CLAUDE_PROJECT_DIR"] = slashes(root)
    result = run_hook(event, root, hook_data(event), env)
    assert f"argv:-P -m iaso hook {event}" in bundled_log.read_text(encoding="utf-8")
    assert "packaged copy" in result.stdout


def test_ex6_checkout_that_cannot_start_falls_back_and_says_so(tmp_path: Path) -> None:
    root = iaso_checkout(tmp_path / "iaso")
    write_script(root / ".venv" / "bin" / "python",
                 'echo "partial" ; echo "ImportError" >&2 ; cat > /dev/null ; exit 1')
    env, bundled_log = bundled(tmp_path)
    env["CLAUDE_PROJECT_DIR"] = slashes(root)
    result = run_hook("prompt", root, hook_data("prompt"), env)
    assert result.returncode == 0
    assert "argv:-P -m iaso hook prompt" in bundled_log.read_text(encoding="utf-8")
    assert "packaged copy" in result.stdout
    assert "partial" not in result.stdout


def broken_checkout(tmp_path: Path) -> Path:
    root = iaso_checkout(tmp_path / "iaso")
    write_script(root / ".venv" / "bin" / "python", "cat > /dev/null ; exit 1")
    return root


def printing_bundled(tmp_path: Path, output: str) -> dict[str, str]:
    """A packaged copy that prints ``output``."""
    python = write_script(tmp_path / "env" / "python",
                          f"cat > /dev/null\nprintf '%s\\n' '{output}'")
    home = named(ready_home(tmp_path / "home", python), tmp_path / "iaso")
    return env_with(IASO_HOME=slashes(home))


def test_ex6_the_notice_joins_the_packaged_copys_text(tmp_path: Path) -> None:
    root = broken_checkout(tmp_path)
    env = printing_bundled(tmp_path, "iaso: two records waiting")
    env["CLAUDE_PROJECT_DIR"] = slashes(root)
    out = run_hook("prompt", root, hook_data("prompt"), env).stdout
    assert "iaso: two records waiting" in out and "packaged copy" in out


def test_ex6_the_notice_joins_the_packaged_copys_json(tmp_path: Path) -> None:
    import json

    root = broken_checkout(tmp_path)
    env = printing_bundled(tmp_path, json.dumps({"hookSpecificOutput": {
        "hookEventName": "UserPromptSubmit", "additionalContext": "iaso: SR-1 changed"}}))
    env["CLAUDE_PROJECT_DIR"] = slashes(root)
    out = json.loads(run_hook("prompt", root, hook_data("prompt"), env).stdout)
    context = out["hookSpecificOutput"]["additionalContext"]
    assert "packaged copy" in context and "iaso: SR-1 changed" in context


def test_ex6_the_notice_joins_a_json_answer_without_context(tmp_path: Path) -> None:
    import json

    root = broken_checkout(tmp_path)
    env = printing_bundled(tmp_path, json.dumps({"decision": "block", "reason": "stale"}))
    env["CLAUDE_PROJECT_DIR"] = slashes(root)
    out = json.loads(run_hook("stop", root, hook_data("stop"), env).stdout)
    assert out["decision"] == "block" and "packaged copy" in out["systemMessage"]


def test_ex6_no_packaged_copy_either_still_says_so(tmp_path: Path) -> None:
    root = broken_checkout(tmp_path)
    env = env_with(IASO_HOME=slashes(named(tmp_path / "empty-home", root)))
    env["CLAUDE_PROJECT_DIR"] = slashes(root)
    out = run_hook("prompt", root, hook_data("prompt"), env).stdout
    assert "failed to start" in out and "not ready" in out
