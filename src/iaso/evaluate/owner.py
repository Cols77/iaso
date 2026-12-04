"""The scripted owner (SR-345): answers the agent's questions from a hidden brief, one cheap
model call each, and sees only the request and the agent's reply, never the repository."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from typing import Any

from iaso.contracts import DispatchError, Job
from iaso.understand import agents
from iaso.understand.dispatch.claude_code import ClaudeCodeDispatcher

OWNER_SCHEMA = {"type": "object", "required": ["asks", "answer"], "additionalProperties": False,
                "properties": {"asks": {"type": "boolean"}, "answer": {"type": "string"}}}
SILENT = {"asks": False, "answer": ""}
# Appended to the owner's instructions when the reply is a question-tool question with options
# (report-94743b6f: a free sentence is no pick, and iaso's hooks read the label picked).
PICK = """

The reply here is one question from the question tool: its words, then one line per option
(`- label: description`). Answer it as the owner clicking an option:
- `pick`: the label of the one option the owner chooses, copied word for word. Choose the option
  that says what the owner means, even when the owner would word it differently. Leave `pick`
  empty when no option fits what the owner wants, and on any partial or conditional answer ("only
  on staging", "yes, but ..."): that is no pick of a yes.
- `conditional`: true when the owner's answer holds only partly or on a condition ("yes, but
  ..."), whatever the pick; false when it is the option's meaning as it stands.
- `answer`: the same answer in the owner's words, as described above."""


class ScriptedOwner:
    def __init__(self, model: str = "haiku", dispatcher: Any = None,
                 timeout_s: float = 120) -> None:
        self.model = model
        self.dispatcher = dispatcher or ClaudeCodeDispatcher(model=model, timeout_s=timeout_s)
        self.notes: list[str] = []  # dispatch failures, for the transcript

    def answer(self, brief: str, request: str, reply: str,
               options: Sequence[str] = ()) -> dict:
        """``{asks, answer}``. With ``options`` (the labels the question tool shows, DEC-407)
        the owner also picks one, as an owner does in the question tool: ``pick`` is that
        label word for word, or "" when none fits and the answer is its own words."""
        labels = [str(label) for label in options if str(label)]
        system, schema = agents.load("owner"), OWNER_SCHEMA
        if labels:
            system += PICK
            schema = {**OWNER_SCHEMA,
                      "required": [*OWNER_SCHEMA["required"], "pick", "conditional"],
                      "properties": {**OWNER_SCHEMA["properties"],
                                     "pick": {"type": "string", "enum": [*labels, ""]},
                                     "conditional": {"type": "boolean"}}}
        system += "\n\n# The owner's picture\n" + brief
        user = json.dumps({"request": request, "reply": reply}, ensure_ascii=False)
        try:
            job = Job(id="owner-" + hashlib.sha256(user.encode()).hexdigest()[:16], kind="owner")
            got = self.dispatcher.run(job, system=system, user=user, schema=schema,
                                      on_step=lambda _step: None)
        except DispatchError as exc:
            self.notes.append(f"scripted owner unavailable: {exc}")
            return dict(SILENT)
        said = {"asks": bool(got.get("asks")), "answer": str(got.get("answer", ""))}
        if labels:
            # a conditional answer is no pick, whatever label came with it
            said["pick"] = "" if got.get("conditional") else str(got.get("pick") or "")
            if got.get("conditional"):
                said["conditional"] = True
        return said
