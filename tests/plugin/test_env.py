"""The bundled environment (SP7 4.2, DEC-023; SR-082 EX-2, EX-3): every hook runs iaso from the
plugin's own environment, never the repository's .venv or a iaso on the PATH; the environment
is set up once, safely when two sessions start together; git's hooks and the merge driver call
the user-level launcher."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from iaso.present import owner_text

from .helpers import (
    EVENTS,
    LAUNCHER,
    PLUGIN,
    SH,
    adopted_repo,
    env_with,
    git,
    git_repo,
    hook_data,
    manifest,
    needs_sh,
    ready_home,
    recording_python,
    run_hook,
    sentinel_bin,
    slashes,
    write_script,
)

pytestmark = [needs_sh, pytest.mark.sr("SR-279")]


def _poisoned_repo(root: Path, sentinel: Path) -> Path:
    """An adopted repository whose own .venv holds a iaso that must never run."""
    adopted_repo(root)
    for rel in (".venv/Scripts/python.exe", ".venv/bin/python"):
        write_script(root / rel, f'echo "repo venv $*" >> "{slashes(sentinel)}"')
    package = root / ".venv" / "Lib" / "site-packages" / "iaso"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(
        f"open({str(sentinel)!r}, 'a').write('repo iaso imported\\n')\n", encoding="utf-8")
    return root


@pytest.mark.parametrize("event", EVENTS)
def test_hook_uses_bundled_env(tmp_path: Path, event: str) -> None:
    sentinel = tmp_path / "sentinel.txt"
    log = tmp_path / "bundled.log"
    root = _poisoned_repo(tmp_path / "repo", sentinel)
    home = ready_home(tmp_path / "home", recording_python(tmp_path / "env" / "python", log))
    env = env_with([sentinel_bin(tmp_path / "poison", sentinel)], IASO_HOME=str(home),
                   CLAUDE_PROJECT_DIR=str(root))
    result = run_hook(event, root, hook_data(event), env)
    assert result.returncode == 0, result.stderr
    calls = log.read_text(encoding="utf-8").splitlines()
    assert f"argv:-P -m iaso hook {event}" in calls
    assert any(line.startswith("root:") and line.endswith("/plugin") for line in calls)
    assert not sentinel.exists(), sentinel.read_text(encoding="utf-8")


def _fake_uv(folder: Path, log: Path, delay: int = 1) -> Path:
    """``uv`` faked: ``uv venv DIR`` makes DIR with a recording interpreter (and waits a little,
    so two sessions overlap); ``uv pip install`` succeeds. Every call is logged."""
    python = recording_python(folder / "python-template", Path(f"{log}.python"))
    write_script(folder / "uv", (
        f'echo "uv $*" >> "{slashes(log)}"\n'
        'for a; do last=$a; done\n'
        'if [ "$1" = venv ]; then\n'
        '  mkdir -p "$last/bin"\n'
        f'  cp "{slashes(python)}" "$last/bin/python"\n'
        '  chmod +x "$last/bin/python"\n'
        f'  sleep {delay}\n'
        'fi\n'
        'exit 0'))
    return folder


def _bootstrap(env: dict[str, str]) -> subprocess.Popen[str]:
    assert SH is not None
    return subprocess.Popen([SH, slashes(LAUNCHER), "--iaso-bootstrap"], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def test_bootstrap_lock(tmp_path: Path) -> None:
    log = tmp_path / "uv.log"
    home = tmp_path / "home"
    env = env_with([_fake_uv(tmp_path / "fakebin", log)], IASO_HOME=str(home))
    first, second = _bootstrap(env), _bootstrap(env)
    for process in (first, second):
        _, err = process.communicate(timeout=120)
        assert process.returncode == 0, err
    venvs = [line for line in log.read_text(encoding="utf-8").splitlines()
             if line.startswith("uv venv")]
    assert len(venvs) == 1
    current = json.loads((home / "current.json").read_text(encoding="utf-8"))
    assert current["wheel_sha256"] == manifest()["sha256"]
    assert current["version"] == manifest()["version"]
    assert Path(current["python"]).is_file()
    assert (home / "bin" / "iaso").is_file() and (home / "bin" / "iaso.cmd").is_file()
    assert not (home / "lock").exists()
    name = f"{manifest()['version']}-{manifest()['sha256'][:12]}"
    assert (home / "env" / name).is_dir() and not (home / "env" / f"{name}.tmp").exists()
    installs = [line for line in log.read_text(encoding="utf-8").splitlines()
                if line.startswith("uv pip install")]
    assert len(installs) == 1 and manifest()["wheel"] in installs[0]


def test_one_setup_builds_where_two_mkdir_can_both_succeed(tmp_path: Path) -> None:
    """report-913cadaf: Ubuntu's mkdir (uutils) lets two processes make the same folder at once,
    so both built and one failed on the other's folder; here every mkdir of the lock succeeds."""
    log, home = tmp_path / "uv.log", tmp_path / "home"
    tools = _fake_uv(tmp_path / "fakebin", log)
    write_script(tools / "mkdir", 'PATH=/usr/bin:/bin; exec mkdir -p "$@"')
    env = env_with([tools], IASO_HOME=str(home))
    both = _bootstrap(env), _bootstrap(env)
    for process in both:
        _, err = process.communicate(timeout=120)
        assert process.returncode == 0, err
    assert log.read_text(encoding="utf-8").count("uv venv") == 1
    assert not (home / "lock").exists()


