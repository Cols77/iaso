"""An answer of the owner is never lost on its way to the judge: one attached to a record whose
text did not change is judged, one given about a branch's version is judged in that branch's work
copy, and "supported but not clear" with an answer on file never ends in silence. The judge model
is a stub."""

from __future__ import annotations

import importlib
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from host.test_answer_rejudge import ASK, answer, judge_jobs
from understand.fakes import FakeDispatcher
from understand.test_cascade_fast_track import approvals, judged, write
from understand.test_judge_cascade import StubJev
from understand.test_judge_job import MESSAGE, SESSION, log_prompt, requirement_text

from iaso.api import open_core
from iaso.capture.capture import capture
from iaso.commands import GITIGNORE_LINES
from iaso.contracts import JobError, JobResult
from iaso.understand import (
    cmd_clarify,
    files,
    hooks,
    jobs,
    judge,
    ledger,
    premise,
    queue,
    worker,
)

world = importlib.import_module("host.test_answer_rejudge").world

DOUBT = "Whether the two seconds count on a phone."


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def _statement(root: Path, text: str, write_record: Any) -> None:
    write_record(root, requirement_text(
        1, "Pages load in two seconds", text, intent=1,
        examples=(("a public page", "it is requested", "it loads within 2 seconds"),)))


def _branch(world: Path, tmp_path: Path) -> Path:
    _git(world, "add", "-A")
    _git(world, "commit", "-q", "--no-verify", "-m", "records")
    tree = tmp_path / "branch"
    _git(world, "worktree", "add", "-q", "-b", "feat", str(tree))
    return tree


def _asked_on(root: Path, hash_: str, branch: str = "feat") -> None:
    """The open question ``root`` holds about SR-001 at ``hash_``, asked on ``branch``."""
    files.write_json_atomic(judge.questions_path(root, SESSION), [
        {"key": judge.question_key(ASK), "job": "judge-0000000000000000", "scope": "targeted",
         "branch": branch, "records": [{"id": "SR-001", "hash": hash_}], "question": ASK,
         "header": "Pages",
         "options": [{"label": "Public pages (Recommended)", "description": "Only those."},
                     {"label": "Every page", "description": "All of them."}]}])


def _notes(root: Path) -> str:
    path = files.session_dir(root, SESSION) / "agent_notes.json"
    return json.dumps(files.read_json(path) or [])


def _says(clear: bool = False, reason: str = DOUBT) -> FakeDispatcher:
    return FakeDispatcher({"judge": {"verdicts": [
        {"id": "SR-001", "verdict": "supported", "confidence": 0.6, "beyond": [],
         "contradicts": [], "clear": clear, "reason": reason}]}})


def _round(root: Path, **said: Any) -> Any:
    _, _, applied = judged(open_core(root), ["SR-001"], None, _says(**said))
    write(root, applied)
    return applied


def _plain(root: Path, text: str = "Public pages, as written") -> str:
    """The owner's answer to a question of the agent's own, tied to no record."""
    return open_core(root).log_append("events", "question-answer", {
        "session": SESSION, "via": "question-tool", "lineage": 1,
        "request": log_prompt(root, MESSAGE), "point": "pages", "question_id": "own-q",
        "question": "Is the rule right as written?", "answer": text, "purpose": "intent",
        "asked": {"key": "own-q", "scope": "unresolved", "records": []}}).digest


def _raised_in(root: Path) -> Any:
    """The question a judge job run in ``root`` raises about its SR-001."""
    core = open_core(root)
    judge.apply(core, judge.build(core, SESSION, records=["SR-001"]), {
        "verdicts": [{"id": "SR-001", "verdict": "beyond", "confidence": 0.5,
                      "beyond": ["phones"], "contradicts": [], "clear": False}],
        "questions": [{"question": ASK, "header": "Pages", "records": ["SR-001"],
                       "principle": "which pages", "recommended_reason": "it is what you said",
                       "options": [{"label": "Public pages", "consequence": "Only those."},
                                   {"label": "Every page", "consequence": "All of them."}]}]})
    [question] = judge.open_questions(open_core(root), SESSION)
    return question


