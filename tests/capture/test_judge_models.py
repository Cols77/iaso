"""SR-459: the judge asks HeyGen Decision Turbo through OpenRouter, falls back to Perplexity
Decider V1.3 when HeyGen is out of credits or unreachable, and asks HeyGen first every time."""

from __future__ import annotations

from pathlib import Path

import pytest
from judge_stub import HEYGEN, KEY, PERPLEXITY, DecisionsStub, judge_once, use_judge

from iaso.judgment import JudgmentUnavailable

pytestmark = pytest.mark.sr("SR-459")


def test_ex1_heygen_with_credits_is_asked_and_its_verdict_used(repo: Path, monkeypatch) -> None:
    stub = DecisionsStub()
    use_judge(repo, stub, monkeypatch)
    judgment = judge_once(repo)
    assert stub.models == [HEYGEN]
    assert stub.paths == ["/api/alpha/decisions"]
    assert stub.auth == [f"Bearer {KEY}"]
    assert judgment.verdict == "entailed" and judgment.probability == 0.95
    stub.close()


def test_ex1_a_judge_model_the_owner_picked_is_asked_first_and_perplexity_stays_the_fallback(
        repo: Path, monkeypatch) -> None:
    import os

    picked = "some/decider-model"
    stub = DecisionsStub(lambda m: "credits" if m == picked else "ok")
    use_judge(repo, stub, monkeypatch)
    home = Path(os.environ["IASO_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(
        f"understand:\n  parts:\n    judge: {{provider: openrouter, model: {picked}}}\n",
        encoding="utf-8")
    judgment = judge_once(repo)
    assert stub.models == [picked, PERPLEXITY]      # the pick replaces HeyGen, not Perplexity
    assert judgment.verdict == "entailed"
    stub.close()


@pytest.mark.parametrize("failure", ["credits", "down"])
def test_ex2_credits_out_or_unreachable_goes_to_perplexity(
        repo: Path, monkeypatch, failure: str) -> None:
    stub = DecisionsStub(lambda m: failure if m == HEYGEN else "ok")
    use_judge(repo, stub, monkeypatch)
    judgment = judge_once(repo)
    assert stub.models == [HEYGEN, PERPLEXITY]
    assert stub.requests[0]["state"] == stub.requests[1]["state"]  # the same question
    assert stub.auth[0] == stub.auth[1] == f"Bearer {KEY}"         # the one key
    assert judgment.verdict == "entailed"
    stub.close()


def test_ex3_the_next_judgment_asks_heygen_first_again(repo: Path, monkeypatch) -> None:
    out = {"heygen": True}
    stub = DecisionsStub(lambda m: "credits" if m == HEYGEN and out["heygen"] else "ok")
    use_judge(repo, stub, monkeypatch)
    judge_once(repo)
    out["heygen"] = False
    judge_once(repo)
    assert stub.models == [HEYGEN, PERPLEXITY, HEYGEN]
    stub.close()


def test_ex4_neither_answering_says_no_judge_is_reachable(repo: Path, monkeypatch) -> None:
    stub = DecisionsStub(lambda m: "credits" if m == HEYGEN else "down")
    use_judge(repo, stub, monkeypatch)
    with pytest.raises(JudgmentUnavailable):
        judge_once(repo)
    assert stub.models == [HEYGEN, PERPLEXITY]
    stub.close()
