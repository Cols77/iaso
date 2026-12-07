"""Helpers of the provider tests (INT-143): fake ``codex`` and ``claude`` commands that log each
start, so a test can say which provider ran and which never started. Never a real run."""

from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

from iaso.contracts import Job

JOB = Job(id="read-0123456789abcdef", kind="read", session="s1", schema="read.v1")
SCHEMA = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}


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
        body = (f"#!{sys.executable}\nimport json, sys\n"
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
        script = bin_dir / name
        script.write_text(body, encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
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
