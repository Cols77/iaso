"""SR-460: the band shows which decision model gave the last judgment, and a no-credits line
for HeyGen while Perplexity answers. ``present.json`` (handshake.write_present) carries
``judge_model`` (the model name) and ``judge_notice`` (the no-credits line, "" when none)."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "capture"))
from judge_stub import HEYGEN, PERPLEXITY, DecisionsStub, judge_once, use_judge  # noqa: E402

from iaso.judgment import reuse  # noqa: E402
from iaso.mod import handshake  # noqa: E402

pytestmark = pytest.mark.sr("SR-460")


def band(repo: Path) -> dict:
    parts = types.SimpleNamespace(confirmations=(), cards=())
    ctx = types.SimpleNamespace(root=repo, session_id="s1", extra={"stop_parts": parts})
    return handshake.write_present(ctx, {"turn_start": 1000.0})


def test_ex1_ex2_ex3_the_band_follows_the_judge_through_a_fall_back(
        repo: Path, monkeypatch) -> None:
    out = {"heygen": False}
    stub = DecisionsStub(lambda m: "credits" if m == HEYGEN and out["heygen"] else "ok")
    use_judge(repo, stub, monkeypatch)
    monkeypatch.setattr(reuse, "get", lambda *a, **k: None)     # each one really asks

    judge_once(repo)                                            # EX-1
    data = band(repo)
    assert data["judge_model"] == "HeyGen Decision Turbo" and not data["judge_notice"]

    out["heygen"] = True                                        # EX-2
    judge_once(repo)
    data = band(repo)
    assert data["judge_model"] == "Perplexity Decider V1.3"
    assert "HeyGen has no more credits" in data["judge_notice"]
    assert "Perplexity Decider V1.3" in data["judge_notice"]

    out["heygen"] = False                                       # EX-3
    judge_once(repo)
    data = band(repo)
    assert data["judge_model"] == "HeyGen Decision Turbo" and not data["judge_notice"]
    assert stub.models == [HEYGEN, HEYGEN, PERPLEXITY, HEYGEN]
    stub.close()


def test_the_band_names_perplexity_without_claiming_credits_ran_out(
        repo: Path, monkeypatch) -> None:
    stub = DecisionsStub(lambda model: "down" if model == HEYGEN else "ok")
    try:
        use_judge(repo, stub, monkeypatch)
        judge_once(repo)

        data = band(repo)
        assert data["judge_model"] == "Perplexity Decider V1.3"
        assert data["judge_notice"] == ""
    finally:
        stub.close()
