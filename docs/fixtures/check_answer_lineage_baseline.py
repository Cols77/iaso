"""Run the three report-67b5cbef reproductions against the pre-change checkout.

From the root, with the IASO test environment active:
PYTHONPATH=src:tests python -m pytest -p conftest -o addopts='' \
  -q docs/fixtures/check_answer_lineage_baseline.py

On the baseline each test fails. The assertions express the expected behavior.
"""

from understand.fakes import as_worker
from understand.test_auto_model import _plain_answer, world  # noqa: F401
from understand.test_judge_job import SESSION

from iaso.api import open_core
from iaso.approvals import approval_items
from iaso.confirm import checked
from iaso.hosts.codex.tools import _answers
from iaso.understand.premise import answer_entries


def bind(root, digest, record_id):
    core = open_core(root)
    core.log_append(
        "events",
        "answer-bound",
        {
            "session": "elsewhere",
            "answer": digest,
            "asked": {
                "key": record_id,
                "records": [{"id": record_id, "hash": core.index()[record_id].hash}],
            },
        },
    )


def approve(root, digest, record_id="SR-001"):
    """Exercise new approval replay while historical entries keep their original format."""
    core = open_core(root)
    with as_worker(root, SESSION):
        core.log_append(
            "events",
            "approval",
            {
                "records": approval_items(core, [record_id]),
                "by": "auto-model",
                "prompt_digest": "sha256:x",
                "job": "judge-1",
                "answers": [digest],
                "auto": {"model": "haiku", "confidence": 0.9, "clear": True},
                "answer_lineage": 1,
            },
        )
    return [why for entry, why in checked(open_core(root)) if entry.kind == "approval"]


def test_codex_identical_wording():
    selected = _answers(
        {
            "tool_input": {
                "questions": [{"id": key, "question": "Which setting?"} for key in ("a", "b")]
            },
            "tool_response": {
                "answers": {"a": {"answers": ["First"]}, "b": {"answers": ["Second"]}}
            },
        }
    )
    assert sorted(selected.values()) == ["First", "Second"]


def test_two_bindings(world):  # noqa: F811
    digest = _plain_answer(world, "elsewhere")
    records = ["SR-001", "INT-001"]
    for record_id in records:
        bind(world, digest, record_id)
    core = open_core(world)
    selected = [record_id for record_id in records if answer_entries(core, core.index()[record_id])]
    assert approve(world, digest) == [None]
    assert approve(world, digest, "INT-001") == [None, None]
    assert selected == records


def test_confirmation_cutoff(world):  # noqa: F811
    digest = _plain_answer(world, "elsewhere")
    record_id = "SR-001"
    bind(world, digest, record_id)
    path = world / ".iaso/requirements/SR-001.md"
    original = path.read_text(encoding="utf-8")

    path.write_text(
        original.replace("within two seconds", "within three seconds"), encoding="utf-8"
    )
    core = open_core(world)
    assert [entry.digest for entry in answer_entries(core, core.index()[record_id])] == [digest]
    assert approve(world, digest) == [None]

    path.write_text(original.replace("within two seconds", "within four seconds"), encoding="utf-8")
    core = open_core(world)
    selected = [entry.digest for entry in answer_entries(core, core.index()[record_id])]
    replay = approve(world, digest)
    assert (selected, bool(replay[-1])) == ([], True)
