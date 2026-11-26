"""SR-461: nothing names JEV or TypeSafe as the judge; old settings still load as the new
judge; automatic confirmation is off until the two models are calibrated."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from capture_helpers import run
from judge_stub import DecisionsStub, judge_once

pytestmark = pytest.mark.sr("SR-461")
SRC = Path(__file__).resolve().parents[2] / "src" / "iaso"
OLD = re.compile(r"jev|typesafe", re.IGNORECASE)
# the one place that may name the old settings, to read them as the new judge (EX-2)
LEGACY_SETTINGS = SRC / "legacy_settings.py"


def test_ex1_the_source_and_a_new_repositorys_settings_name_neither(repo: Path) -> None:
    hits = [f"{p.relative_to(SRC)}:{n}" for p in SRC.rglob("*.py") if p != LEGACY_SETTINGS
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
            if OLD.search(line)]
    assert not hits, hits[:10]
    assert not [p for p in SRC.rglob("*") if OLD.search(p.name)]
    assert run(repo, "judge", "status") in (0, 1, 2)
    from iaso.api import open_core

    judgment = open_core(repo).config.judgment
    assert not OLD.search(repr(judgment)), judgment
    assert judgment.backend in ("", "judge")


def test_ex2_old_jev_settings_read_as_the_new_judge(repo: Path, monkeypatch) -> None:
    stub = DecisionsStub()
    (repo / ".iaso" / "config.yaml").write_text(
        "judgment:\n  backend: jev\n  hook_timeout_ms: 2000\n"
        f"  jev: {{provider: openrouter, base_url: '{stub.url}', model: typesafe/jev-1.13}}\n",
        encoding="utf-8")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-test-key-abcdefghij")
    monkeypatch.setenv("HOME", str(repo.parent / "home"))
    from iaso.api import open_core

    assert open_core(repo).config.judgment.backend == "judge"
    judge_once(repo)
    assert stub.models == ["heygen/heygen-decision-1-turbo"]  # the old model name is not used
    stub.close()


def test_existing_user_env_file_is_reused_without_copying_it(repo: Path, monkeypatch) -> None:
    from iaso.judgment import decider

    home = repo.parent / "user-home"
    settings = home / ".config" / "iaso"
    settings.mkdir(parents=True)
    monkeypatch.setattr(decider, "user_config_path", lambda: settings / "judge.json")
    env_file = home / "keys.env"
    env_file.write_text("OPENROUTER_API_KEY=test-openrouter-key\n", encoding="utf-8")
    (settings / "jev.json").write_text(json.dumps({"env_file": str(env_file)}), encoding="utf-8")

    assert decider.key_source(repo, env={}) == "env-file"
    assert decider.resolve_key(repo, env={}) == "test-openrouter-key"
    assert not (settings / "judge.json").exists()

    (settings / "judge.json").write_text("{}", encoding="utf-8")
    assert decider.key_source(repo, env={}) is None


def test_existing_raw_store_reuses_only_an_openrouter_key(repo: Path, monkeypatch) -> None:
    from iaso.judgment import decider

    settings = repo.parent
    monkeypatch.setattr(decider, "user_store_path", lambda: settings / "judge")
    retired = settings / "jev"
    retired.write_text("other-provider-key", encoding="utf-8")
    assert decider.key_source(repo, env={}) is None

    retired.write_text("sk-or-v1-fixture", encoding="utf-8")
    assert decider.key_source(repo, env={}) == "user-store"
    assert decider.key_source(repo, env={}, name="CUSTOM_KEY") is None
    assert not (settings / "judge").exists()


def test_ex3_automatic_confirmation_is_off_until_calibrated(repo: Path, monkeypatch) -> None:
    from capture_helpers import JevStub, use_jev

    from iaso.api import open_core
    from iaso.capture.autoapprove import auto_approve_state

    old = JevStub()                                          # switched on before the change
    use_jev(repo, old, monkeypatch)
    assert run(repo, "config", "auto-approve", "on") == 0
    open_core(repo).log_append("events", "calibration", {
        "backend": "jev", "model_version": "typesafe/jev-1.13", "form": "contradiction",
        "per_kind": {"intent-readback": {"passing": True, "threshold": 0.9}},
    })
    old.close()
    stub = DecisionsStub()
    (repo / ".iaso" / "config.yaml").write_text(
        "judgment:\n  backend: judge\n  hook_timeout_ms: 2000\n"
        f"  judge: {{base_url: '{stub.url}'}}\n", encoding="utf-8")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-test-key-abcdefghij")
    judge_once(repo)
    state = auto_approve_state(open_core(repo))
    assert not state.effective and "calibrat" in state.reason
    assert state.calibrated_version is None
    from iaso.capture.judgecmd import decider_status

    assert "calibrated_version" not in decider_status(open_core(repo))
    stub.close()


def test_confirmation_waits_for_both_models_to_be_calibrated(
        repo: Path, write_record, monkeypatch) -> None:
    from jev_fixtures import owner_decisions
    from judge_stub import HEYGEN, PERPLEXITY, use_judge

    from iaso.api import open_core
    from iaso.capture.autoapprove import auto_approve_state

    stub = DecisionsStub()
    try:
        use_judge(repo, stub, monkeypatch)
        owner_decisions(repo, write_record)
        assert run(repo, "config", "auto-approve", "on") == 0

        run(repo, "judge", "calibrate")
        assert set(stub.models) == {HEYGEN}
        state = auto_approve_state(open_core(repo))
        assert not state.effective and PERPLEXITY in state.reason

        stub.requests.clear()
        run(repo, "judge", "calibrate", "--fallback")
        assert set(stub.models) == {PERPLEXITY}
        assert auto_approve_state(open_core(repo)).effective
    finally:
        stub.close()
