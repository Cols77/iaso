"""Guided checks of INT-143 (SR-462..467), run by the owner: ``check_model_providers.py 462``.

Each check works in its own temporary folder (a throwaway repository, a throwaway IASO_HOME) and
puts fake ``claude`` and ``codex`` commands first on PATH. They log every start, so the check
can say which agent ran and which never started. No real model call is made, except in 466
(real Codex, said at its start). The result is printed as PASS or FAIL lines; the exit code is
1 on a FAIL.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

FAILS: list[str] = []


def say(ok: bool, what: str) -> None:
    print(("PASS  " if ok else "FAIL  ") + what)
    if not ok:
        FAILS.append(what)


def fakes(bin_dir: Path, *, codex_fail: str = "", claude_ok: bool = False) -> None:
    """Fake agent commands that log argv in ``<name>.log``; the codex answers ``{"n": 1}``."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    for name in ("codex", "claude"):
        body = (f"#!{sys.executable}\nimport json, sys\n"
                f"open({str(bin_dir / (name + '.log'))!r}, 'a').write("
                "json.dumps(sys.argv[1:]) + '\\n')\n")
        if name == "codex":
            body += ("argv = sys.argv[1:]\nsys.stdin.read()\n"
                     f"if {codex_fail!r}:\n    sys.stderr.write({codex_fail!r})\n    sys.exit(1)\n"
                     "open(argv[argv.index('-o') + 1], 'w').write('{\"n\": 1}')\n")
        else:
            body += "sys.stderr.write('claude must not start here')\nsys.exit(1)\n"
        (bin_dir / name).write_text(body, encoding="utf-8")
        (bin_dir / name).chmod(0o755)


def starts(bin_dir: Path, name: str) -> list[list[str]]:
    log = bin_dir / f"{name}.log"
    return [json.loads(x) for x in log.read_text("utf-8").splitlines()] if log.is_file() else []


def model_of_start(argv: list[str]) -> str:
    return argv[argv.index("-m") + 1] if "-m" in argv else "(none)"


def world(tmp: Path, *, agent: str | None = "codex", **fake_options):
    """A throwaway repository, its fake agents and (``agent``) a session ``sc`` of that agent."""
    for name in list(os.environ):   # no agent may be behind the check unless it says so
        if name.startswith(("CLAUDE_CODE_", "HERMES_")) or name in (
                "IASO_FAKE_DISPATCH", "CLAUDE_PROJECT_DIR", "IASO_AGENT_SESSION"):
            del os.environ[name]
    os.environ["IASO_HOME"] = str(tmp / "home")
    bin_dir = tmp / "bin"
    fakes(bin_dir, **fake_options)
    os.environ["PATH"] = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
    root = tmp / "repo"
    root.mkdir()
    for cmd in (["init", "-q", "-b", "main"], ["config", "user.email", "a@b.c"],
                ["config", "user.name", "check"]):
        subprocess.run(["git", *cmd], cwd=root, check=True)
    from iaso.commands import init_repo
    init_repo(root)
    (root / "README.md").write_text("check\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=root, check=True)
    from iaso.api import Core
    from iaso.understand.dispatch import providers
    core = Core(root)
    if agent:
        providers.record_agent(core, "sc", agent)
    return root, bin_dir


def run_job(root: Path, kind: str, level: str, session: str = "sc") -> None:
    from iaso.api import Core
    from iaso.contracts import Job
    from iaso.understand import dispatch
    job = Job(id=f"{kind}-0123456789abcdef", kind=kind, session=session, schema=f"{kind}.v1")
    schema = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}
    dispatch.configured(Core(root), session=session, model=level).run(
        job, system="S", user="U", schema=schema, on_step=lambda text: None)


def models_table(root: Path) -> str:
    out = subprocess.run([sys.executable, "-m", "iaso", "models", "--root", str(root)],
                         capture_output=True, text=True, env=os.environ)
    return out.stdout + out.stderr


def check_462(tmp: Path) -> None:
    from iaso.api import Core
    from iaso.understand.dispatch import providers
    root, bin_dir = world(tmp)
    run_job(root, "judge", "haiku")
    say(len(starts(bin_dir, "codex")) == 1 and not starts(bin_dir, "claude"),
        "a judge job of a Codex session (claude installed) ran on codex, claude never started")
    core = Core(root)
    providers.record_agent(core, "sc2", "claude-code")
    mine, other = providers.provider_of(core, "sc"), providers.provider_of(core, "sc2")
    say(mine == ["codex"] and other == ["claude-code"],
        f"two sessions on one repository each keep their own agent: {mine} and {other}")
    os.environ["IASO_AGENT_SESSION"] = "codex"        # a Codex terminal carrying Claude variables
    os.environ["CLAUDE_PROJECT_DIR"] = str(root)
    say(providers.provider_of(core, "unknown") == ["codex"],
        "a Codex session started from a terminal with Claude Code's variables still means codex")
    os.environ.pop("IASO_AGENT_SESSION")
    os.environ.pop("CLAUDE_PROJECT_DIR")


