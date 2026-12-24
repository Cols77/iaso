"""The question tool's names. The benchmark's headless agent has a stand-in (DEC-407):
``STAND_IN_TOOL``, answered by the scripted owner and flagged by ``STAND_IN_ENV``; every hook
treats a call to it as a call of ``AskUserQuestion``. The judge's questions refuse no call
(SR-378)."""

from __future__ import annotations

import os

# DEC-407: the question tool of a headless benchmark run (``iaso.evaluate.ask_server``)
STAND_IN_SERVER = "iaso_ask"
STAND_IN_NAME = "ask_owner"
STAND_IN_TOOL = f"mcp__{STAND_IN_SERVER}__{STAND_IN_NAME}"
STAND_IN_ENV = "IASO_STAND_IN_ASK"
QUESTION_TOOLS = ("AskUserQuestion", STAND_IN_TOOL)


def question_tools() -> tuple[str, ...]:
    """The tools that ask the owner here: the stand-in only in the evaluator's stand-in
    session; anywhere else an agent could register a tool of that name itself (SR-210,
    report-d39d9c87)."""
    return QUESTION_TOOLS if os.environ.get(STAND_IN_ENV) == "1" else QUESTION_TOOLS[:1]
