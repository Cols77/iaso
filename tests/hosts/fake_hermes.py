"""A fake ``hermes`` binary for the offline tests of the Hermes parity work (SR-474, SR-477).

``install_fake_hermes(folder)`` writes an executable ``hermes`` into ``folder/bin`` and returns
its handle. The script logs every call to ``calls.jsonl`` (argv, working directory, the model
named by ``-m``, the prompt of ``-z``, what the working directory held, which variables it was
given) and answers like the real one-shot mode:

- a model id ending in ``:free`` fails with a rate limit message when ``fail_free`` is set;
- ``--usage-file PATH`` gets a JSON report naming the model that answered;
- a prompt that asks for a JSON object is answered with ``json_answer``, any other with ``reply``;
- ``profile create|show|delete NAME`` makes, names (``Path: ...``) and removes a profile folder
  under ``FAKE_HERMES_PROFILES`` (default: the log's folder).
"""

from __future__ import annotations

import json
import os
import stat
import sys
from dataclasses import dataclass
from pathlib import Path

SCRIPT = r'''#!{python}
import json, os, sys

argv = sys.argv[1:]
log = os.environ["FAKE_HERMES_LOG"]


def value(flag):
    return argv[argv.index(flag) + 1] if flag in argv and argv.index(flag) + 1 < len(argv) else ""


model, prompt, usage = value("-m"), value("-z"), value("--usage-file")
cwd = os.getcwd()


def text(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return ""


with open(log, "a", encoding="utf-8") as out:
    out.write(json.dumps({
        "argv": argv, "cwd": cwd, "model": model, "prompt": prompt,
        "has_plugin": os.path.exists(os.path.join(cwd, ".hermes", "plugins", "iaso", "plugin.py")),
        "has_iaso": os.path.isdir(os.path.join(cwd, ".iaso")),
        "iaso_config": text(os.path.join(cwd, ".iaso", "config.yaml")),
        "env": {"HERMES_ENABLE_PROJECT_PLUGINS": os.environ.get("HERMES_ENABLE_PROJECT_PLUGINS"),
                "HERMES_HOME": os.environ.get("HERMES_HOME"),
                "has_key": bool(os.environ.get("OPENROUTER_API_KEY")),
                "has_claude_token": bool(os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"))},
    }) + "\n")

if argv[:1] == ["profile"]:      # profile create|show|delete NAME, under FAKE_HERMES_PROFILES
    import shutil
    action, name = argv[1], argv[-1]
    home = os.path.join(os.environ.get("FAKE_HERMES_PROFILES") or os.path.dirname(log), name)
    if action == "create":
        os.makedirs(home)
    elif action == "show":
        print("Path:    " + home)
    elif action == "delete":
        shutil.rmtree(home, ignore_errors=True)
    sys.exit(0)
if os.environ.get("FAKE_HERMES_FAIL_FREE") and model.endswith(":free"):
    sys.stderr.write("Error: 429 Too Many Requests: " + model + " is rate limited\n")
    sys.exit(1)
if usage:
    with open(usage, "w", encoding="utf-8") as handle:
        json.dump({"model": model, "api_calls": 1, "estimated_cost": 0.0}, handle)
if "JSON" in prompt and os.environ.get("FAKE_HERMES_JSON"):
    print(os.environ["FAKE_HERMES_JSON"])
else:
    print(os.environ.get("FAKE_HERMES_REPLY", "ok"))
'''


@dataclass
class FakeHermes:
    bin_dir: Path
    log: Path
    env: dict[str, str]

    def calls(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text("utf-8").splitlines() if line]

    def models(self) -> list[str]:
        return [call["model"] for call in self.calls()]


def install_fake_hermes(folder: Path, *, fail_free: bool = False, json_answer: str = "",
                        reply: str = "ok") -> FakeHermes:
    bin_dir = Path(folder) / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    binary = bin_dir / "hermes"
    binary.write_text(SCRIPT.replace("{python}", sys.executable), "utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    log = Path(folder) / "calls.jsonl"
    env = {"FAKE_HERMES_LOG": str(log), "FAKE_HERMES_REPLY": reply}
    if fail_free:
        env["FAKE_HERMES_FAIL_FREE"] = "1"
    if json_answer:
        env["FAKE_HERMES_JSON"] = json_answer
    return FakeHermes(bin_dir, log, env)


def put_on_path(monkeypatch, fake: FakeHermes, *, keep_system: bool = True) -> None:
    """The fake first on PATH (the system's after it, so git and python still run)."""
    system = os.environ.get("PATH", "") if keep_system else ""
    monkeypatch.setenv("PATH", str(fake.bin_dir) + os.pathsep + system)
    for name, value in fake.env.items():
        monkeypatch.setenv(name, value)
