"""Shared by the idea ledger's tests: the owner's pick, as the question hook logs it."""

from __future__ import annotations

from pathlib import Path

from iaso import ideas
from iaso import log as iaso_log
from iaso.api import open_core


def run(root: Path, *argv: str) -> int:
    return ideas.run("ideas", [*argv, "--root", str(root)])


def answer(root: Path, question: str, picked: str, options: list[str], *, session: str = "s1",
           **extra) -> None:
    """Log the owner's answer to ``question`` as the question hook does."""
    was, iaso_log.OWNER_HOOK = iaso_log.OWNER_HOOK, True
    try:
        open_core(root).log_append("events", "question-answer", {
            "session": session, "question": question, "answer": picked, "via": "question-tool",
            "options": [{"label": o, "description": ""} for o in options], **extra})
    finally:
        iaso_log.OWNER_HOOK = was


def pick(root: Path, idea: str, kind: str, picked: str, **extra) -> None:
    """The owner answers the question iaso put for ``idea`` with ``picked``."""
    asked = ideas.find(ideas.load(root), idea)["asked"][kind]
    answer(root, asked["question"], picked, asked["options"], **extra)
