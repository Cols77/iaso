"""SR-453 (P5): per-entry log kinds no other clone reads are ignored and untracked; the kinds
another clone needs stay tracked."""

from __future__ import annotations

import subprocess

import pytest

from .conftest_helpers import REPO

pytestmark = pytest.mark.sr("SR-453")

UNTRACKED_KINDS = ("browser-hello", "mod-hello", "selfdebug-review", "test-run")  # SR-536
TRACKED_KINDS = ("approval", "rejection", "proof-verified", "proof-confirmed",
                 "proof-not-verified", "config")


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True,
                          encoding="utf-8")


def _ignored(kind: str) -> bool:
    return _git("check-ignore", "-q", f".iaso/log/{kind}/20261101T000000.000000Z-aaaaaaaa.json"
                ).returncode == 0


@pytest.mark.parametrize("kind", UNTRACKED_KINDS)
def test_telemetry_kinds_are_ignored_and_not_in_git(kind: str) -> None:
    """EX-1."""
    assert _ignored(kind), f"{kind} is not named by the ignore rules"
    assert _git("ls-files", f".iaso/log/{kind}").stdout.strip() == "", f"{kind} is still tracked"


@pytest.mark.parametrize("kind", TRACKED_KINDS)
def test_kinds_another_clone_needs_stay_tracked(kind: str) -> None:
    assert not _ignored(kind), f"{kind} must stay tracked"


def test_no_tracked_file_is_ignored() -> None:
    """EX-4."""
    result = _git("ls-files", "-ci", "--exclude-standard", ".iaso")
    assert result.returncode == 0
    assert result.stdout.strip() == ""


def test_the_ignore_rules_live_in_the_records_folder() -> None:
    rules = (REPO / ".iaso" / ".gitignore").read_text(encoding="utf-8")
    for kind in UNTRACKED_KINDS:
        assert f"log/{kind}" in rules
