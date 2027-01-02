"""SR-477: ``iaso evaluate --host hermes``: Hermes does the work, plays the owner and judges, on
an OpenRouter model, so a run needs no Claude credential. The key comes from the
environment (``OPENROUTER_API_KEY``); the run uses a throwaway Hermes profile holding it in its
own secrets file, deleted when the run ends (DEC-712)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from iaso.contracts import DispatchError
from iaso.evaluate import proctree
from iaso.hosts.hermes import models as openrouter
from iaso.understand.dispatch.hermes import HermesCliDelegate

KEY_ENV = "OPENROUTER_API_KEY"
PAID_FALLBACK = openrouter.PAID_MODEL     # DEC-698: the cheap paid last resort
_DROP = ("IASO_JOB", "IASO_WORKER", "CLAUDE_CODE_SESSION_ATTENDED")


class ModelLog:
    """The models a run used, by role (work, owner, judge), and whether the paid one answered."""

    def __init__(self) -> None:
        self.used: dict[str, list[str]] = {}
        self.paid: list[str] = []

    def note(self, role: str, model: str) -> None:
        if model and model not in self.used.setdefault(role, []):
            self.used[role].append(model)
        if model == PAID_FALLBACK and role not in self.paid:
            self.paid.append(role)

    def line(self) -> str:
        parts = [f"{role} {', '.join(models)}" for role, models in self.used.items()]
        paid = (f"; paid fallback {PAID_FALLBACK} answered for {', '.join(self.paid)}"
                if self.paid else "")
        return "models: " + "; ".join(parts) + paid

    def write(self, run_dir: Path) -> None:
        (run_dir / "models.json").write_text(
            json.dumps({"used": self.used, "paid_fallback": self.paid,
                        "summary": self.line()}, indent=1), encoding="utf-8")


def missing() -> str | None:
    """The one line to print when the run cannot start, else None."""
    import shutil

    from iaso.hosts.hermes import models

    if not models.find_key():
        return f"set {KEY_ENV} in the environment: Hermes reaches OpenRouter with it"
    if shutil.which("hermes") is None:
        return "Hermes was not found on this machine (the hermes command)"
    return None


def paid_allowed(root: Path) -> bool:
    """``understand.paid_fallback``. Off, one line says what still costs: the decision model is
    no Hermes model and stays as chosen (SR-459; the owner, 2027-01-02)."""
    from iaso.config import load_config
    from iaso.judgment.decider import model_in_use

    config = load_config(root)
    decider = model_in_use(root, config)
    if not config.understand.paid_fallback and not decider.endswith(":free"):
        print(f"iaso: paid models are off for this run, but iaso's small checks still ask "
              f"{decider}, which costs a little on the same key")
    return config.understand.paid_fallback


def clean_env(env: dict[str, str] | None = None) -> dict[str, str]:
    from iaso.background import GIT_HOOK_VARS
    from iaso.evaluate.run import _without_secrets

    # report-95c8be62: the only login is KEY_ENV (--provider openrouter), which it always keeps
    return {k: v for k, v in _without_secrets(os.environ if env is None else env).items()
            if k not in _DROP and k not in GIT_HOOK_VARS}


class FallbackDelegate(HermesCliDelegate):
    """``hermes -z``; when the named model fails, once more on the paid model."""

    def __init__(self, role: str, log: ModelLog, env: dict[str, str] | None = None, *,
                 paid_fallback: bool = True) -> None:
        super().__init__(clean_env(env), paid_fallback=paid_fallback)
        self.role, self.log = role, log

    def delegate(self, prompt: str, *, tools: Sequence[str], model: str, timeout_s: float,
                 job_id: str) -> str:
        # the run's Hermes profile (DEC-712) is chosen after this delegate is made: follow it
        home = os.environ.get("HERMES_HOME")
        if home:
            self._env["HERMES_HOME"] = home
        else:
            self._env.pop("HERMES_HOME", None)
        try:
            text = super().delegate(prompt, tools=tools, model=model, timeout_s=timeout_s,
                                    job_id=job_id)
        except DispatchError as exc:
            # a free model's chain already ended on the paid one: never twice
            if (exc.step == "start" or not self.paid_fallback
                    or openrouter.chain(model)[-1] == PAID_FALLBACK):
                raise
            self.log.note(self.role, model)
            text = super().delegate(prompt, tools=tools, model=PAID_FALLBACK,
                                    timeout_s=timeout_s, job_id=job_id)
            self.log.note(self.role, PAID_FALLBACK)
            return text
        self.log.note(self.role, self.used_model or model)   # the model that answered
        return text


def owner_dispatcher(model: str, log: ModelLog, paid_fallback: bool = True) -> Any:
    from iaso.understand.dispatch.hermes import HermesDispatcher

    return HermesDispatcher(delegate=FallbackDelegate("owner", log, paid_fallback=paid_fallback),
                            model=model)


def hermes_turn(binary: str, scratch: Path, message: str, *, model: str, session_id: str | None,
                system: str, timeout_s: float | None, env: dict[str, str] | None = None,
                max_turns: int | None = None, ask: dict[str, str] | None = None,
                log: ModelLog | None = None, paid_fallback: bool = True) -> dict[str, Any]:
    """One ``hermes -z`` call in the scratch repository (the first carries the agent brief; the
    later ones continue the session). A model that fails is tried once more on the paid one."""
    log = log if log is not None else ModelLog()
    environment = clean_env(env)
    environment["PATH"] = (str(Path(sys.executable).parent) + os.pathsep
                           + environment.get("PATH", ""))
    prompt = message if session_id else f"{system}\n\n{message}"
    out: dict[str, Any] = {"text": "", "session_id": session_id, "capped": False, "error": ""}
    last = ""
    for tried in dict.fromkeys((model, PAID_FALLBACK) if paid_fallback else (model,)):
        usage = scratch.parent / "hermes-usage.json"
        usage.unlink(missing_ok=True)
        argv = [binary, "-z", prompt, "-m", tried, "--provider", "openrouter", "--yolo",
                "--accept-hooks", "--usage-file", str(usage),
                *(["--continue"] if session_id else [])]
        try:
            done = proctree.run(argv, cwd=scratch, env=environment, timeout=timeout_s)
        except subprocess.TimeoutExpired:
            return {**out, "capped": True, "error": "the call ran out of time"}
        except OSError as exc:
            return {**out, "error": str(exc)}
        if done.returncode == 0 or done.stdout.strip():
            answered = tried
            try:
                answered = str(json.loads(usage.read_text("utf-8")).get("model") or tried)
            except (OSError, ValueError, AttributeError):
                pass
            log.note("work", answered)
            return {**out, "text": done.stdout.strip(), "session_id": "hermes"}
        last = (done.stderr or done.stdout).strip()[:300] or f"exit code {done.returncode}"
    return {**out, "error": last}
