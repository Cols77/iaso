"""A model's answer with a field iaso never reads keeps the rest (hermes-forge5 round 1: a free
model's clarify readback carried an extra "topic" and the whole request check was thrown away)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from iaso.understand import schema

pytestmark = pytest.mark.sr("SR-217")
CLARIFY = json.loads((Path(schema.__file__).parent / "schemas/clarify.json").read_text())


def test_an_unknown_field_is_dropped_and_the_answer_stands() -> None:
    answer = {"intent": "yes", "gap": False, "gaps": [], "readback": {
        "topic": "nlsolve toolkit", "proposal": "Build it", "will": [], "wont": [],
        "assumptions": [], "examples": []}}
    assert schema.problems(answer, CLARIFY)                 # the strict check alone refuses it
    kept = schema.prune(answer, CLARIFY)
    assert "topic" not in kept["readback"] and kept["readback"]["proposal"] == "Build it"
    assert schema.problems(kept, CLARIFY) == schema.problems(
        {**answer, "readback": {k: v for k, v in answer["readback"].items() if k != "topic"}},
        CLARIFY)


def test_a_missing_required_field_still_fails() -> None:
    closed = {"type": "object", "additionalProperties": False, "required": ["a"],
              "properties": {"a": {"type": "string"},
                             "items": {"type": "array", "items": {
                                 "type": "object", "additionalProperties": False,
                                 "properties": {"x": {"type": "string"}}}}}}
    kept = schema.prune({"b": 1, "items": [{"x": "1", "y": 2}]}, closed)
    assert kept == {"items": [{"x": "1"}]}
    assert schema.problems(kept, closed) == ["answer lacks a"]


def test_an_object_of_only_unknown_fields_is_kept_whole_and_refused() -> None:
    answer = {"intent": "yes", "gap": False, "gaps": [], "readback": {"topic": "x", "summary": "y"}}
    kept = schema.prune(answer, CLARIFY)
    assert kept["readback"] == {"topic": "x", "summary": "y"} and schema.problems(kept, CLARIFY)
