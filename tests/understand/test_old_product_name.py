"""SR-432: the owner's dated words keep the product's old name after a conversion; every reader
of them is told that both names are one product (it took them for two, on DEC-254)."""

from __future__ import annotations

import pytest

from iaso.convert import OLD
from iaso.understand import agents, judge

pytestmark = pytest.mark.sr("SR-432")


@pytest.mark.parametrize("name", sorted(p.stem for p in agents.AGENTS_DIR.glob("*.md")))
def test_every_reader_knows_both_names_are_one_product(name: str) -> None:
    said = agents.load(name)
    assert said.startswith((agents.AGENTS_DIR / f"{name}.md").read_text("utf-8").strip())
    assert f"{OLD} and iaso are the same product" in said


def test_the_judge_evaluation_runs_the_prompt_the_worker_runs() -> None:
    assert judge.system_prompt() == agents.load("judge")
