"""Who gave a verdict on whether a record is supported by the owner's words (SR-182).

Every verdict is the judge model's (``by == "model"``) since the owner's choice of 2027-01-01
("Haiku alone"). Older ones may be the decision model's (``by == "judge"``) and stay as logged."""

from __future__ import annotations

DECIDER = "judge"
MODEL = "model"
BY = (DECIDER, MODEL)
