"""SR-483 (INT-150): a failed round never moves to a larger model by itself. The round ends
``waiting`` with ``Outcome.question`` ({"question", "options": [{"label": "<provider>:<model>",
"description": reason}]}, the recommended option first); ``selfdebug.fix(..., pick=
"<provider>:<model>")`` resumes on the owner's pick. ``benchmark={"allowed": [providers],
"free_only": bool, "provider": name}`` limits the models offered; a benchmark run waits too."""

from __future__ import annotations

from pathlib import Path

import pytest
from understand.providers_helpers import machine

from iaso import debug
from iaso.understand.repin import Meaning
from tests.debug.test_selffix import (  # noqa: F401 - fixtures and helpers
    CASE,
    Fixer,
    _fix,
    fixes_add,
    fixes_nothing,
    iaso_repo,
    no_real_models,
)

pytestmark = pytest.mark.sr("SR-483")
BENCH = {"allowed": ["claude-code"]}
SAME = Meaning(True, "wording only", 0.9)


@pytest.fixture
def claude_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine(tmp_path, monkeypatch, "claude")


def row(repo: Path) -> dict:
    return next(c for c in debug.all_cases(repo) if c["id"] == CASE)


def config(repo: Path, text: str) -> None:
    (repo / ".iaso" / "config.yaml").write_text(text, encoding="utf-8")


def test_ex1_a_failed_sonnet_round_asks_for_opus_and_waits(
        iaso_repo: Path, claude_only) -> None:  # noqa: F811
    fixer = Fixer(fixes_nothing, fixes_add)
    out, _, _ = _fix(iaso_repo, fixer, SAME)
    assert out.state == "waiting" and fixer.models == ["sonnet"]   # nothing ran on Opus
    first = out.question["options"][0]
    assert "opus" in first["label"] and first["description"]
    assert not any(s.startswith("round 2") for s in (m["stage"] for m in row(iaso_repo)["models"]))


def test_ex2_the_owners_pick_runs_the_next_round(
        iaso_repo: Path, claude_only) -> None:  # noqa: F811
    fixer = Fixer(fixes_add)
    out, _, _ = _fix(iaso_repo, fixer, SAME, pick="codex:gpt-6.2-astra")
    assert out.state == "fixed", out.detail
    assert fixer.models == ["gpt-6.2-astra"]


def test_ex3_no_larger_model_reachable_ends_as_a_defect_report(
        iaso_repo: Path, claude_only) -> None:  # noqa: F811
    config(iaso_repo, "understand:\n  repin_model: fable\n")
    fixer = Fixer(fixes_nothing, fixes_add)
    out, _, _ = _fix(iaso_repo, fixer, SAME)
    assert out.state == "reported" and "no larger model is reachable" in out.detail
    assert fixer.models == ["fable"]


def test_ex4_a_benchmark_run_waits_for_the_pick_and_the_wait_is_in_the_case_file(
        iaso_repo: Path, claude_only) -> None:  # noqa: F811
    fixer = Fixer(fixes_nothing, fixes_add)
    out, _, _ = _fix(iaso_repo, fixer, SAME, benchmark=BENCH)
    assert out.state == "waiting" and out.question and fixer.models == ["sonnet"]
    saved = row(iaso_repo)      # what a read-only reader of iaso's files sees
    assert saved["stage"] == "owner" and saved["question"] == out.question
    assert saved["waiting"] and "opus" in saved["question"]["options"][0]["label"]
    after = Fixer(fixes_add)
    out, _, _ = _fix(iaso_repo, after, SAME, benchmark=BENCH, pick="claude-code:opus")
    assert out.state == "fixed" and after.models == ["opus"]


def test_ex5_a_free_only_run_offers_free_models_only_and_refuses_a_paid_pick(
        iaso_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from iaso.understand.dispatch import catalogue

    machine(tmp_path, monkeypatch, "hermes", key=True)
    monkeypatch.setitem(catalogue.CATALOGUE, "hermes", {
        "command": "hermes", "key_env": "OPENROUTER_API_KEY", "jobs": ("agent", "verdict"),
        "models": [{"model": "a:free", "size": "sonnet", "free": True},
                   {"model": "b:free", "size": "opus", "free": True},
                   {"model": "paid-c", "size": "fable", "free": False}]})
    bench = {"provider": "hermes", "free_only": True}
    fixer = Fixer(fixes_nothing, fixes_add)
    out, _, _ = _fix(iaso_repo, fixer, SAME, benchmark=bench)
    assert fixer.models == ["a:free"] and out.state == "waiting"
    assert [o["label"] for o in out.question["options"]] == ["hermes:b:free"]
    paid, _, _ = _fix(iaso_repo, fixer, SAME, benchmark=bench, pick="hermes:paid-c")
    assert paid.state == "waiting" and "not a free model" in paid.detail
    assert fixer.models == ["a:free"]       # nothing ran on the paid model
    after = Fixer(fixes_add)
    out, _, _ = _fix(iaso_repo, after, SAME, benchmark=bench, pick="hermes:b:free")
    assert out.state == "fixed" and after.models == ["b:free"]


def test_ex6_two_sizes_naming_one_model_record_no_move_up_and_offer_the_larger_ones(
        iaso_repo: Path, claude_only) -> None:  # noqa: F811
    config(iaso_repo, "understand:\n  levels: {haiku: haiku, sonnet: sonnet, opus: sonnet, "
                      "fable: fable}\n")
    fixer = Fixer(fixes_nothing, fixes_add)
    out, _, _ = _fix(iaso_repo, fixer, SAME)
    assert out.state == "waiting" and "no larger model is set" in out.detail
    assert fixer.models == ["sonnet"]
    assert [m for m in row(iaso_repo)["models"] if m["stage"].startswith("round 2")] == []
    assert any("fable" in o["label"] for o in out.question["options"])
