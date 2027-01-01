"""report-523e9353, SR-341 EX-6: the owner must not be told a cloud VM or Docker run failed
when the only attempt named was made on this computer."""

# ruff: noqa: F811 - fixtures imported from the sibling test modules
from __future__ import annotations

from pathlib import Path

import pytest
from capture.test_guided_check import root  # noqa: F401
from capture.test_post_merge_reason import _limited

from iaso.api import open_core
from iaso.capture import proof
from iaso.capture.records import CaptureError

pytestmark = pytest.mark.sr("SR-341")


def test_a_local_only_attempt_is_not_put_to_the_owner_as_a_cloud_or_docker_run(
        root: Path) -> None:
    _limited(root)
    try:
        proof.confirm_sandbox_limit(
            open_core(root), "SR-001",
            "ran the check again on this computer only; no cloud VM or Docker run was tried")
        asked = proof.ask_sandbox_exception(open_core(root), "SR-001", "s")["questions"][0]
    except CaptureError:
        return      # refused: nothing untrue reaches the owner
    assert "Docker run could not do it either" not in asked["question"], asked["question"]