def _reader(monkeypatch: pytest.MonkeyPatch) -> None:
    """The model that reads a typed reply takes it as an answer to the question."""
    monkeypatch.setattr("iaso.understand.dispatch.configured", lambda *a, **k: FakeDispatcher(
        script=lambda job: {"entries": [
            {"id": q["id"], "hash": "", "answer": "change", "option": None, "change": None,
             "asks_back": False, "evidence": job.inputs["message"]["text"], "confidence": 0.95}
            for q in job.inputs.get("questions") or ()]}))


def _pick(root: Path, hook_input: Any, question: Any, picked: str) -> None:
    answer(root, hook_input, question["question"], picked, options=question["options"])


def _attach(root: Path, source: str, record: str = "SR-001") -> Any:
    core = open_core(root)
    same = core.index()[record].fields["statement"]
    return capture(core, {
        "intent": "INT-001", "updates": [{"id": record, "statement": same}],
        "answer_links": [{"source": source, "target": record, "point": "pages"}],
    }, prompt_digest=log_prompt(root, MESSAGE))


# ---- 1. an answer attached to an unchanged record ------------------------------------------


def test_a_newly_attached_answer_sends_the_unchanged_record_to_the_judge(world: Path) -> None:
    source = _plain(world)
    result = _attach(world, source)
    assert result.updated == ()                       # the record's text did not change
    [job] = judge_jobs(world)
    [entry] = job.inputs["records"]
    assert entry["id"] == "SR-001"
    assert source in [a["digest"] for a in entry["premise"]["answers"]]
    _attach(world, source)                            # the same answer again: judged once
    assert len(judge_jobs(world)) == 1


# ---- 2. the version the owner was asked about ----------------------------------------------


def test_an_answer_about_a_branchs_version_is_judged_in_that_work_copy(
        world: Path, hook_input: Any, write_record: Any, tmp_path: Path) -> None:
    tree = _branch(world, tmp_path)
    _statement(tree, "Public pages load within two seconds on a phone too", write_record)
    _asked_on(tree, open_core(tree).index()["SR-001"].hash)
    answer(world, hook_input, ASK, "Every page")       # the session's hooks run in main
    assert judge_jobs(world) == []
    [job] = judge_jobs(tree)
    [entry] = judge.recompute(open_core(tree), job)["records"]
    assert entry["hash"] == open_core(tree).index()["SR-001"].hash
    assert [a["answer"] for a in entry["premise"]["answers"]] == ["Every page"]


def test_an_answer_whose_work_copy_is_gone_is_said_and_judges_no_other_version(
        world: Path, hook_input: Any, write_record: Any, tmp_path: Path) -> None:
    tree = _branch(world, tmp_path)
    _statement(tree, "Public pages load within two seconds on a phone too", write_record)
    question = _raised_in(tree)
    _git(world, "worktree", "remove", "--force", str(tree))     # the branch is kept
    _pick(world, hook_input, question, "Every page")
    assert judge_jobs(world) == []
    assert "SR-001" in _notes(world) and "feat" in _notes(world)


@pytest.mark.parametrize("checked", ["before the answer", "after it"])
def test_an_answer_to_the_agents_wording_finds_the_question_of_a_gone_work_copy(
        world: Path, hook_input: Any, write_record: Any, tmp_path: Path, checked: str) -> None:
    tree = _branch(world, tmp_path)
    _statement(tree, "Public pages load within two seconds on a phone too", write_record)
    question, worded = _raised_in(tree), "Which pages should get faster?"
    judge.reword(open_core(world), SESSION, [question["key"]], worded, "Pages",
                 question["options"])
    _git(world, "worktree", "remove", "--force", str(tree))
    [wording] = judge.reworded(world, SESSION)
    if checked == "before the answer":
        judge.bind_checked(open_core(world), SESSION, wording["key"])
    _pick(world, hook_input, {**question, "question": worded}, "Every page")
    if checked == "after it":
        judge.bind_checked(open_core(world), SESSION, wording["key"])
    assert judge_jobs(world) == []
    assert "SR-001" in _notes(world) and "feat" in _notes(world)


@pytest.mark.parametrize("since", ["as asked", "reworded", "removed"])
def test_an_answer_about_a_detached_work_copys_version_is_judged_there(
        world: Path, hook_input: Any, write_record: Any, tmp_path: Path, since: str) -> None:
    tree = _branch(world, tmp_path)
    _git(tree, "checkout", "-q", "--detach")
    _statement(tree, "Public pages load within two seconds on a phone too", write_record)
    question = _raised_in(tree)
    if since == "reworded":
        _statement(tree, "Public pages load within two seconds, phones too", write_record)
    elif since == "removed":
        _git(world, "worktree", "remove", "--force", str(tree))
    _pick(world, hook_input, question, "Every page")
    assert judge_jobs(world) == []
    assert len(judge_jobs(tree)) == (since != "removed")
    assert ("SR-001" in _notes(world)) == (since == "removed")


