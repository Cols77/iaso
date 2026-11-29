"""The scripted owner (SR-345): answers the agent's questions from a hidden brief, one cheap
model call each, and sees only the request and the agent's reply, never the repository."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from iaso.contracts import DispatchError, Job
from iaso.understand import agents
from iaso.understand.dispatch.claude_code import ClaudeCodeDispatcher

OWNER_SCHEMA = {"type": "object", "required": ["asks", "answer"], "additionalProperties": False,
                "properties": {"asks": {"type": "boolean"}, "answer": {"type": "string"}}}
SILENT = {"asks": False, "answer": ""}


class ScriptedOwner:
    def __init__(self, model: str = "haiku", dispatcher: Any = None,
                 timeout_s: float = 120, root: Path | None = None) -> None:
        self.model = model
        self.dispatcher = dispatcher or self._on_the_session_provider(model, timeout_s, root)
        # SR-467: a real model call is logged (the stand-in question tool runs in the
        # scratch repository, its folder); an injected dispatcher logs only with a root
        self.log_root = root or (Path.cwd() if dispatcher is None else None)
        self.notes: list[str] = []  # dispatch failures, for the transcript

    @staticmethod
    def _on_the_session_provider(model: str, timeout_s: float, root: Path | None) -> Any:
        """SR-466: from a Codex session the owner is a Codex model (the level read for Codex,
        by the project's settings when ``root`` is given); otherwise Claude Code's, as before."""
        from iaso.evaluate.run import provider_of_session

        try:
            name = provider_of_session(root or Path.cwd())
        except RuntimeError:   # the run itself refuses before the owner is ever asked
            name = ""
        from iaso.config import Config, load_config, model_of

        config = load_config(root) if root else Config()
        if name == "codex":
            from iaso.understand.dispatch.codex import CodexDispatcher

            return CodexDispatcher(model=model_of(config, model, "codex"), timeout_s=timeout_s)
        return ClaudeCodeDispatcher(model=model_of(config, model, "claude-code"),
                                    timeout_s=timeout_s)

    def answer(self, brief: str, request: str, reply: str) -> dict:
        system = agents.load("owner") + "\n\n# The owner's picture\n" + brief
        user = json.dumps({"request": request, "reply": reply}, ensure_ascii=False)
        job = Job(id="owner-" + hashlib.sha256(user.encode()).hexdigest()[:16], kind="owner")
        try:
            got = self.dispatcher.run(job, system=system, user=user, schema=OWNER_SCHEMA,
                                      on_step=lambda _step: None)
            self._log(job.id)
        except DispatchError as exc:
            self._log(job.id, exc)
            self.notes.append(f"scripted owner unavailable: {exc}")
            return dict(SILENT)
        return {"asks": bool(got.get("asks")), "answer": str(got.get("answer", ""))}

    def _log(self, job: str, exc: DispatchError | None = None) -> None:
        if self.log_root is None:
            return
        from iaso import modelruns

        who = (str(getattr(self.dispatcher, "name", "")),
               str(getattr(self.dispatcher, "model", "") or ""))
        if exc is None:
            modelruns.record(self.log_root, job, "scripted owner", *who)
        else:
            modelruns.failed(self.log_root, job, "scripted owner", *who, exc)
