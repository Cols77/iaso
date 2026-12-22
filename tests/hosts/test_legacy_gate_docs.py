"""SR-553 (INT-164): the legacy per-repo gate.sh either gates Bash too or the docs say it does
not; the two copies of gate.sh are one file."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "src" / "iaso" / "hosts" / "claude_code" / "templates" / "gate.sh"
PLUGIN = ROOT / "plugin" / "scripts" / "gate.sh"

pytestmark = pytest.mark.sr("SR-553")


def test_the_two_copies_of_gate_sh_are_identical() -> None:
    assert TEMPLATE.read_bytes() == PLUGIN.read_bytes()


def test_the_legacy_install_either_gates_bash_or_the_docs_say_it_does_not() -> None:
    text = (ROOT / "docs" / "hosts.md").read_text("utf-8")
    says = re.search(r"legacy[^\n]*(only the edit tools|not Bash|does not gate Bash)", text,
                     re.I)
    assert "Bash" in TEMPLATE.read_text("utf-8") or says, "docs/hosts.md is silent on gate.sh"
