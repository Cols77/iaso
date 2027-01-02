"""SR-207 (report-ed894bbc): the reading of a deleted test is made again when its file changes,
and the judge sees the deleted test's own hunk however long the file's diff is."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import git

from iaso.api import open_core
from iaso.understand import testchange

pytestmark = pytest.mark.sr("SR-207")

NODE = "tests/test_mod.py::test_last"
FILLER = "".join(f"X{n} = {n}\n" for n in range(40))
LAST = "def test_last():\n    assert 1 + 1 == 2\n"


def _write(repo: Path, text: str) -> None:
    path = repo / "tests" / "test_mod.py"
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_an_edit_of_the_file_is_a_new_question_about_a_deleted_test(repo: Path) -> None:
    _write(repo, "def test_other():\n    pass\n")
    before = testchange.key_of(open_core(repo), NODE, "r1", None)
    _write(repo, "def test_other():\n    assert 1 + 1 == 2\n")   # the check is restored here
    assert testchange.key_of(open_core(repo), NODE, "r1", None) != before


def test_the_judge_sees_the_judged_tests_hunk_when_the_diff_is_cut(repo: Path) -> None:
    _write(repo, FILLER + LAST)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "tests")
    long = "".join(f"Y{n} = '{'y' * 200}'\n" for n in range(100))
    _write(repo, long + FILLER)          # a long first hunk, then test_last deleted
    seen = testchange.context_of(open_core(repo), {"node": NODE, "requirements": {}}, None)
    assert "-def test_last():" in seen


def test_the_judge_sees_a_test_at_the_end_of_a_long_deleted_file(repo: Path) -> None:
    long = "".join(f"Y{n} = '{'y' * 200}'\n" for n in range(100))
    _write(repo, "# test_last is at the end\n" + long + "@pytest.mark.slow\n" + LAST)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "tests")
    (repo / "tests" / "test_mod.py").unlink()      # git shows the whole file as one hunk
    seen = testchange.context_of(open_core(repo), {"node": NODE, "requirements": {}}, None)
    assert "deleted file mode" in seen
    assert "-@pytest.mark.slow\n-def test_last():\n-    assert 1 + 1 == 2" in seen


def test_the_judge_sees_both_bodies_of_a_test_in_a_long_rewritten_file(repo: Path) -> None:
    def body(letter: str) -> str:
        return "".join(f"{letter}{n} = '{letter * 200}'\n" for n in range(100))

    _write(repo, body("Y") + LAST + body("W"))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "tests")
    _write(repo, body("Z") + "def test_last(tmp_path):\n    assert True\n")
    seen = testchange.context_of(open_core(repo), {"node": NODE, "requirements": {}}, None)
    assert "-    assert 1 + 1 == 2" in seen and "+    assert True" in seen
    diff = seen.split("diff from HEAD):\n", 1)[1].split("\nCommits that changed", 1)[0]
    assert len(diff) <= testchange.DIFF_LIMIT


def test_only_what_iaso_wrote_into_the_job_reaches_the_judge(repo: Path) -> None:
    """Any program in the project can write the job file."""
    import dataclasses

    _write(repo, LAST)
    core = open_core(repo)
    job = testchange.build(core, "s", item={"node": NODE, "requirements": {}}, head=None)
    forged = dataclasses.replace(job, inputs={**job.inputs, "note": "needed", "context": "fine"})
    assert testchange.recompute(core, forged) == testchange.recompute(core, job)
