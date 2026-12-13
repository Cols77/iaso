"""Helpers of the provider tests (INT-143): fake ``codex`` and ``claude`` commands that log each
start, so a test can say which provider ran and which never started. Never a real run."""

from __future__ import annotations

import json
import shutil
import stat
import sys
from pathlib import Path

import pytest

from iaso.contracts import Job

JOB = Job(id="read-0123456789abcdef", kind="read", session="s1", schema="read.v1")
SCHEMA = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}


def write_command(path: Path, source: str) -> Path:
    """A fake command ``path`` running the Python ``source``: a shebang script where POSIX runs
    one, a ``.cmd`` calling the interpreter on a ``.py`` on Windows (which finds only
    ``<name>.cmd`` through PATHEXT). Returns the file a lookup of ``path.name`` finds."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        script = path.with_name(path.name + ".py")
        script.write_text(source, encoding="utf-8")
        launcher = path.with_name(path.name + ".cmd")
        launcher.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
        return launcher
    path.write_text(f"#!{sys.executable}\n{source}", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


def fake_commands(bin_dir: Path, *, codex: bool = True, claude: bool = True,
                  codex_fail: str = "", codex_reject_model: str = "") -> Path:
    """``bin_dir`` with the commands asked for. Each start adds a line to ``<name>.log`` (its
    argv). The codex answers ``{"n": 1}``; with ``codex_fail`` it exits 1 saying that;
    ``codex_reject_model`` makes it fail, as an account without that model does, when asked
    for it."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    for name, wanted in (("codex", codex), ("claude", claude)):
        if not wanted:
            continue
        body = ("import json, sys\n"
                f"open({str(bin_dir / (name + '.log'))!r}, 'a').write("
                "json.dumps(sys.argv[1:]) + '\\n')\n")
        if name == "codex":
            body += (
                "argv = sys.argv[1:]\n"
                f"fail = {codex_fail!r}\nbad = {codex_reject_model!r}\n"
                "sys.stdin.read()\n"
                "if fail:\n    sys.stderr.write(fail)\n    sys.exit(1)\n"
                "if bad and '-m' in argv and argv[argv.index('-m') + 1] == bad:\n"
                "    sys.stderr.write(\"The '\" + bad + \"' model is not supported when using "
                "Codex with a ChatGPT account.\")\n    sys.exit(1)\n"
                "open(argv[argv.index('-o') + 1], 'w').write('{\"n\": 1}')\n")
        else:
            body += "sys.stderr.write('claude must not start in this test')\nsys.exit(1)\n"
        write_command(bin_dir / name, body)
    return bin_dir


def started(bin_dir: Path, name: str) -> list[list[str]]:
    """The argv of each start of the fake ``name`` command."""
    log = bin_dir / f"{name}.log"
    if not log.is_file():
        return []
    return [json.loads(line) for line in log.read_text("utf-8").splitlines() if line]


def model_asked(argv: list[str]) -> str | None:
    return argv[argv.index("-m") + 1] if "-m" in argv else None


def write_yaml(path: Path, data: dict) -> None:
    import yaml

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *names: str,
            key: bool = False) -> Path:
    """A PATH holding exactly the commands ``names`` (empty executables)."""
    bin_dir = fake_commands(tmp_path / "bin", codex=False, claude=False)
    for name in names:
        (bin_dir / name).write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    git = shutil.which("git")   # the only real command kept on the faked PATH
    if git and not (bin_dir / "git").exists():
        (bin_dir / "git").symlink_to(git)
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    if key:
        monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    return bin_dir
