"""Dispatchers (ENGINE): ``configured(core)`` returns the one dispatcher the config names.

``understand.dispatch`` in the config picks it: one name, or several in order
(``claude-code,codex``). ``auto`` is ``claude-code`` under Claude Code and ``hermes`` under
Hermes (an error elsewhere); ``codex`` and ``openrouter`` only when set. Only when a host cannot
serve (out of quota, not installed) does the next named host take the job
(``FallbackDispatcher``); any other failure fails the job with an error and nothing else is
tried. shortcut: ``understand.levels`` names one model for every host, so with several hosts
leave the levels unmapped (each host then uses its own default per level)."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Mapping
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from iaso.contracts import Dispatcher, DispatchError, Job, NoModel, host_unavailable


class ScriptedDispatcher:
    """``IASO_FAKE_DISPATCH=<file>``: answers each job kind with the file's ``{kind: answer}``
    (the test harness's way of giving a worker process a fake model). A number under
    ``"$delay"`` makes every run wait that many seconds first, and ``"$fail_when": {"kind":
    ..., "contains": text}`` fails the runs whose inputs hold ``text``. It never reaches a
    model; its results say ``fake`` as the dispatcher."""

    name = "fake"

    def __init__(self, script: Path) -> None:
        self.script = Path(script)

    def available(self) -> str | None:
        return None if self.script.is_file() else "the scripted answers file is missing"

    def _log(self, job: Job) -> None:
        """One line per call in ``<script>.calls`` (a test counts the model calls)."""
        try:
            path = self.script.with_name(self.script.name + ".calls")
            with path.open("a", encoding="utf-8") as out:
                out.write(json.dumps({"kind": job.kind, "job": job.id}) + "\n")
        except OSError:
            pass

    def run(self, job: Job, *, system: str, user: str, schema: Mapping[str, Any],
            on_step: Callable[[str], None]) -> Mapping[str, Any]:
        try:
            data = json.loads(self.script.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise DispatchError("run", f"the scripted answers cannot be read: {exc}") from exc
        pause = data.get("$delay") if isinstance(data, Mapping) else None
        if isinstance(pause, (int, float)) and 0 < pause <= 30:
            time.sleep(float(pause))  # lets a test look at the status line meanwhile
        self._log(job)
        fail = data.get("$fail_when") if isinstance(data, Mapping) else None
        if (isinstance(fail, Mapping) and fail.get("kind", job.kind) == job.kind
                and str(fail.get("contains", "")) in json.dumps(job.inputs, default=str)):
            raise DispatchError("run", "the model could not be reached")
        answer = data.get(job.kind, {}) if isinstance(data, Mapping) else {}
        if isinstance(answer, Mapping) and "error" in answer and len(answer) == 1:
            raise DispatchError("run", str(answer["error"]))
        return dict(answer) if isinstance(answer, Mapping) else {}


def host_dispatcher() -> str | None:
    """``claude-code`` or ``hermes`` from the environment the process runs in, else None."""
    if os.environ.get("CLAUDE_PROJECT_DIR") or any(
            name.startswith("CLAUDE_CODE_") for name in os.environ):
        return "claude-code"
    if any(name.startswith("HERMES_") for name in os.environ):
        return "hermes"
    return None


# SR-325 EX-5, DEC-260: a job retried after a failure gets a larger budget each time; the
# worker sets the scale from the failures in a row before asking
class Unlocked:
    """SR-387: ``inner`` whose ``method`` (a dispatcher's ``run``, the judge client's ``judge``)
    lets go of ``guard`` while the model call is out."""

    def __init__(self, inner: Any, guard: Any, method: str = "run") -> None:
        self.inner, self.guard, self.method = inner, guard, method

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self.inner, name)
        if name != self.method:
            return attr

        def out(*args: Any, **kwargs: Any) -> Any:
            self.guard.release()
            try:
                return attr(*args, **kwargs)
            finally:
                self.guard.acquire()
        return out


budget_scale: ContextVar[int] = ContextVar("iaso_budget_scale", default=1)


class FallbackDispatcher:
    """report-6fb712c4: the hosts named in ``understand.dispatch`` (``claude-code,codex``), in
    order. A job goes to the first; when that host cannot serve (out of quota, not installed:
    ``host_unavailable``) the same job goes to the next and the step line says so. Any other
    failure (a timeout, a bad answer) is not about the host and is not retried. When every host
    fails, the error names each host and its cause."""

    def __init__(self, hosts: list[Dispatcher]) -> None:
        self.hosts = hosts
        self.name = hosts[0].name

    def available(self) -> str | None:
        why = [f"{h.name}: {r}" for h in self.hosts if (r := h.available())]
        return "; ".join(why) if len(why) == len(self.hosts) else None

    def run(self, job: Job, *, system: str, user: str, schema: Mapping[str, Any],
            on_step: Callable[[str], None]) -> Mapping[str, Any]:
        failed: list[str] = []
        for i, host in enumerate(self.hosts):
            try:
                answer = host.run(job, system=system, user=user, schema=schema, on_step=on_step)
            except DispatchError as exc:
                failed.append(f"{host.name}: {exc.message}")
                if i + 1 < len(self.hosts) and host_unavailable(exc):
                    on_step(f"{host.name} cannot serve ({exc.message[:80]}): "
                            f"trying {self.hosts[i + 1].name}")
                    continue
                raise DispatchError(exc.step, "; ".join(failed)) from exc
            self.name = host.name
            return answer
        raise DispatchError("run", "no host is configured")   # unreachable: hosts is not empty


class Noticed:
    """``inner`` with ``line`` said once (in the run's step lines, then never again on this
    machine) before its first run: the fixed default provider that was used."""

    def __init__(self, inner: Any, core: Any, line: str) -> None:
        self.inner, self.core, self.line = inner, core, line

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def run(self, job: Job, *, system: str, user: str, schema: Mapping[str, Any],
            on_step: Callable[[str], None]) -> Mapping[str, Any]:
        from iaso.understand.dispatch import providers

        if not providers.said_before(self.core, "default-provider-said", self.line):
            providers.remember_said(self.core, "default-provider-said", self.line)
            on_step(self.line)
        return self.inner.run(job, system=system, user=user, schema=schema, on_step=on_step)


class Logged:
    """``inner`` with each run noted in the model-run log (SR-467): the provider that served it
    and its model, or, when it raised, that it waited (its provider could not serve) or failed,
    with the cause."""

    def __init__(self, inner: Any, root: Any, config: Any, level: str) -> None:
        self.inner, self.root, self.config, self.level = inner, root, config, level

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    @property
    def __class__(self) -> type:   # a check of the dispatcher's kind sees the host's
        return type(self.inner)

    def run(self, job: Job, *, system: str, user: str, schema: Mapping[str, Any],
            on_step: Callable[[str], None]) -> Mapping[str, Any]:
        from iaso import gitfolder, modelruns

        # Codex's name for it; a hook or the worker, outside the sandbox, may inherit it
        if os.environ.get("CODEX_SANDBOX_NETWORK_DISABLED") and gitfolder.closed(self.root):
            raise DispatchError("run", "Codex's sandbox has no network, so iaso asks at the end "
                                       "of the turn, outside it")
        try:
            answer = self.inner.run(job, system=system, user=user, schema=schema,
                                    on_step=on_step)
        except Exception as exc:
            modelruns.failed(self.root, job.id, job.kind, *self._served(), exc)
            raise
        modelruns.record(self.root, job.id, job.kind, *self._served())
        return answer

    def _served(self) -> tuple[str, str]:
        from iaso.config import model_of

        provider = str(getattr(self.inner, "name", ""))
        host = next((h for h in getattr(self.inner, "hosts", [self.inner])
                     if getattr(h, "name", None) == provider), self.inner)
        model = getattr(host, "served_model", None) or getattr(host, "model", None)
        return provider, str(model) if model else model_of(self.config, self.level, provider)


def configured(core: Any, *, model: str | None = None, session: str | None = None,
               role: str | None = None) -> Dispatcher:
    """The one dispatcher; ``model`` (a level or a model) overrides ``understand.model`` for
    one kind of job. The provider is the one iaso's settings name (SR-462), see
    ``providers.provider_of``."""
    script = os.environ.get("IASO_FAKE_DISPATCH")
    if script:
        return ScriptedDispatcher(Path(script))
    from iaso.config import Config, UnderstandConfig
    from iaso.understand.dispatch import providers

    settings = core.config.understand if core is not None else UnderstandConfig()
    level = model or settings.model         # SR-389: a name that is no level is a model
    timeout_s = float(settings.timeout_s) * max(1, budget_scale.get())
    config = core.config if core is not None else Config()
    choices, notice = providers.resolve(core, session, role)
    from iaso.understand import modelmenu

    # SR-481: the owner's model for this part
    named = modelmenu.pick(role, getattr(core, "root", None))
    # SR-465: the pick's model runs on the pick's provider; a fallback runs the level's model
    hosts = [_host(core, config, choice, named[1] if named and choice == named[0] else level,
                   timeout_s) for choice in choices]
    if named:
        level = named[1]
    for host in hosts:
        host.root = getattr(core, "root", None)     # its calls' token use is recorded there
    out = hosts[0] if len(hosts) == 1 else FallbackDispatcher(hosts)
    if core is not None:
        out = Logged(out, core.root, config, level)
    return Noticed(out, core, notice) if notice and core is not None else out


def _paid_fallback(core: Any) -> bool:
    return bool(core.config.understand.paid_fallback) if core is not None else True


def _host(core: Any, config: Any, choice: str, level: str, timeout_s: float) -> Dispatcher:
    from iaso.config import PROVIDER_DEFAULTS, model_of

    model = model_of(config, level, choice)
    if choice == "claude-code":
        from iaso.understand.dispatch.claude_code import ClaudeCodeDispatcher

        return ClaudeCodeDispatcher(model=model, timeout_s=timeout_s)
    if choice == "codex":
        from iaso.understand.dispatch.codex import CodexDispatcher

        # SR-464: the level's default model; an account without it falls back to Codex's own
        # model, said once (the default only: a model the owner named fails as it is)
        default = PROVIDER_DEFAULTS["codex"].get(level) == model
        return CodexDispatcher(model=model, timeout_s=timeout_s,
                               fallback=core if default else None)
    if choice == "hermes":
        from iaso.understand.dispatch.hermes import HermesDispatcher

        return HermesDispatcher(model=model, timeout_s=timeout_s,
                                paid_fallback=_paid_fallback(core))
    if choice == "openrouter":
        from iaso.understand.dispatch.openrouter import OpenRouterDispatcher

        dispatcher = OpenRouterDispatcher.from_core(core)
        if model and "/" in model:
            dispatcher.model = model
        return dispatcher
    raise NoModel(f"no model configured: {choice!r} is not a dispatcher "
                  "(claude-code, codex, hermes or openrouter)")