def test_this_checkout_is_found_when_git_cannot_name_its_branch(
        world: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.awareness import gitfiles

    branch = gitfiles.current(world).branch
    monkeypatch.setattr(judge, "_branch_of", lambda root: "")
    judge._queue_answered(open_core(world), SESSION, [
        {"id": "SR-001", "hash": "sha256:" + "0" * 64, "branch": branch}], ["sha256:1"])
    assert len(judge_jobs(world)) == 1 and "SR-001" not in _notes(world)


def test_an_answer_that_cannot_be_queued_in_the_work_copy_is_said(
        world: Path, hook_input: Any, write_record: Any, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch) -> None:
    tree = _branch(world, tmp_path)
    _statement(tree, "Public pages load within two seconds on a phone too", write_record)
    question = _raised_in(tree)

    def refuse(core: Any, job: Any) -> None:
        raise PermissionError("read-only")
    monkeypatch.setattr("iaso.understand.queue.enqueue", refuse)
    _pick(world, hook_input, question, "Every page")
    assert "SR-001" in _notes(world) and "read-only" in _notes(world)


def test_a_judge_job_that_failed_in_the_work_copy_is_retried_from_main(
        world: Path, hook_input: Any, write_record: Any, tmp_path: Path) -> None:
    """At the next message, by the prompt hook; that copy's other jobs are left alone."""
    tree = _branch(world, tmp_path)
    _statement(tree, "Public pages load within two seconds on a phone too", write_record)
    _pick(world, hook_input, _raised_in(tree), "Every page")
    [job] = judge_jobs(tree)
    other = files.make_job("clarify", SESSION, "clarify.v1", {"n": 1}, created=job.created)
    files.write_json_atomic(jobs.job_path(tree, SESSION, other.id), files.job_to_json(other))
    for failed in (job, other):
        jobs.write_result(tree, SESSION, JobResult(
            job=failed.id, status="error", finished="2026-01-01T00:00:00Z",
            error=JobError(step="dispatch", message="no answer within 120 seconds")))
        ledger.record(tree, SESSION, failed.id)              # the worker wrote it
    assert len(queue.failures(open_core(tree), SESSION)) == 2
    hooks.on_prompt(SimpleNamespace(root=world, session_id=SESSION), open_core(world), None)
    assert [f.job for f in queue.failures(open_core(tree), SESSION)] == [other.id]


def test_what_a_job_in_a_work_copy_says_reaches_the_session_in_main(
        world: Path, tmp_path: Path) -> None:
    tree = _branch(world, tmp_path)
    files.write_json_atomic(files.session_dir(world, SESSION) / "host.json", {})
    worker.say(tree, SESSION, "iaso: said by a job there")
    assert "said by a job there" in _notes(world)
    worker.say(tree, "another", "iaso: a session no checkout hosts")
    assert (files.session_dir(tree, "another") / "agent_notes.json").exists()


def test_an_answer_about_a_version_this_checkout_holds_too_is_judged_here(
        world: Path, hook_input: Any, tmp_path: Path) -> None:
    tree = _branch(world, tmp_path)
    _asked_on(world, open_core(world).index()["SR-001"].hash)
    answer(world, hook_input, ASK, "Every page")
    assert len(judge_jobs(world)) == 1 and judge_jobs(tree) == []


# ---- 3. supported, not clear, with an answer on file ---------------------------------------


def test_supported_but_not_clear_asks_once_with_the_answer_and_the_doubt(
        world: Path, hook_input: Any) -> None:
    _attach(world, _plain(world))
    assert approvals(_round(world)) == []
    [question] = judge.open_questions(open_core(world), SESSION)
    assert "Public pages, as written" in question["question"] and DOUBT in question["question"]
    assert "SR-001" not in question["question"]
    yes = question["options"][0]["label"]
    answer(world, hook_input, question["question"], yes, options=question["options"])
    # the same version again: iaso's own question is answered, so it is not asked twice
    applied = _round(world)
    assert approvals(applied) == []
    assert judge.open_questions(open_core(world), SESSION) == []
    assert "SR-001" in _notes(world) and DOUBT in _notes(world)    # and never silent


def test_a_doubt_the_judge_does_not_name_is_asked_at_once_too(world: Path) -> None:
    _attach(world, _plain(world))
    _round(world, reason="")
    [question] = judge.open_questions(open_core(world), SESSION)
    assert "Public pages, as written" in question["question"]


def test_one_yes_is_about_one_record_only(
        world: Path, hook_input: Any, write_record: Any) -> None:
    write_record(world, requirement_text(
        2, "Old backups are deleted", "Old backups are deleted every week", intent=1,
        examples=(("an old backup", "a week passes", "it is deleted"),)))
    source, ids = _plain(world), ["SR-001", "SR-002"]
    for i in ids:
        _attach(world, source, i)
    _, _, applied = judged(open_core(world), ids, None, FakeDispatcher({"judge": {"verdicts": [
        {"id": i, "verdict": "supported", "confidence": 0.6, "beyond": [], "contradicts": [],
         "clear": False, "reason": DOUBT} for i in ids]}}))
    write(world, applied)
    asked = judge.open_questions(open_core(world), SESSION)
    assert len(cmd_clarify._by_principle(asked)) == 2          # each is shown to the owner
    first = next(q for q in asked if q["records"][0]["id"] == "SR-001")
    _pick(world, hook_input, first, first["options"][0]["label"])
    [left] = judge.open_questions(open_core(world), SESSION)
    assert left["records"][0]["id"] == "SR-002"
    [entry] = judge.entries_for(open_core(world), ["SR-002"])
    assert [a["digest"] for a in entry["premise"]["answers"]] == [source]


def test_a_reply_in_the_owners_own_words_is_not_asked_about_again(
        world: Path, hook_input: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _reader(monkeypatch)
    _attach(world, _plain(world))
    _round(world)
    [question] = judge.open_questions(open_core(world), SESSION)
    _pick(world, hook_input, question, "Yes, that is what I want, phones too")
    assert judge.open_questions(open_core(world), SESSION) == []
    _round(world)
    assert judge.open_questions(open_core(world), SESSION) == []
    assert "SR-001" in _notes(world)


def test_each_reworded_version_still_not_clear_is_asked_about(
        world: Path, hook_input: Any, write_record: Any) -> None:
    _attach(world, _plain(world))
    for text in ("Public pages load within two seconds",
                 "Public pages load within two seconds, phones included",
                 "Public pages load within two seconds, phones and tablets included"):
        _statement(world, text, write_record)
        _round(world)
        [question] = judge.open_questions(open_core(world), SESSION)
        assert question["records"][0]["hash"] == open_core(world).index()["SR-001"].hash
        assert '"Public pages, as written"' in question["question"]   # not the last plain yes
        _pick(world, hook_input, question, question["options"][0]["label"])


def test_an_answer_that_corrects_an_agreed_record_goes_back_to_the_agent(world: Path) -> None:
    _attach(world, _plain(world))
    _, _, applied = judged(open_core(world), ["SR-001"], None, FakeDispatcher({"judge": {
        "verdicts": [{"id": "SR-001", "verdict": "supported", "confidence": 0.6, "beyond": [],
                      "contradicts": [], "clear": False, "answer_corrects": True}]}}))
    assert approvals(applied) == [] and "SR-001" in _notes(world)


def test_an_attached_answer_alone_opens_no_shortcut_past_the_judge_model(world: Path) -> None:
    """The decision model's score approves by itself only after a question iaso asked, or with
    the owner's switch on: an answer an agent attached, here about something else, is neither."""
    _attach(world, _plain(world, "later"))
    model = _says()
    _, _, applied = judged(open_core(world), ["SR-001"], StubJev(0.96), model)
    assert approvals(applied) == [] and len(model.jobs) == 1


def test_a_yes_an_agent_attached_never_approves_by_itself(world: Path) -> None:
    _attach(world, _plain(world, "Yes, as written"))
    assert approvals(_round(world)) == []
    assert open_core(world).status(["SR-001"])["SR-001"].confirmation == "proposed"
    assert [a["answers"] for a in approvals(_round(world, clear=True))]   # the judge decides


def test_an_answer_bound_to_another_record_by_its_wording_opens_no_shortcut(
        world: Path, write_record: Any) -> None:
    write_record(world, requirement_text(
        2, "Old backups are deleted", "Old backups are deleted every week", intent=1,
        examples=(("an old backup", "a week passes", "it is deleted"),)))
    source, core = _plain(world, "later"), open_core(world)
    core.log_append("events", "answer-bound", {"session": SESSION, "answer": source, "asked": {
        "key": "backups", "records": [{"id": "SR-002", "hash": core.index()["SR-002"].hash}]}})
    _attach(world, source)
    model = _says()
    _, _, applied = judged(open_core(world), ["SR-001"], StubJev(0.96), model)
    assert approvals(applied) == [] and len(model.jobs) == 1


def test_an_attached_answer_opens_no_shortcut_once_its_record_is_renumbered(world: Path) -> None:
    _attach(world, _plain(world, "later"))
    old = open_core(world).index()["SR-001"]
    path = next((world / ".iaso" / "requirements").glob("SR-001*"))
    (path.parent / "SR-009.md").write_text(
        path.read_text(encoding="utf-8").replace("id: SR-001", "id: SR-009"), encoding="utf-8")
    path.unlink()
    core = open_core(world)
    core.log_append("events", "renumber", {
        "from": "SR-001", "to": "SR-009", "old_hash": old.hash,
        "new_hash": core.index()["SR-009"].hash})
    core, model = open_core(world), _says()
    assert premise.only_attached(core, core.index()["SR-009"])
    _, _, applied = judged(core, ["SR-009"], StubJev(0.96), model)
    assert approvals(applied) == [] and len(model.jobs) == 1


def test_work_copies_whose_jobs_keep_failing_do_not_keep_the_others_from_their_retry(
        world: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[Path] = []
    monkeypatch.setattr(worker, "start_detached", lambda root, session: started.append(root))
    _git(world, "add", "-A")
    _git(world, "commit", "-qm", "records", "--no-verify")
    trees = [tmp_path / f"copy{n}" for n in range(queue.ELSEWHERE_MAX + 2)]

    def fails(tree: Path) -> None:
        job = files.make_job("judge", SESSION, "judge.v1", {"n": 1}, created="2026-01-01T00:00:00Z")
        files.write_json_atomic(jobs.job_path(tree, SESSION, job.id), files.job_to_json(job))
        jobs.write_result(tree, SESSION, JobResult(
            job=job.id, status="error", finished="2026-01-01T00:00:00Z",
            error=JobError(step="dispatch", message="a broken job")))
        ledger.record(tree, SESSION, job.id)

    for n, tree in enumerate(trees):
        _git(world, "worktree", "add", "-q", "-b", f"copy{n}", str(tree))
        fails(tree)
    retried: set[Path] = set()
    for _ in range(2):
        started.clear()
        queue.retry_elsewhere(open_core(world), SESSION)
        assert len(started) == queue.ELSEWHERE_MAX
        retried |= set(started)
        for tree in started:
            fails(tree)                             # again, at every retry
    assert {p.resolve() for p in retried} == {t.resolve() for t in trees}


def test_a_judge_job_left_waiting_in_a_work_copy_gets_a_worker_from_main(
        world: Path, hook_input: Any, write_record: Any, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch) -> None:
    """Its worker died before it wrote a result (out of memory): no failure is on file."""
    tree = _branch(world, tmp_path)
    _statement(tree, "Public pages load within two seconds on a phone too", write_record)
    _pick(world, hook_input, _raised_in(tree), "Every page")
    [job] = judge_jobs(tree)
    started: list[Path] = []
    monkeypatch.setattr(worker, "start_detached", lambda root, session: started.append(root))
    held = worker.acquire(tree, SESSION)
    queue.retry_elsewhere(open_core(world), SESSION)
    assert held and started == []                           # a live worker has it
    worker.release(tree, SESSION, held)
    queue.retry_elsewhere(open_core(world), SESSION)
    assert [p.resolve() for p in started] == [tree.resolve()]
    jobs.write_result(tree, SESSION, JobResult(job=job.id, status="ok"))
    ledger.record(tree, SESSION, job.id)
    queue.retry_elsewhere(open_core(world), SESSION)
    assert len(started) == 1                                # judged: nothing is left


def test_a_judge_job_whose_worker_always_dies_is_given_up_and_said_once(
        world: Path, hook_input: Any, write_record: Any, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch) -> None:
    tree = _branch(world, tmp_path)
    files.write_json_atomic(files.session_dir(world, SESSION) / "host.json", {})
    _statement(tree, "Public pages load within two seconds on a phone too", write_record)
    _pick(world, hook_input, _raised_in(tree), "Every page")
    [job] = judge_jobs(tree)
    started: list[Path] = []
    monkeypatch.setattr(worker, "start_detached", lambda root, session: started.append(root))
    with monkeypatch.context() as slow:                     # a worker is starting: no lock yet
        slow.setattr("iaso.background.worker_waits", lambda root, session: True)
        for _ in range(queue.RESTARTS_MAX + 2):
            queue.retry_elsewhere(open_core(world), SESSION)
    assert started == [] and _notes(world) == "[]"
    for _ in range(queue.RESTARTS_MAX):
        queue.retry_elsewhere(open_core(world), SESSION)
    assert len(started) == queue.RESTARTS_MAX and _notes(world) == "[]"
    for _ in range(3):
        queue.retry_elsewhere(open_core(world), SESSION)
    assert len(started) == queue.RESTARTS_MAX
    assert _notes(world).count("SR-001") == 1 and json.dumps(str(tree))[1:-1] in _notes(world)
    # another job there is not held back by the one given up
    other = files.make_job("judge", SESSION, "judge.v1", {"n": 2}, created=job.created)
    files.write_json_atomic(jobs.job_path(tree, SESSION, other.id), files.job_to_json(other))
    queue.retry_elsewhere(open_core(world), SESSION)
    assert len(started) == queue.RESTARTS_MAX + 1


def test_the_owners_words_stay_out_of_every_file_git_could_take(
        world: Path, hook_input: Any, write_record: Any, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch) -> None:
    """DEC-116: the answer, iaso's question that repeats it and the notes about it cross
    checkouts, only ever in files git ignores."""
    (world / ".iaso" / ".gitignore").write_text("\n".join(GITIGNORE_LINES), encoding="utf-8")
    tree = _branch(world, tmp_path)
    files.write_json_atomic(files.session_dir(world, SESSION) / "host.json", {})
    _reader(monkeypatch)
    _statement(tree, "Public pages load within two seconds on a phone too", write_record)
    said = "Every page, zebra crossing included"
    _pick(world, hook_input, _raised_in(tree), said)
    _round(tree)
    [question] = judge.open_questions(open_core(tree), SESSION)
    assert said in question["question"]                     # iaso repeats the owner's words
    _pick(world, hook_input, question, question["options"][0]["label"])
    _round(tree)
    assert DOUBT in _notes(world)                           # a line from the other checkout

    def holding(root: Path, *which: str) -> list[str]:
        listed = subprocess.run(["git", "ls-files", "-z", *which, "--exclude-standard"], cwd=root,
                                check=True, capture_output=True, text=True).stdout.split("\0")
        return [n for n in listed if (root / n).is_file()
                and "zebra" in (root / n).read_text(encoding="utf-8", errors="replace")]
    for root in (world, tree):
        assert holding(root, "-co") == []
    assert holding(tree, "-oi")                             # they are there, in ignored files


def test_an_answer_linked_again_after_its_approval_opens_no_shortcut(world: Path) -> None:
    """The owner answered a question about the approved wording; only the agent's link carries
    that answer to a new one, so the judge model still reads it (SR-248 EX-9)."""
    from understand.test_answer_lineage import approve

    core = open_core(world)
    source = core.log_append("events", "question-answer", {
        "session": SESSION, "via": "question-tool", "question": "Two seconds?", "answer": "Yes",
        "options": ["Yes", "No"], "asked": {"key": "q", "records": [
            {"id": "SR-001", "hash": core.index()["SR-001"].hash}]}}).digest
    assert approve(world, source, "SR-001") == [None]
    capture(open_core(world), {
        "intent": "INT-001",
        "updates": [{"id": "SR-001", "statement": "Public pages load within nine seconds"}],
        "answer_links": [{"source": source, "target": "SR-001", "point": "pages"}],
    }, prompt_digest=log_prompt(world, MESSAGE))
    core, model = open_core(world), _says()
    assert [e.digest for e in premise.answer_entries(core, core.index()["SR-001"])] == [source]
    _, _, applied = judged(core, ["SR-001"], StubJev(0.96), model)
    assert approvals(applied) == [] and len(model.jobs) == 1
