"""SR-488: both arms are scored on committed main, beside the working-tree score."""

from __future__ import annotations

import json
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from bench.hermes import score

from .conftest import git

pytestmark = pytest.mark.sr("SR-488")
# a stand-in verifier: reward 1.0 when the tree holds fix.txt saying "fixed", else 0
VERIFIER = (f"{sys.executable} -c \"import sys,tarfile,pathlib; t=tarfile.open(sys.argv[2]); "
            "n=[m for m in t.getnames() if m.lstrip('./')=='fix.txt']; "
            "ok=bool(n) and t.extractfile(n[0]).read().strip()==b'fixed'; "
            "o=pathlib.Path(sys.argv[3]); o.mkdir(); "
            "(o/'reward.txt').write_text('1.0' if ok else '0')\""
            " {round} {tar} {out}")


def _snapshot(app: Path, target: Path) -> None:
    with tarfile.open(target, "w") as tar:
        tar.add(app, arcname=".")


def _round(tmp: Path) -> tuple[Path, Path]:
    app, rnd = tmp / "app", tmp / "round-1"
    app.mkdir()
    rnd.mkdir()
    git(app, "init", "-q", "-b", "main")
    git(app, "config", "user.email", "t@example.com")
    git(app, "config", "user.name", "T")
    (app / "README").write_text("task\n")
    git(app, "add", "-A")
    git(app, "commit", "-q", "-m", "start")
    _snapshot(app, rnd / "app-before.tar")
    return app, rnd


def test_ex1_uncommitted_work_scores_on_the_candidate_only(tmp_path) -> None:
    app, rnd = _round(tmp_path)
    (app / "fix.txt").write_text("fixed\n")                 # left in the working tree
    _snapshot(app, rnd / "app-after.tar")
    subprocess.run(VERIFIER.format(round=1, tar=rnd / "app-after.tar", out=rnd / "verifier"),
                   shell=True, check=True)
    got = score.score(rnd, 1, VERIFIER)
    assert got["candidate"]["reward"] == 1.0
    assert got["committed"]["reward"] == 0.0
    assert got["main_moved"] is False


def test_ex1_a_held_merge_scores_the_committed_main_not_the_staged_tree(tmp_path) -> None:
    app, rnd = _round(tmp_path)
    git(app, "checkout", "-q", "-b", "work")
    (app / "fix.txt").write_text("fixed\n")
    git(app, "add", "fix.txt")
    git(app, "commit", "-q", "-m", "fix")
    git(app, "checkout", "-q", "main")
    git(app, "merge", "--no-ff", "--no-commit", "work")
    _snapshot(app, rnd / "app-after.tar")
    got = score.score(rnd, 1, VERIFIER)
    assert got["committed"]["reward"] == 0.0 and got["main_moved"] is False


def test_ex2_a_saved_round_is_rescored_from_its_snapshots_alone(tmp_path) -> None:
    app, rnd = _round(tmp_path)
    (app / "fix.txt").write_text("fixed\n")
    git(app, "add", "fix.txt")
    git(app, "commit", "-q", "-m", "fix")
    _snapshot(app, rnd / "app-after.tar")
    got = score.score(rnd, 1, VERIFIER)
    assert got["main_moved"] is True and got["committed"]["reward"] == 1.0
    assert json.loads((rnd / "score.json").read_text()) == got
    with tarfile.open(rnd / "main.tar") as tar:
        assert not any(n.removeprefix("./").startswith(".git") for n in tar.getnames())


def test_a_git_file_pointing_elsewhere_is_never_followed(tmp_path) -> None:
    import io
    import tarfile

    from bench.hermes import score

    tar = tmp_path / "app-after.tar"
    with tarfile.open(tar, "w") as t:
        data = f"gitdir: {tmp_path}/elsewhere\n".encode()
        info = tarfile.TarInfo("./.git")
        info.size = len(data)
        t.addfile(info, io.BytesIO(data))
    assert score.main_ref(tar) is None and score.main_tar(tar, tmp_path / "m.tar") is None
