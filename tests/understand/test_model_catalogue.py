"""SR-482 (INT-150): the provider catalogue and ``eligible(part)``. PATH and the environment are
faked; no model runs. The module is ``iaso.understand.dispatch.catalogue``:

- ``CATALOGUE[provider]`` = {"command": binary or None, "key_env": env var or None,
  "models": [{"model", "size", "free"}], "jobs": ("agent" and/or "verdict")}
- ``PARTS[part]`` = {"job": "agent" | "verdict", "size": level, ...}; parts: judge, reader,
  repin, diagnose (verdict or agent jobs), fixer, evaluator
- ``EVALUATOR_VIA_HERMES``: the one capability flag (False until report-b58c2a9d is fixed)
- ``eligible(part, agent=None)`` -> {"offered": [{"provider", "model", "size", "free",
  "recommended", "reason"}], "not_offered": [{"provider", "reason"}]}; the agent in use first,
  the recommended entry first with a one-line reason."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso.understand.dispatch import catalogue
from understand.providers_helpers import machine

pytestmark = pytest.mark.sr("SR-482")
KEY = "OPENROUTER_API_KEY"


def providers_of(result: dict, key: str = "offered") -> list[str]:
    return [e["provider"] for e in result[key]]


def test_ex1_no_key_the_judge_offers_nothing_and_says_it_needs_the_openrouter_key(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine(tmp_path, monkeypatch, "claude")
    got = catalogue.eligible("judge", agent="claude-code")
    assert got["offered"] == []
    assert any("OpenRouter key" in e["reason"] for e in got["not_offered"])


def test_ex2_no_codex_only_claude_models_and_codex_named_not_installed(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine(tmp_path, monkeypatch, "claude")
    got = catalogue.eligible("evaluator", agent="claude-code")
    assert got["offered"] and set(providers_of(got)) == {"claude-code"}
    codex = next(e for e in got["not_offered"] if e["provider"] == "codex")
    assert "not installed" in codex["reason"]


def test_ex3_both_agents_offer_both_with_the_agent_in_use_first(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine(tmp_path, monkeypatch, "claude", "codex")
    for agent, other in (("claude-code", "codex"), ("codex", "claude-code")):
        got = catalogue.eligible("fixer", agent=agent)
        assert {agent, other} <= set(providers_of(got))
        assert providers_of(got)[0] == agent
        first = got["offered"][0]
        assert first["recommended"] is True and first["reason"] and "\n" not in first["reason"]


def test_ex4_one_more_entry_adds_a_provider_to_the_parts_it_can_run(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine(tmp_path, monkeypatch, "claude", "gemini")
    monkeypatch.setitem(catalogue.CATALOGUE, "gemini", {
        "command": "gemini", "key_env": None, "jobs": ("agent",),
        "models": [{"model": "gemini-3-pro", "size": "opus", "free": False}]})
    assert "gemini-3-pro" in [e["model"] for e in catalogue.eligible("fixer")["offered"]]
    assert "gemini" not in providers_of(catalogue.eligible("judge"))


def test_ex5_hermes_with_the_key_offers_free_openrouter_models_for_the_evaluator(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine(tmp_path, monkeypatch, "hermes", key=True)
    monkeypatch.setattr(catalogue, "EVALUATOR_VIA_HERMES", True)
    got = catalogue.eligible("evaluator", agent="hermes")
    free = [e for e in got["offered"] if e["provider"] == "hermes" and e["free"]]
    assert free and all(e["model"].endswith(":free") for e in free)
    assert "claude-code" not in providers_of(got)


def test_ex6_hermes_is_not_offered_for_the_evaluator_until_it_can_run_there(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine(tmp_path, monkeypatch, "hermes", key=True)
    monkeypatch.setattr(catalogue, "EVALUATOR_VIA_HERMES", False)
    got = catalogue.eligible("evaluator", agent="hermes")
    assert "hermes" not in providers_of(got)
    hermes = next(e for e in got["not_offered"] if e["provider"] == "hermes")
    assert "cannot run through Hermes yet" in hermes["reason"]
    # the same Hermes still serves a part that can run there
    assert "hermes" in providers_of(catalogue.eligible("fixer", agent="hermes"))
