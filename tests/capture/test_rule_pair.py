"""The decision model's own question for two requirements, and for a link's requirement."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from capture_helpers import record_text

from iaso.api import open_core
from iaso.awareness.early import check_live_rows
from iaso.judgment import decider
from iaso.judgment.model import JudgmentAnswer, make_record
from iaso.judgment.tiers import Thresholds
from iaso.understand import repin


def _backend(core: Any, stay: float, clash: float) -> Any:
    """A decision model that answers the two-rule question with these probabilities."""
    made = decider.DeciderBackend(core, SimpleNamespace(), model="m", validated_against=None,
                                  thresholds=Thresholds())
    p = {"both stay": stay, "clash": clash, "duplicate": round(1 - stay - clash, 6)}
    made.asked = []

    def ask(questions: Any, prefix: str, paths: Any = (), *, hint: bool = False) -> Any:
        made.asked.append(prefix)
        request = made._request(questions, prefix)
        top = max(p, key=p.get)
        return make_record(request, outcome="ok", resolved_version="m",
                           timestamp="2027-01-01T00:00:00Z",
                           answers={"contradiction": JudgmentAnswer("choice", top, p, p[top],
                                                                    "native")})
    made._ask = ask
    return made


@pytest.mark.sr("SR-237")
@pytest.mark.parametrize(("stay", "clash", "said"), [
    (0.95, 0.03, None), (0.2, 0.7, "contradicts"), (0.6, 0.05, "overlaps"),
    (0.01, 0.02, "overlaps"), (0.85, 0.05, "unsure")])
def test_a_new_rule_is_read_against_the_earlier_one_in_its_place(
        repo: Path, write_record, stay: float, clash: float, said: str | None) -> None:
    write_record(repo, record_text("SR-001", "a club bill is capped at 500",
                                   statement="The monthly club bill of a member is capped at "
                                             "500 euros."))
    write_record(repo, record_text("SR-002", "a club bill has no cap",
                                   statement="The monthly club bill of a member has no cap "
                                             "in euros."))
    backend = _backend(open_core(repo), stay, clash)
    rows = check_live_rows(open_core(repo), ["SR-002"], backend=backend, note=True)
    (shown,) = backend.asked
    assert shown.index("capped at 500 euros") < shown.index("NEW RULE") < shown.index("no cap")
    if said is None:
        assert rows == []
    elif said == "unsure":      # a doubt is the agent's to settle, no question for the owner
        assert rows[0][0].startswith("SR-002 may change what SR-001 says")
    else:
        assert "ask the owner now" in rows[0][0] and f"SR-002 {said} SR-001" in rows[0][0]


@pytest.mark.sr("SR-706")
def test_where_questions_only_warn_a_clash_the_request_settles_is_not_asked(
        repo: Path, write_record) -> None:
    """Tried by hand, 2027-01-01: "take the export button off" still said "ask the owner now"."""
    from iaso import levels

    write_record(repo, record_text("SR-001", "the page has an export button",
                                   statement="The report page shows an export button."))
    write_record(repo, record_text("SR-002", "the page has no export button",
                                   statement="The report page shows no export button."))

    def said() -> str:
        core = open_core(repo)
        return check_live_rows(core, ["SR-002"], backend=_backend(core, 0.02, 0.96),
                               note=True)[0][0]

    assert "ask the owner now" in said()        # the questions block: the owner is asked
    path = levels.machine_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("preset: trial\n", encoding="utf-8")
    levels.forget()
    line = said()
    assert "ask the owner now" not in line and "from the owner's request" in line
    assert "SR-002 contradicts SR-001 (the page has an export button" in line


@pytest.mark.sr("SR-722")
def test_the_worst_sentence_decides_and_none_is_left_out() -> None:
    seen: list[str] = []

    class Backend:
        def _ask(self, questions: Any, prefix: str) -> Any:
            assert len(questions) <= repin.SENTENCES_MAX
            seen.extend(q.instructions for _, q in questions)
            return SimpleNamespace(answers={n: SimpleNamespace(
                value=0.7 if "case 30" in q.instructions else 0.01) for n, q in questions})

    text = "SR-001: Title\nFirst rule. Second rule.\n" + "\n".join(
        f"EX-{n}: given case {n}, when it runs, then it holds" for n in range(1, 31)) + (
        "\n\nThis link is for example EX-2: read a change at this link against that example.")
    assert repin.decider_probability(Backend(), "p", text) == pytest.approx(0.3)
    assert len(seen) == 32 and "First rule." in seen[0] and "Second rule." in seen[1]


@pytest.mark.sr("SR-722")
def test_a_sentence_is_asked_on_its_own_whatever_it_starts_with() -> None:
    text = ("SR-001: Title\niaso keeps the total. iaso never rounds it, e.g. in a report. "
            "label() names it; `total` stays. \"Gross\" is refused.\nEX-1: given a, when b, then c")
    assert repin.sentences(text) == [
        "iaso keeps the total.", "iaso never rounds it, e.g. in a report.",
        "label() names it; `total` stays.", '"Gross" is refused.', "EX-1: given a, when b, then c"]