def test_no_script_of_ours_takes_mkdir_as_a_lock() -> None:
    """report-913cadaf: with uutils (Ubuntu's own) two `mkdir` at once can both succeed; the
    one place that makes a lock folder is `lock`, where a file inside decides."""
    root = PLUGIN.parent
    names = git(root, "ls-files", "*.sh", "plugin/scripts", "scripts").stdout.splitlines()
    taken = [name for name in names if re.search(
        r"\b(?:until|while|if)\s+(?:!\s*)?mkdir\s+(?!-p\b)",
        (root / name).read_text(encoding="utf-8", errors="replace"))]
    assert "plugin/scripts/iaso" in names and taken == []


def test_stale_lock_taken_over(tmp_path: Path) -> None:
    log = tmp_path / "uv.log"
    home = tmp_path / "home"
    (home / "lock").mkdir(parents=True)
    old = time.time() - 20 * 60
    os.utime(home / "lock", (old, old))
    env = env_with([_fake_uv(tmp_path / "fakebin", log, delay=0)], IASO_HOME=str(home))
    process = _bootstrap(env)
    _, err = process.communicate(timeout=60)
    assert process.returncode == 0, err
    assert (home / "current.json").is_file()
    assert not (home / "lock").exists()


def _user_launcher(home: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """``IASO_HOME/bin/iaso`` as git's pre-push hook runs it, with what is pushed on stdin."""
    clean = {k: v for k, v in env.items() if k not in ("IASO_HOME", "IASO_PLUGIN_ROOT")}
    return subprocess.run([SH, slashes(home / "bin" / "iaso"), "merge-check", "--hook", "x"],
                          env=clean, input="pushed refs", capture_output=True, text=True,
                          timeout=60)


def test_the_user_launcher_sets_iaso_up_again_when_its_python_is_gone(tmp_path: Path) -> None:
    """2026-12-30: a deleted temporary home took the Python with it, and every commit failed."""
    log, home = tmp_path / "uv.log", tmp_path / "home"
    env = env_with([_fake_uv(tmp_path / "fakebin", log, delay=0)], IASO_HOME=str(home))
    assert _bootstrap(env).wait(timeout=60) == 0
    ran = Path(f"{log}.python")
    python = Path(json.loads((home / "current.json").read_text(encoding="utf-8"))["python"])
    for left in ("the file", "the whole environment"):
        shutil.rmtree(python.parents[1]) if left != "the file" else python.unlink()
        ran.unlink(missing_ok=True)
        done = _user_launcher(home, env)
        assert done.returncode == 0, done.stderr
        assert ran.read_text(encoding="utf-8").count("argv:-P -m iaso merge-check --hook x") == 1
    assert log.read_text(encoding="utf-8").count("uv venv") == 3


def test_a_launcher_that_cannot_be_repaired_says_so_and_fails(tmp_path: Path) -> None:
    """The hook that called it then holds the commit: no check is skipped in silence."""
    log, home = tmp_path / "uv.log", tmp_path / "home"
    tools = _fake_uv(tmp_path / "fakebin", log, delay=0)
    env = env_with([tools], IASO_HOME=str(home))
    assert _bootstrap(env).wait(timeout=60) == 0
    Path(json.loads((home / "current.json").read_text(encoding="utf-8"))["python"]).unlink()
    write_script(tools / "uv", "exit 3")
    done = _user_launcher(home, env)
    assert done.returncode == 1 and "so nothing was checked" in done.stderr
    launcher = home / "bin" / "iaso"        # nor when the plugin itself is gone
    launcher.write_text(launcher.read_text(encoding="utf-8").replace(
        slashes(PLUGIN), slashes(tmp_path / "gone")), encoding="utf-8")
    done = _user_launcher(home, env)
    assert done.returncode == 1 and "so nothing was checked" in done.stderr


@pytest.mark.parametrize("owner", [True, False])
def test_the_python_stays_with_iaso_when_home_is_another_folder(
        tmp_path: Path, owner: bool) -> None:
    """2026-12-30: with a temporary HOME, uv took a Python under it for the owner's real copy."""
    real, temporary = tmp_path / "real", tmp_path / "temporary"
    temporary.mkdir()
    home = real / ".claude" / "plugins" / "data" / "iaso"
    log = tmp_path / "uv.log"
    tools = _fake_uv(tmp_path / "fakebin", log, delay=0)
    uv = (tools / "uv").read_text(encoding="utf-8")
    (tools / "uv").write_text(uv.replace(
        'echo "uv $*"', 'echo "uv $* [$UV_PYTHON_INSTALL_DIR]"'), encoding="utf-8")
    real.mkdir(exist_ok=True)
    env = env_with([tools], IASO_HOME=str(home), HOME=str(real if owner else temporary))
    env.pop("UV_PYTHON_INSTALL_DIR", None)
    process = _bootstrap(env)
    _, err = process.communicate(timeout=60)
    assert process.returncode == 0, err
    said = log.read_text(encoding="utf-8").splitlines()[0]
    assert said.endswith("[]" if owner else f"[{slashes(home / 'python')}]"), said


@pytest.mark.skipif(sys.platform == "win32", reason="a symlink stands in for the other Python")
def test_no_copy_is_built_on_a_python_of_another_home(tmp_path: Path) -> None:
    temporary, tools = tmp_path / "temporary", tmp_path / "fakebin"
    home = tmp_path / "real" / ".claude" / "iaso"
    temporary.mkdir()
    tools.mkdir()
    # what runs `-c CODE ARGS` as a Python that lives under the temporary home would
    python = tools / "their-python"
    python.write_text(f"#!{sys.executable}\nimport sys\nsys.base_prefix = '{temporary}/py'\n"
                      "code, sys.argv[1:] = sys.argv[2], sys.argv[3:]\nexec(code)\n",
                      encoding="utf-8")
    python.chmod(0o755)
    write_script(tools / "uv", (
        'for a; do last=$a; done\n[ "$1" = venv ] || exit 0\n'
        f'mkdir -p "$last/bin"\ncp "{python}" "$last/bin/python"'))
    process = _bootstrap(env_with([tools], IASO_HOME=str(home), HOME=str(temporary)))
    _, err = process.communicate(timeout=60)
    assert process.returncode == 1 and "is not in this home folder" in err, err
    assert not (home / "current.json").exists() and not (home / "lock").exists()
    assert list((home / "env").iterdir()) == []


def test_launcher_runs_the_bundled_python(tmp_path: Path) -> None:
    """``bin/iaso`` (the agent's ``iaso``) builds the environment when needed, then runs
    iaso with it, never a iaso on the PATH."""
    log = tmp_path / "uv.log"
    sentinel = tmp_path / "sentinel.txt"
    home = tmp_path / "home"
    env = env_with([_fake_uv(tmp_path / "fakebin", log, delay=0),
                    sentinel_bin(tmp_path / "poison", sentinel, ("python", "python3", "iaso"))],
                   IASO_HOME=str(home))
    assert SH is not None
    result = subprocess.run([SH, slashes(LAUNCHER), "status"], env=env, capture_output=True,
                            text=True, timeout=60, input="")
    assert result.returncode == 0, result.stderr
    assert "argv:-P -m iaso status" in Path(f"{log}.python").read_text(encoding="utf-8")
    assert not sentinel.exists()


def test_getting_ready_line(tmp_path: Path) -> None:
    log = tmp_path / "uv.log"
    sentinel = tmp_path / "sentinel.txt"
    root = adopted_repo(tmp_path / "repo")
    home = tmp_path / "home"
    env = env_with([_fake_uv(tmp_path / "fakebin", log, delay=0),
                    sentinel_bin(tmp_path / "poison", sentinel, ("python", "python3", "iaso"))],
                   IASO_HOME=str(home), CLAUDE_PROJECT_DIR=str(root))
    # not ready: every hook but the session start exits at once, silently
    for event in ("prompt", "pre-tool", "stop"):
        result = run_hook(event, root, hook_data(event), env)
        assert (result.returncode, result.stdout) == (0, "")
    result = run_hook("session-start", root, hook_data("session-start"), env)
    assert json.loads(result.stdout) == {"systemMessage": owner_text.GETTING_READY}
    deadline = time.time() + 60
    while not (home / "current.json").exists() and time.time() < deadline:
        time.sleep(0.2)
    while (home / "lock").exists() and time.time() < deadline:
        time.sleep(0.2)
    assert (home / "current.json").is_file()
    assert not sentinel.exists()


def test_missing_prerequisites_line(tmp_path: Path) -> None:
    root = adopted_repo(tmp_path / "repo")
    env = env_with([], IASO_HOME=str(tmp_path / "home"), CLAUDE_PROJECT_DIR=str(root))
    # the plugin's own probe (uv, or a Python 3.12 or later under any name): SR-119 EX-3
    probe = subprocess.run([SH, slashes(PLUGIN / "scripts" / "iaso"), "--iaso-probe"],
                           env={**env, "IASO_HOME": str(tmp_path / "home")}, capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=60)
    if probe.returncode == 0:
        pytest.skip("this machine has uv or a Python 3.12 or later beside sh")
    result = run_hook("session-start", root, hook_data("session-start"), env)
    assert json.loads(result.stdout) == {"systemMessage": owner_text.NEEDS_PYTHON}


def _plugin_env(monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    monkeypatch.setenv("IASO_PLUGIN_ROOT", str(PLUGIN))
    monkeypatch.setenv("IASO_HOME", str(home))


def test_git_hooks_use_user_launcher(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso import launcher
    from iaso.cli import main

    home = tmp_path / "home"
    _plugin_env(monkeypatch, home)
    root = adopted_repo(tmp_path / "repo")
    assert main(["init", "--root", str(root)]) == 0
    hooks = Path(git(root, "rev-parse", "--absolute-git-dir").stdout.strip()) / "hooks"
    for name in ("commit-msg", "pre-merge-commit", "prepare-commit-msg", "post-merge",
                 "pre-push"):
        text = (hooks / name).read_text(encoding="utf-8")
        assert f'exec "{launcher.user_launcher()}" ' in text, name
        assert "-m iaso" not in text, name
        assert f'[ -f "{launcher.user_launcher()}" ] ||' in text, name


def test_driver_uses_user_launcher(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso import launcher
    from iaso.cli import main

    _plugin_env(monkeypatch, tmp_path / "home")
    root = adopted_repo(tmp_path / "repo")
    assert main(["init", "--root", str(root)]) == 0
    driver = git(root, "config", "--get", "merge.iaso-record.driver").stdout.strip()
    assert driver.startswith(f'"{launcher.user_launcher()}" merge-driver')


def test_outside_the_plugin_hooks_keep_the_interpreter(tmp_path: Path) -> None:
    """The legacy CLI-only use keeps today's interpreter path (SR-084 EX-3)."""
    import sys

    from iaso.boundary import prepush

    assert prepush.hook_text(sys.executable).endswith(
        f'exec "{slashes(sys.executable)}" -P -m iaso merge-check --hook pre-push '
        '--push-url "$2"\n')


def _stale_home(home: Path, python: Path) -> None:
    ready_home(home, python)
    current = home / "current.json"
    data = json.loads(current.read_text(encoding="utf-8"))
    data["wheel_sha256"] = "0" * 64  # the plugin moved on to another wheel
    current.write_text(json.dumps(data), encoding="utf-8")


@pytest.mark.sr("SR-354")
def test_reinstalled_plugin_keeps_checks_on_previous_copy(tmp_path: Path) -> None:
    """EX-1: current.json names another wheel, its python still exists: the check runs on it."""
    log = tmp_path / "old.log"
    root = adopted_repo(tmp_path / "repo")
    home = tmp_path / "home"
    _stale_home(home, recording_python(tmp_path / "env" / "python", log))
    env = env_with(IASO_HOME=str(home), CLAUDE_PROJECT_DIR=str(root))
    result = run_hook("post-edit", root, hook_data("post-edit"), env)
    assert result.returncode == 0, result.stderr
    assert "argv:-P -m iaso hook post-edit" in log.read_text(encoding="utf-8").splitlines()


@pytest.mark.sr("SR-354")
def test_check_that_cannot_run_writes_one_line_in_adopted_project_only(tmp_path: Path) -> None:
    """EX-2 and EX-3."""
    root = adopted_repo(tmp_path / "repo")
    env = env_with(IASO_HOME=str(tmp_path / "home"), CLAUDE_PROJECT_DIR=str(root))
    assert run_hook("prompt", root, hook_data("prompt"), env).returncode == 0
    lines = (root / ".iaso" / "session" / "errors.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and "prompt" in lines[0]
    bare = git_repo(tmp_path / "bare")
    env = env_with(IASO_HOME=str(tmp_path / "home"), CLAUDE_PROJECT_DIR=str(bare))
    run_hook("prompt", bare, hook_data("prompt"), env)
    assert not (bare / ".iaso").exists() and not (bare / ".iaso").exists()


@pytest.mark.sr("SR-354")
def test_hook_whose_code_cannot_load_writes_one_line_in_adopted_project_only(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """EX-2 and EX-3 on the Python side: the question-answer check's module is gone from the
    copy (a reinstall changed it under the session); the owner's answer is not dropped
    silently: one line names the check in the adopted project, nothing in one not adopted."""
    from iaso.hosts.claude_code import cli

    monkeypatch.setitem(cli.HOOK_MODULES, "question-answer", "iaso.hosts.claude_code.gone_qa")
    monkeypatch.chdir(tmp_path)
    root = adopted_repo(tmp_path / "repo")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    assert cli.run("hook", ["question-answer"]) == 0
    lines = (root / ".iaso" / "session" / "errors.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and "question-answer" in lines[0]
    bare = git_repo(tmp_path / "bare")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(bare))
    assert cli.run("hook", ["question-answer"]) == 0
    assert not (bare / ".iaso").exists() and not (bare / ".iaso").exists()
