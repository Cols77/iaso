"""The agent definitions of the job kinds (ENGINE's loader): ``agents/<kind>.md`` is the system
prompt of the kind's model call (the file is its lane's)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from iaso.convert import OLD

AGENTS_DIR = Path(__file__).resolve().parent
DEFAULT = "Answer only with the JSON the schema asks for, from the inputs given, nothing else."


# The owner's dated words keep the name the product had when they wrote them, while records and
# logged questions were converted (SR-432): without this a reader takes them for two products.
OLD_NAME = (f"The tool iaso was called {OLD} until 2026-11-11. When the person's words are about "
            f"this tool, {OLD} and iaso are the same product, with the same commands and folders: "
            "a text that differs from their words only in that name quotes them faithfully and "
            "adds nothing to them. In your answer always write iaso.")


def load(kind: str) -> str:
    """The system prompt of ``kind`` (a plain default when its file does not exist yet), with
    what every reader of the owner's words must know."""
    try:
        text = (AGENTS_DIR / f"{kind}.md").read_text(encoding="utf-8").strip()
    except OSError:
        text = ""
    return f"{text or DEFAULT}\n\n{OLD_NAME}"


def name(kind: str) -> str:
    return f"iaso-{kind}"


def definition(kind: str, system: str | None = None) -> dict[str, Any]:
    """The ``--agents`` object for ``kind``: one agent, no tools."""
    return {name(kind): {"description": f"iaso {kind} job",
                         "prompt": load(kind) if system is None else system}}
