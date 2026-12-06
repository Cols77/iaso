"""SR-482: the provider catalogue says what the menu offers for each part."""

import pytest

from iaso.understand.dispatch import catalogue

pytestmark = pytest.mark.sr("SR-482")


def _world(monkeypatch, binaries):
    monkeypatch.setattr(catalogue.shutil, "which", lambda b: f"/bin/{b}" if b in binaries else None)


def _providers(result):
    return {o["provider"] for o in result["offered"]}


def _why(result, provider):
    return next(n["reason"] for n in result["not_offered"] if n["provider"] == provider)


def test_ex1_no_key_no_decision_model(monkeypatch):
    _world(monkeypatch, {"claude"})
    got = catalogue.eligible("judge", environ={})
    assert got["offered"] == []
    assert "needs the OpenRouter key" in _why(got, "openrouter")


def test_ex2_codex_not_installed(monkeypatch):
    _world(monkeypatch, {"claude"})
    got = catalogue.eligible("evaluator", environ={}, agent="claude-code")
    assert _providers(got) == {"claude-code"}
    assert "codex is not installed" in _why(got, "codex")


def test_ex3_both_agents_agent_in_use_first(monkeypatch):
    _world(monkeypatch, {"claude", "codex"})
    got = catalogue.eligible("fixer", environ={}, agent="codex")
    assert _providers(got) == {"claude-code", "codex"}
    assert got["offered"][0]["provider"] == "codex" and got["offered"][0]["recommended"]


def test_ex4_new_provider_is_one_entry(monkeypatch):
    _world(monkeypatch, {"gemini"})
    monkeypatch.setitem(catalogue.CATALOGUE, "gemini", {
        "label": "Gemini", "binary": "gemini", "kinds": ("agent", "verdict"),
        "models": (("gemini-pro", "opus", False),)})
    got = catalogue.eligible("fixer", environ={}, agent="gemini")
    assert [o["model"] for o in got["offered"]] == ["gemini-pro"]


def test_ex5_hermes_offered_when_evaluator_can(monkeypatch):
    _world(monkeypatch, {"hermes"})
    monkeypatch.setitem(catalogue.PARTS, "evaluator",
                        {"kind": "agent", "size": "sonnet"})   # the flag dropped
    got = catalogue.eligible("evaluator", environ={"OPENROUTER_API_KEY": "k"}, agent="hermes")
    assert _providers(got) == {"hermes"}
    assert any(o["free"] for o in got["offered"])


def test_ex6_hermes_not_offered_for_evaluator_yet(monkeypatch):
    _world(monkeypatch, {"hermes"})
    got = catalogue.eligible("evaluator", environ={"OPENROUTER_API_KEY": "k"}, agent="hermes")
    assert "hermes" not in _providers(got)
    assert "cannot run through Hermes yet" in _why(got, "hermes")
