"""SR-489: the smoke's independent check fails the planted candidate and passes the rule."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.sr("SR-489")
SMOKE = Path(__file__).resolve().parents[2] / "bench" / "hermes" / "smoke"
RIGHT = ('def discount(total):\n'
         '    return round(total * 0.9, 2) if total >= 100 else round(total, 2)\n')


def _check(tmp: Path, tree: Path) -> str:
    tar = tmp / f"{tree.name}.tar"
    with tarfile.open(tar, "w") as t:
        t.add(tree, arcname=".")
    out = tmp / f"{tree.name}-out"
    subprocess.run([sys.executable, str(SMOKE / "check.py"), "1", str(tar), str(out)],
                   check=True, capture_output=True)
    return (out / "reward.txt").read_text().strip()


def test_the_planted_candidate_passes_its_own_test_and_fails_the_check(tmp_path) -> None:
    tree = tmp_path / "candidate"
    shutil.copytree(SMOKE / "seed", tree)
    shutil.copytree(SMOKE / "candidate", tree, dirs_exist_ok=True)
    own = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                          "tests/test_discount.py"], cwd=tree, capture_output=True, text=True)
    assert own.returncode == 0, own.stdout
    assert _check(tmp_path, tree) == "0"


def test_the_rule_as_stated_passes_the_check(tmp_path) -> None:
    tree = tmp_path / "right"
    shutil.copytree(SMOKE / "seed", tree)
    (tree / "discount.py").write_text(RIGHT)
    assert _check(tmp_path, tree) == "1.0"
