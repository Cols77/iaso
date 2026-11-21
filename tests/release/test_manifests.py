"""SR-457 EX-1/EX-3 (P2): the manifests declare no dependency on the diagram mod, and a missing
diagram mod shows plain text. SR-456 EX-4 (P3): the plugin manifest names where it lives."""

from __future__ import annotations

import json
import re

import pytest

from .conftest_helpers import REPO

PLUGIN_JSON = REPO / "plugin" / ".claude-plugin" / "plugin.json"
MARKET_JSON = REPO / ".claude-plugin" / "marketplace.json"


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.sr("SR-457")
def test_no_manifest_depends_on_the_diagram_mod() -> None:
    plugin, market = _load(PLUGIN_JSON), _load(MARKET_JSON)
    assert "diagram" not in json.dumps(plugin.get("dependencies", []))
    assert "allowCrossMarketplaceDependenciesOn" not in market
    assert "diagram" not in json.dumps(market)


@pytest.mark.sr("SR-457")
def test_the_build_script_no_longer_generates_the_dependency() -> None:
    text = (REPO / "scripts" / "build_plugin.py").read_text(encoding="utf-8")
    assert "diagram@" not in text and "allowCrossMarketplaceDependenciesOn" not in text


@pytest.mark.sr("SR-457")
def test_nothing_in_the_code_or_templates_asks_for_the_diagram_mod() -> None:
    """EX-3: without the mod a diagram stays the plain text (mermaid) of the study body, so no
    shipped file may name the mod or its marketplace."""
    hits = [p.relative_to(REPO).as_posix()
            for base in ("src", "plugin", "scripts")
            for p in (REPO / base).rglob("*")
            if p.is_file() and p.suffix in (".py", ".md", ".json", ".ts", ".tsx", ".sh", ".js")
            and "vendor" not in p.parts and "static" not in p.parts
            and re.search(r"diagram-mod|diagram@|DIAGRAM_MARKETPLACE",
                          p.read_text(encoding="utf-8", errors="ignore"))]
    assert hits == []


@pytest.mark.sr("SR-456")
def test_plugin_json_names_homepage_repository_license_and_keywords() -> None:
    plugin = _load(PLUGIN_JSON)
    for field in ("homepage", "repository", "license", "keywords"):
        assert plugin.get(field), field
    assert plugin["keywords"] and plugin["homepage"].startswith("https://")
