"""An answer binds to the question the merge check reads, not to a copy the reply reader filed:
the reader files none for a question waiting in another checkout, and an answer given to a
``reply:`` copy closes the real question it duplicates there."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from host.test_answer_rejudge import ASK, answer, world  # noqa: F401
from understand.test_judge_job import SESSION

from iaso.api import open_core
from iaso.contracts import Job
from iaso.understand import files, judge, question

pytestmark = pytest.mark.sr("SR-212")

OPTIONS = [{"label": "Public pages (Recommended)", "effect": "accepted", "consequence": "x"},
           {"label": "Every page", "effect": "change", "consequence": "y"}]
SHOWN = [{"label": "Public pages (Recommended)", "description": "Only those."},
         {"label": "Every page", "description": "All of them."}]
REAL = "Should every page load faster, or only the public ones?"
QUOTED = REAL + " (quoted by the agent)"


def work_copy(repo: Path, tmp_path: Path) -> Path:
    """A work copy whose own judge_questions.json holds the real question."""
    for args in (("add", "-A"), ("commit", "-q", "--no-verify", "-m", "records")):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    wc = tmp_path / "wc"
    subprocess.run(["git", "worktree", "add", "-q", "-b", "feat", str(wc)], cwd=repo,
                   check=True, capture_output=True)
    hash_ = open_core(wc).index()["SR-001"].hash
    files.write_json_atomic(judge.questions_path(wc, "wc"), [{
        "key": judge.question_key(REAL), "job": "judge-0000000000000000", "principle": "pages",
        "records": [{"id": "SR-001", "hash": hash_}], "question": REAL, "header": "Pages",
        "options": SHOWN}])
    return wc


def read_reply(repo: Path, text: str) -> list[dict[str, Any]]:
    job = Job(id="question-0000000000000001", kind="question", session=SESSION,
              schema=question.SCHEMA_ID, inputs={"reply": text})
    question.apply(open_core(repo), job, {"questions": [
        {"question": text, "options": OPTIONS, "records": ["SR-001"], "topic": "pages"}]})
    return [q for q in judge._logged_questions(repo, SESSION)
            if str(q.get("job", "")).startswith("reply:")]


def test_the_reader_files_no_copy_of_a_question_waiting_in_a_work_copy(
        world: Path, tmp_path: Path) -> None:  # noqa: F811
    work_copy(world, tmp_path)
    assert read_reply(world, QUOTED) == []


def test_an_answer_to_a_reply_copy_closes_the_real_question(
        world: Path, tmp_path: Path, hook_input: Any) -> None:  # noqa: F811
    wc = work_copy(world, tmp_path)
    judge.add_question(open_core(world), SESSION, {
        "key": judge.question_key(QUOTED), "job": f"reply:{judge.question_key(QUOTED)}",
        "records": [{"id": "SR-001", "hash": open_core(world).index()["SR-001"].hash}],
        "principle": "speed of pages", "blocking": False, "diagram": False, "reword": False,
        "question": QUOTED, "header": "Question", "options": SHOWN})
    answer(world, hook_input, QUOTED, "Every page")
    assert judge.open_questions(open_core(wc), "wc") == []
