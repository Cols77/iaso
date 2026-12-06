"""SR-481 (INT-150): the /iaso command has a ``models`` branch that runs the menu, asks one
question per part through the question tool and saves each answer with ``iaso models set``."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from iaso.hosts.claude_code import install

pytestmark = pytest.mark.sr("SR-481")
TEMPLATE = Path(install.__file__).parent / "templates" / "iaso-command.md"
PLUGIN = Path(__file__).resolve().parents[2] / "plugin" / "commands" / "iaso.md"


def branch(text: str) -> str:
    found = re.search(r"^- `models`.*?(?=^- `|\Z)", text, re.S | re.M)
    assert found, "no `models` branch in the command"
    return " ".join(found.group(0).split())


@pytest.mark.parametrize("path", [TEMPLATE, PLUGIN], ids=["template", "plugin copy"])
def test_ex1_the_models_branch_runs_the_menu_asks_per_part_and_saves_each_answer(
        path: Path) -> None:
    text = branch(path.read_text("utf-8"))
    assert "models menu --json" in text and "models set" in text
    assert "question tool" in text and "at most 4" in text
    assert "recommended" in text and "current" in text
    assert re.search(r"unanswered|left as (it )?is|keeps", text)


def test_the_existing_branches_stay() -> None:
    text = TEMPLATE.read_text("utf-8")
    for name in ("intent", "explain", "review", "debug", "impact", "study"):
        assert re.search(rf"^- `{name}\b", text, re.M), name


def test_codex_reads_the_models_branch_in_its_instruction_block() -> None:
    """Codex has no command file: its AGENTS.md block carries the menu's steps."""
    from iaso.hosts.common import instruction_block

    text = " ".join(instruction_block(["iaso"], "codex", hooks=True).split())
    assert "`/iaso models`" in text and "iaso models menu --json" in text
    assert "question tool" in text and "iaso models set <part> <provider>:<model>" in text
