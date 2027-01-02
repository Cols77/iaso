"""The ``hermes`` dispatcher: a delegated Hermes session answers the job (spec section 5).

The exact call is the spec's question 12.1, so it sits behind a small seam, ``HermesDelegate``:
``delegate(prompt, tools=..., ...)`` returns the child's text. The dispatcher puts the system
prompt, the schema and the inputs in the prompt, asks for no tools, and reads one JSON object
back, which it checks against the schema.

What was verified (Hermes on this machine, 2026-10-10): ``hermes -z <prompt>`` is a one-shot
call that prints only the final text; ``--safe-mode`` drops the user's configuration, rules,
plugins and MCP servers. There is no flag for a session with no tools: ``-t ""`` is ignored
(all tools stay on) and an unknown toolset is rejected, so ``HermesCliDelegate`` asks for the
narrowest toolset it accepts (``memory``). A true tool-less child needs Hermes' delegation
interface from inside a Hermes session; ``HermesDelegate`` is where that goes."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

from iaso import timebox, usage
from iaso.contracts import DispatchError, Job, timed_out
from iaso.hosts.hermes import models as openrouter
from iaso.understand import schema as schema_check

NARROWEST_TOOLSET = "memory"
MAX_PROMPT_CHARS = 28000        # the Windows command line holds about 32 000 characters


class HermesDelegate(Protocol):
    def available(self) -> str | None: ...

    def delegate(self, prompt: str, *, tools: Sequence[str], model: str, timeout_s: float,
                 job_id: str) -> str: ...


class HermesCliDelegate:
    """``hermes -z`` in an empty directory, with the worker's token left out of its
    environment and the job id in it."""

    def __init__(self, env: Mapping[str, str] | None = None, *,
                 paid_fallback: bool = True) -> None:
        self.paid_fallback = paid_fallback     # understand.paid_fallback; DEC-691's default on
        self._env = dict(os.environ if env is None else env)
        self.used_model = ""          # the model that gave the last answer (SR-474)

    def _binary(self) -> str | None:
        return shutil.which("hermes", path=self._env.get("PATH", ""))

    def available(self) -> str | None:
        if self._binary() is None:
            return "Hermes was not found on this machine"
        return None

    def delegate(self, prompt: str, *, tools: Sequence[str], model: str, timeout_s: float,
                 job_id: str) -> str:
        binary = self._binary()
        if binary is None:
            raise DispatchError("start", self.available() or "Hermes is not available")
        toolset = ",".join(tools) if tools else NARROWEST_TOOLSET
        if len(prompt) <= MAX_PROMPT_CHARS:
            return self._chain(
                [binary, "-z", prompt, "--safe-mode", "-t", toolset], model, timeout_s, job_id)
        # a long prompt goes by file, not the command line (Hermes v0.23.6: --query-file)
        folder = tempfile.mkdtemp(prefix="iaso-prompt-")
        try:
            path = os.path.join(folder, "prompt.txt")
            try:
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(prompt)
            except OSError as exc:
                raise DispatchError(
                    "start", f"the request could not be handed to Hermes by file: {exc}") from exc
            return self._chain([binary, "chat", "--query-file", path, "--oneshot", "--safe-mode",
                                "-t", toolset], model, timeout_s, job_id)
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def _chain(self, command: list[str], model: str, timeout_s: float, job_id: str) -> str:
        env = {k: v for k, v in self._env.items() if k != "IASO_WORKER"}
        env["IASO_JOB"] = job_id
        if "/" in model and not openrouter.find_key(env):
            raise DispatchError("start", openrouter.missing_key_message())
        timeout_s = timebox.cap(timeout_s)    # never past the job's own limit
        deadline = None if timeout_s is None else time.monotonic() + timeout_s
        failure: DispatchError | None = None
        # a free model that fails is followed by the other free ones, then the paid one (DEC-698)
        models = openrouter.chain(model, self.paid_fallback) if "/" in model else [model]
        for tried in models:
            left = (timeout_s if failure is None or deadline is None
                    else deadline - time.monotonic())
            if left is not None and left <= 0:
                break   # the whole chain shares the one time limit
            try:
                text = self._once(command, tried, env, timebox.cap(left))
            except DispatchError as exc:
                failure = exc
                continue
            self.used_model = tried
            return text
        if failure and len(models) > 1:
            raise DispatchError(failure.step, f"no model answered through Hermes "
                                f"(asked {', '.join(models)}): {failure.message}") from failure
        raise failure or timed_out(timeout_s or 0)

    def _once(self, command: list[str], model: str, env: dict[str, str],
              timeout_s: float) -> str:
        if "/" in model:                  # a Hermes model name; "haiku" is Claude's alias
            command = [*command, "-m", model]
        workdir = tempfile.mkdtemp(prefix="iaso-job-")
        try:
            done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                                  cwd=workdir, env=env, timeout=timeout_s)
        except subprocess.TimeoutExpired as exc:
            raise timed_out(timeout_s, f"{exc.stdout or ''}\n{exc.stderr or ''}") from exc
        except OSError as exc:
            raise DispatchError("start", f"Hermes could not be started: {exc}") from exc
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
        if done.returncode != 0 and not done.stdout.strip():
            raise DispatchError("run", (done.stderr or f"exit code {done.returncode}").strip()
                                [:300])
        return done.stdout


_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def _json_object(text: str) -> Mapping[str, Any] | None:
    candidates = [text.strip(), *(m.strip() for m in _FENCE.findall(text))]
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        candidates.append(text[start:end + 1])
    for candidate in candidates:
        try:
            found = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(found, Mapping):
            return found
    return None


class HermesDispatcher:
    name = "hermes"
    root: Any = None

    def __init__(self, *, delegate: HermesDelegate | None = None, model: str = "",
                 timeout_s: float = 120, paid_fallback: bool = True) -> None:
        self.delegate = delegate or HermesCliDelegate(paid_fallback=paid_fallback)
        self.model = model
        self.timeout_s = timeout_s

    def available(self) -> str | None:
        return self.delegate.available()

    def run(self, job: Job, *, system: str, user: str, schema: Mapping[str, Any],
            on_step: Callable[[str], None]) -> Mapping[str, Any]:
        reason = self.available()
        if reason:
            raise DispatchError("start", reason)
        on_step("asking the model")
        prompt = (f"{system}\n\nAnswer with one JSON object that follows this JSON schema, "
                  f"and nothing else:\n{json.dumps(dict(schema), sort_keys=True)}\n\n"
                  f"Inputs:\n{user}")
        with usage.call(self.root, self.name, job.kind, self.model):   # Hermes says no use
            try:
                text = self.delegate.delegate(prompt, tools=(), model=self.model,
                                              timeout_s=self.timeout_s, job_id=job.id)
            except DispatchError:
                raise
            except Exception as exc:  # noqa: BLE001 - whatever the seam raises is a run error
                raise DispatchError("run", f"the delegated session failed: {exc}") from exc
            used = getattr(self.delegate, "used_model", "")
            if used and openrouter.is_paid(used):
                on_step(f"the free models failed; answered by the paid fallback model {used}")
            answer = _json_object(text)
            if answer is None:
                raise DispatchError("answer", "the delegated session gave no JSON object")
            answer = schema_check.prune(answer, schema)   # a field iaso never reads is no failure
            found = schema_check.problems(answer, schema)
            if found:
                raise DispatchError("schema", "; ".join(found[:3]))
            return dict(answer)