def check_463(tmp: Path) -> None:
    from iaso.api import Core
    from iaso.contracts import DispatchError, NoModel
    from iaso.understand.dispatch import providers
    root, bin_dir = world(tmp, codex_fail="You've hit your usage limit. Try again later.")
    try:
        run_job(root, "judge", "haiku")
        say(False, "a judge job of a Codex session out of quota waits")
    except DispatchError as exc:
        say("codex" in str(exc).lower() or "usage limit" in str(exc).lower(),
            f"the job waits and names Codex and the cause: {exc}")
    say(not starts(bin_dir, "claude"), "claude was never started to take over")
    say("waiting" in models_table(root), "iaso models lists the job as waiting")
    os.environ.pop("IASO_AGENT_SESSION", None)
    try:
        providers.provider_of(Core(root), "nobody")
        say(False, "no agent, no personal default, both installed: nothing may run")
    except NoModel as exc:
        say("understand.dispatch" in str(exc), f"IASO says which setting to make: {exc}")


def check_464(tmp: Path) -> None:
    root, bin_dir = world(tmp)
    for level in ("haiku", "sonnet", "opus"):
        run_job(root, "judge", level)
    asked = [model_of_start(a) for a in starts(bin_dir, "codex")]
    say(asked == ["gpt-6-luna", "gpt-6.2-sol", "gpt-6.2-astra"],
        f"Codex ran the smallest, middle and large levels on {asked} "
        "(expected gpt-6-luna, gpt-6.2-sol, gpt-6.2-astra)")
    say(not starts(bin_dir, "claude"), "claude never started")


def check_465(tmp: Path) -> None:
    import yaml

    from iaso.api import Core
    from iaso.understand.dispatch import providers
    root, _ = world(tmp)
    core = Core(root)
    home = Path(os.environ["IASO_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    (root / ".iaso" / "config.yaml").write_text(
        yaml.safe_dump({"understand": {"dispatch": "claude-code"}}), encoding="utf-8")
    core = Core(root)
    say(providers.provider_of(core, "sc") == ["codex"],
        "a project setting naming claude-code does not switch a Codex session")
    note = providers.project_notice(core, ["codex"]) or ""
    say("does not switch provider" in note, f"IASO says so: {note}")
    (home / "config.yaml").write_text(
        yaml.safe_dump({"understand": {"roles": {"evaluator": "claude-code"}}}), encoding="utf-8")
    say(providers.provider_of(core, "sc", role="evaluator") == ["claude-code"],
        "your own settings name Claude for the evaluator: the evaluator uses it")
    say(providers.provider_of(core, "sc", role="judge") == ["codex"],
        "every other job of the Codex session stays on codex")


def check_467(tmp: Path) -> None:
    root, bin_dir = world(tmp)
    run_job(root, "read", "haiku")
    run_job(root, "judge", "opus")
    fakes(bin_dir, codex_fail="You've hit your usage limit. Try again later.")
    try:
        run_job(root, "recheck", "haiku")
    except Exception:  # noqa: BLE001 - the waiting job is what is listed
        pass
    table = models_table(root)
    print(table)
    rows = [x for x in table.splitlines() if "-0123456789abcdef" in x]
    say(len(rows) == 3, f"three jobs listed ({len(rows)} seen)")
    say(all("codex" in x for x in rows), "each names codex")
    say(any("gpt-6-luna" in x for x in rows) and any("gpt-6.2-astra" in x for x in rows),
        "the ones that ran name their model (gpt-6-luna, gpt-6.2-astra)")
    say(any("waiting" in x and "usage limit" in x for x in rows),
        "the one that waited is listed waiting, with the cause")


def check_466(tmp: Path) -> None:
    print("This one makes REAL Codex calls (a fresh Codex session, a few minutes).")
    here = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True,
                               text=True, check=True).stdout.strip())
    copy = tmp / "copy"
    subprocess.run(["git", "clone", "-q", str(here), str(copy)], check=True)
    bin_dir = tmp / "bin"
    bin_dir.mkdir()
    spy = bin_dir / "claude"
    spy.write_text(f"#!/bin/sh\necho start >> {bin_dir}/claude.log\nexit 1\n", encoding="utf-8")
    spy.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
           "IASO_HOME": str(tmp / "home"), "IASO_AGENT_SESSION": "codex",
           "PYTHONPATH": str(copy / "src")}
    out = subprocess.run([sys.executable, "-m", "iaso", "evaluate", "proof", "INT-143",
                          "--root", str(copy)], capture_output=True, text=True, env=env)
    print((out.stdout + out.stderr)[-2500:])
    lowered = (out.stdout + out.stderr).lower()
    say(any(w in lowered for w in ("verified", "could not check")),
        "the evaluator ended on a verdict line")
    say(not (bin_dir / "claude.log").exists(), "no claude process was started")


CHECKS = {"462": check_462, "463": check_463, "464": check_464, "465": check_465,
          "466": check_466, "467": check_467}


def main() -> int:
    which = sys.argv[1] if len(sys.argv) > 1 else ""
    if which not in CHECKS:
        print("usage: check_model_providers.py 462|463|464|465|466|467")
        return 2
    with tempfile.TemporaryDirectory(prefix="iaso-check-") as tmp:
        CHECKS[which](Path(tmp))
    print("\nWORKING: every line above says PASS." if not FAILS
          else f"\nFAILED: {len(FAILS)} line(s) above say FAIL.")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
