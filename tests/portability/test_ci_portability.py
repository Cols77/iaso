"""SR-555: the root causes behind the Windows and macOS CI failures, shown on Linux by
simulating the platform fact each one depends on."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.sr("SR-555")


def test_fake_command_helper_writes_a_runnable_command(tmp_path: Path) -> None:
    """EX-1: one shared helper writes a fake claude/codex/hermes command that runs on the
    platform (a .cmd running sys.executable on Windows, a shebang script elsewhere)."""
    from fakecommand import write_command

    path = write_command(tmp_path, "claude", "import sys\nprint('fake', *sys.argv[1:])\n")
    assert path.parent == tmp_path and path.stem == "claude"
    out = subprocess.run([str(path), "a", "b"], capture_output=True, text=True, check=True)
    assert out.stdout.split() == ["fake", "a", "b"]


def test_hermes_key_file_is_written_without_fchmod(tmp_path: Path, monkeypatch) -> None:
    """EX-2: os.fchmod does not exist on Windows; the key file is still written, owner-only
    where modes exist."""
    from iaso.hosts.hermes import models

    monkeypatch.delattr(os, "fchmod", raising=False)
    assert models.write_key(tmp_path, "k-1") == "changed"
    assert "k-1" in (tmp_path / ".env").read_text("utf-8")
    if sys.platform != "win32":     # Windows files have no owner-only mode: S_IMODE is always 0o666
        assert stat.S_IMODE((tmp_path / ".env").stat().st_mode) == 0o600


def test_old_run_folders_with_read_only_parts_are_removed(tmp_path: Path) -> None:
    """EX-2: Windows leaves read-only git pack files behind; the removal clears the flag and
    retries (shown here with a read-only folder)."""
    from iaso.evaluate import run

    series = "-task-model"
    old = [tmp_path / f"20261201T00000{n}Z-ab{series}" for n in range(run.KEEP_RUNS + 2)]
    for d in old:
        (d / "pack").mkdir(parents=True)
        (d / "pack" / "f").write_text("x", "utf-8")
        (d / "pack").chmod(0o500)
    try:
        run._prune_runs(tmp_path, f"20261212T000000Z-ab{series}")
        assert [d for d in old if d.exists()] == old[-(run.KEEP_RUNS - 1):] if run.KEEP_RUNS > 1 \
            else not any(d.exists() for d in old)
    finally:
        for d in old:
            if (d / "pack").exists():
                (d / "pack").chmod(0o700)


def test_macos_names_in_a_command_line_keep_a_folder(tmp_path: Path, monkeypatch) -> None:
    """EX-1 (macOS): no /proc, so ps lists the command lines; a folder a live process names
    stays even when lsof lists no working directory in it."""
    from iaso.boundary import landing

    here = tmp_path.resolve() / "iaso-pytest-x"
    monkeypatch.setattr(sys, "platform", "darwin")

    def run(argv, *a, **k):
        if argv[0] == "lsof":
            return SimpleNamespace(stdout="p1\nfcwd\nn/\n")
        if argv[0] == "ps":
            return SimpleNamespace(stdout=f"python x --basetemp={here}\n")
        return SimpleNamespace(stdout="")

    monkeypatch.setattr(subprocess, "run", run)
    assert landing._in_use(here)
    assert not landing._in_use(tmp_path.resolve() / "iaso-pytest-other")


def test_claude_login_helper_is_quoted_for_the_platform_shell(monkeypatch) -> None:
    """EX-2: on Windows the apiKeyHelper command is joined as cmd reads it, not as POSIX sh."""
    from iaso.hosts import claude_code
    from iaso.judgment import decider

    monkeypatch.setattr(decider, "_env_file_key", lambda *a, **k: "tok")
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "executable", r"C:\Program Files\Python\python.exe")
    import json
    args = claude_code.login_args({})
    helper = json.loads(args[1])["apiKeyHelper"]
    assert helper.startswith('"C:\\Program Files\\Python\\python.exe"'), helper


def test_guard_keeps_the_backslashes_of_a_drive_path() -> None:
    """EX-2: a Windows path in a command is one word with its backslashes."""
    from iaso import guard

    assert guard._words(r"echo y > C:\Users\me\out.txt")[-1] == r"C:\Users\me\out.txt"


def test_a_copy_a_process_works_in_is_seen_on_every_platform(tmp_path: Path, monkeypatch) -> None:
    """EX-1: the work-copy clean-up read only Linux's /proc, so on macOS it removed a copy a
    process was working in."""
    from iaso.boundary import landing

    here = tmp_path.resolve() / "copy"
    (here / "sub").mkdir(parents=True)
    for where in (here, here / "sub"):
        child = subprocess.Popen([sys.executable, "-c", "print('up', flush=True); input()"],
                                 cwd=where, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            child.stdout.readline()     # on Windows a process opens its folder as it starts up
            assert landing.works_in(here)
        finally:
            child.communicate(b"\n")
        assert not landing.works_in(here)

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(subprocess, "run",
                        lambda *a, **k: SimpleNamespace(stdout=f"p1\nfcwd\nn{here}/sub\n"))
    assert landing.works_in(here) and not landing.works_in(here / "other")
    monkeypatch.setattr(sys, "platform", "win32")
    assert not landing.works_in(here) and not landing.works_in(here / "gone")

    def held(folder, _) -> None:
        if Path(folder).name == "sub":
            raise PermissionError(32, "used by another process")

    monkeypatch.setattr(os, "rename", held)
    assert landing.works_in(here)
