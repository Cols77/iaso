"""SR-602: the design presentation's note writer and reviewer ship as plugin subagents."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _build():
    script = REPO / "scripts" / "build_plugin.py"
    spec = importlib.util.spec_from_file_location("build_plugin", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_both_agents_ship_rendered_with_valid_frontmatter():
    build = _build()
    agents = {p.name: text for p, text in build.text_files().items() if p.parent.name == "agents"}
    assert set(agents) == {"concept-note-writer.md", "design-brief-reviewer.md"}
    for name, text in agents.items():
        head = text.split("---")[1]
        assert re.search(rf"^name: {name[:-3]}$", head, re.M)
        assert re.search(r"^model: sonnet$", head, re.M)  # the owner's default for agents
        assert "{iaso}" not in text
        assert "When to invoke" in text


def test_reviewer_cannot_edit():
    agents = REPO / "src/iaso/hosts/claude_code/templates/agents"
    text = (agents / "design-brief-reviewer.md").read_text()
    tools = re.search(r"^tools: (.*)$", text, re.M).group(1)
    assert "Write" not in tools and "Edit" not in tools
