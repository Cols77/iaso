"""SR-514 (INT-150): a failed round never moves to a larger model by itself. The round ends
``waiting`` with ``Outcome.question`` ({"question", "options": [{"label": "<provider>:<model>",
"description": reason}]}, the recommended option first); ``selfdebug.fix(..., pick=
"<provider>:<model>")`` resumes on the owner's pick. ``benchmark={"allowed": [providers],
"free_only": bool, "provider": name}`` limits the models offered; a benchmark run waits too."""

from __future__ import annotations

from pathlib import Path

import pytest
from understand.providers_helpers import machine

from iaso import debug
from iaso.understand.repin import Meaning
from tests.debug.test_selffix import (  # noqa: F401 - fixtures and helpers
    CASE,
    Fixer,
    _fix,
    fixes_add,
    fixes_nothing,
    iaso_repo,
    no_real_models,
)

pytestmark = pytest.mark.sr("SR-514")
BENCH = {"allowed": ["claude-code"]}
SAME = Meaning(True, "wording only", 0.9)


@pytest.fixture
def claude_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine(tmp_path, monkeypatch, "claude")


def row(repo: Path) -> dict:
    return next(c for c in debug.all_cases(repo) if c["id"] == CASE)


def config(repo: Path, text: str) -> None:
    (repo / ".iaso" / "config.yaml").write_text(text, encoding="utf-8")


def test_ex1_a_failed_sonnet_round_asks_for_opus_and_waits(
        iaso_repo: Path, claude_only) -> None:  # noqa: F811
    fixer = Fixer(fixes_nothing, fixes_add)
    out, _, _ = _fix(iaso_repo, fixer, SAME)
    assert out.state == "waiting" and fixer.models == ["sonnet"]   # nothing ran on Opus
    first = out.question["options"][0]
    assert "opus" in first["label"] and first["description"]
    assert not any(s.startswith("round 2") for s in (m["stage"] for m in row(iaso_repo)["models"]))


def test_ex2_the_owners_pick_runs_the_next_round(
        iaso_repo: Path, claude_only) -> None:  # noqa: F811
    fixer = Fixer(fixes_add)
    out, _, _ = _fix(iaso_repo, fixer, SAME, pick="codex:gpt-6.2-astra")
    assert out.state == "fixed", out.detail
    assert fixer.models == ["gpt-6.2-astra"]


def test_ex3_no_larger_model_reachable_says_so_and_stops_with_no_defect_report(
        iaso_repo: Path, claude_only) -> None:  # noqa: F811
    config(iaso_repo, "understand:\n  repin_model: fable\n")
    fixer = Fixer(fixes_nothing, fixes_add)
    out, _, _ = _fix(iaso_repo, fixer, SAME)
    assert out.state == "owner" and "no larger model is reachable" in out.detail
    assert fixer.models == ["fable"] and out.question is None
    saved = row(iaso_repo)
    assert not saved.get("report") and saved["stage"] == "owner"     # no defect report
    assert "no larger model is reachable" in saved["waiting"]


def test_ex4_a_benchmark_run_waits_for_the_pick_and_the_wait_is_in_the_case_file(
        iaso_repo: Path, claude_only) -> None:  # noqa: F811
    fixer = Fixer(fixes_nothing, fixes_add)
    out, _, _ = _fix(iaso_repo, fixer, SAME, benchmark=BENCH)
    assert out.state == "waiting" and out.question and fixer.models == ["sonnet"]
    saved = row(iaso_repo)      # what a read-only reader of iaso's files sees
    assert saved["stage"] == "owner" and saved["question"] == out.question
    assert saved["waiting"] and "opus" in saved["question"]["options"][0]["label"]
    after = Fixer(fixes_add)
    out, _, _ = _fix(iaso_repo, after, SAME, benchmark=BENCH, pick="claude-code:opus")
    assert out.state == "fixed" and after.models == ["opus"]


def test_ex5_a_free_only_run_offers_free_models_only_and_refuses_a_paid_pick(
        iaso_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from iaso.understand.dispatch import catalogue

    machine(tmp_path, monkeypatch, "hermes", key=True)
    monkeypatch.setitem(catalogue.CATALOGUE, "hermes", {
        "command": "hermes", "key_env": "OPENROUTER_API_KEY", "jobs": ("agent", "verdict"),
        "models": [{"model": "a:free", "size": "sonnet", "free": True},
                   {"model": "b:free", "size": "opus", "free": True},
                   {"model": "paid-c", "size": "fable", "free": False}]})
    bench = {"provider": "hermes", "free_only": True}
    fixer = Fixer(fixes_nothing, fixes_add)
    out, _, _ = _fix(iaso_repo, fixer, SAME, benchmark=bench)
    assert fixer.models == ["a:free"] and out.state == "waiting"
    assert [o["label"] for o in out.question["options"]] == ["hermes:b:free"]
    paid, _, _ = _fix(iaso_repo, fixer, SAME, benchmark=bench, pick="hermes:paid-c")
    assert paid.state == "waiting" and "not a free model" in paid.detail
    assert fixer.models == ["a:free"]       # nothing ran on the paid model
    after = Fixer(fixes_add)
    out, _, _ = _fix(iaso_repo, after, SAME, benchmark=bench, pick="hermes:b:free")
    assert out.state == "fixed" and after.models == ["b:free"]


def test_ex6_two_sizes_naming_one_model_record_no_move_up_and_offer_the_larger_ones(
        iaso_repo: Path, claude_only) -> None:  # noqa: F811
    config(iaso_repo, "understand:\n  levels: {haiku: haiku, sonnet: sonnet, opus: sonnet, "
                      "fable: fable}\n")
    fixer = Fixer(fixes_nothing, fixes_add)
    out, _, _ = _fix(iaso_repo, fixer, SAME)
    assert out.state == "waiting" and "no larger model is set" in out.detail
    assert fixer.models == ["sonnet"]
    assert [m for m in row(iaso_repo)["models"] if m["stage"].startswith("round 2")] == []
    assert any("fable" in o["label"] for o in out.question["options"])


def _pre_picked(repo: Path) -> list[dict]:
    return [m for m in row(repo)["models"] if "pre-pick" in str(m.get("by"))]


def test_ex7_an_unattended_run_that_pre_picked_up_moves_up_logs_it_and_does_not_wait(
        iaso_repo: Path, claude_only) -> None:  # noqa: F811
    fixer = Fixer(fixes_nothing, fixes_add)
    out, _, _ = _fix(iaso_repo, fixer, SAME, benchmark={"next": "up"})
    assert out.state == "fixed", out.detail
    assert fixer.models == ["sonnet", "opus"] and out.question is None
    (moved,) = _pre_picked(iaso_repo)
    assert moved["model"] == "opus" and "moved up" in moved["by"]


def test_ex8_a_free_only_pre_pick_moves_to_the_next_free_model_and_never_a_paid_one(
        iaso_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    bench = {**_hermes(tmp_path, monkeypatch), "next": "up"}
    fixer = Fixer(fixes_nothing)
    out, _, _ = _fix(iaso_repo, fixer, SAME, benchmark=bench)
    assert fixer.models == ["a:free", "b:free"]             # never paid-c
    assert out.state == "owner" and "no larger model is reachable" in out.detail


def test_ex9_a_pre_pick_to_stay_runs_the_same_model_and_says_it_stayed(
        iaso_repo: Path, claude_only) -> None:  # noqa: F811
    fixer = Fixer(fixes_nothing, fixes_add)
    out, _, _ = _fix(iaso_repo, fixer, SAME, benchmark={"next": "stay"})
    assert out.state == "fixed" and fixer.models == ["sonnet", "sonnet"]
    (stayed,) = _pre_picked(iaso_repo)
    assert "stays on sonnet" in stayed["by"] and "moved up" not in stayed["by"]


def test_a_chooser_wait_runs_nothing_again_until_the_owner_picks_and_resumes_at_its_round(
        iaso_repo: Path, claude_only) -> None:  # noqa: F811
    first = Fixer(fixes_nothing)
    out, _, _ = _fix(iaso_repo, first, SAME)
    saved = row(iaso_repo)
    assert saved["next_round"] == 2 and saved["tried"] == out.rounds and saved["question"]
    idle = Fixer(fixes_add)
    again, _, _ = _fix(iaso_repo, idle, SAME)       # no pick: nothing runs, nothing is spent
    assert again.state == "waiting" and again.question == out.question and idle.models == []
    after = Fixer(fixes_add)
    done, _, _ = _fix(iaso_repo, after, SAME, pick="claude-code:opus")
    assert done.state == "fixed" and after.models == ["opus"]
    assert done.rounds == out.rounds                # the earlier round's text is kept
    assert [m["stage"] for m in row(iaso_repo)["models"]][-3:][0] == "round 2 diagnosis"
    assert row(iaso_repo)["question"] is None and row(iaso_repo)["waiting"] == ""


def test_a_chooser_wait_is_a_finished_job_never_retried(
        iaso_repo: Path, claude_only, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from iaso import selfdebug
    from iaso.api import open_core
    from iaso.understand import selfdebug as kind
    from iaso.understand.repin import Meaning as M  # noqa: F401

    fixer = Fixer(fixes_nothing)
    from debug.staged import ok_stages

    from tests.debug.test_selffix import Judge, Runner
    real = selfdebug.fix
    monkeypatch.setattr(selfdebug, "fix", lambda core, case, **kw: real(
        core, case, fixer=fixer, runner=Runner(fixer), judge=Judge(SAME), **ok_stages(), **kw))
    core = open_core(iaso_repo)
    job = kind.build(core, "s", case=CASE)
    done = kind.cascade(core, job)          # a Waiting here would be retried after the host wait
    assert done.answer["state"] == "waiting"


def test_a_paid_pick_in_a_free_only_run_is_refused_and_recorded_in_the_case_file(
        iaso_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from iaso.understand.dispatch import catalogue

    machine(tmp_path, monkeypatch, "hermes", key=True)
    monkeypatch.setitem(catalogue.CATALOGUE, "hermes", {
        "command": "hermes", "key_env": "OPENROUTER_API_KEY", "jobs": ("agent", "verdict"),
        "models": [{"model": "a:free", "size": "sonnet", "free": True},
                   {"model": "b:free", "size": "opus", "free": True},
                   {"model": "paid-c", "size": "fable", "free": False}]})
    bench = {"provider": "hermes", "free_only": True}
    _fix(iaso_repo, Fixer(fixes_nothing), SAME, benchmark=bench)
    asked = row(iaso_repo)["question"]
    paid, _, _ = _fix(iaso_repo, Fixer(fixes_add), SAME, benchmark=bench, pick="hermes:paid-c")
    saved = row(iaso_repo)
    assert "not a free model" in saved["waiting"] and saved["stage"] == "owner"
    assert saved["question"] == asked and paid.question == asked


def test_a_free_only_run_starts_on_a_free_model_or_says_none_is_reachable(
        iaso_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from iaso.understand.dispatch import catalogue

    machine(tmp_path, monkeypatch, "hermes", key=True)
    monkeypatch.setitem(catalogue.CATALOGUE, "hermes", {
        "command": "hermes", "key_env": "OPENROUTER_API_KEY", "jobs": ("agent", "verdict"),
        "models": [{"model": "paid-c", "size": "sonnet", "free": False}]})
    fixer = Fixer(fixes_add)
    out, _, _ = _fix(iaso_repo, fixer, SAME, benchmark={"free_only": True})
    assert out.state == "reported" and "no free model is reachable" in out.detail
    assert fixer.models == []                       # nothing ran on a paid model


def test_a_case_file_write_is_whole_and_concurrent_updates_all_land(iaso_repo: Path) -> None:  # noqa: F811
    import threading

    def put(n: int) -> None:
        debug._update(iaso_repo, [CASE], **{f"k{n}": n})

    threads = [threading.Thread(target=put, args=(n,)) for n in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert all(row(iaso_repo)[f"k{n}"] == n for n in range(8))
    folder = debug._case_path(iaso_repo, CASE).parent
    assert not [p for p in folder.iterdir() if p.suffix in (".tmp", ".lock")]


def test_the_owners_answer_in_their_session_resumes_the_case_on_the_picked_model(
        iaso_repo: Path, claude_only, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from debug.staged import ok_stages

    from iaso import selfdebug
    from iaso.api import open_core
    from iaso.boundary import landing
    from iaso.understand import jobs, queue, worker
    from iaso.understand import selfdebug as kind
    from tests.debug.test_selffix import Judge, Runner

    first = Fixer(fixes_nothing)
    out, _, _ = _fix(iaso_repo, first, SAME)
    ask = row(iaso_repo)["question"]
    core = open_core(iaso_repo)
    assert any(CASE in text and ask["question"] in text for _, text in landing.lines(iaso_repo))
    assert kind.resume_picked(core, "s") == []          # nobody answered: nothing is queued
    entry = {"session": "s", "question": ask["question"], "options": ask["options"],
             "answer": ask["options"][0]["label"], "via": "question-tool"}
    core.log_append_many("events", [("question-answer", entry)])
    assert not any(CASE in text for _, text in landing.lines(iaso_repo))   # asked once only
    after = Fixer(fixes_add)
    real = selfdebug.fix
    monkeypatch.setattr(selfdebug, "fix", lambda c, case, **kw: real(
        c, case, fixer=after, runner=Runner(after), judge=Judge(SAME), **ok_stages(), **kw))
    monkeypatch.setattr(worker, "start_detached", lambda *a, **k: None)
    queue.retry_failed(core, "s")                       # the next pass queues the resume
    (job,) = [j for j in jobs.pending(iaso_repo, "s") if j.inputs.get("pick")]
    worker.run_once(core, "s", job.id)
    assert after.models == ["opus"] and row(iaso_repo)["question"] is None
    assert jobs.result(iaso_repo, "s", job.id).status == "ok"


def test_the_log_is_read_once_however_many_cases_wait_for_a_pick(
        iaso_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """Case hook-question-answer-e98405d1: the answer hook read the log again for each waiting
    case, 21 s of processor time with 23 of them, and was cut."""
    from types import SimpleNamespace

    from iaso import debug, log
    from iaso.api import open_core
    from iaso.boundary import landing
    from iaso.understand import selfdebug as kind

    options = [{"label": "claude:opus", "description": "larger"},
               {"label": "claude:fable", "description": "largest"}]
    cases = [{"id": f"case-{n}", "waiting": True,
              "question": {"question": f"Which model for case {n}?", "options": options}}
             for n in range(5)]
    core = open_core(iaso_repo)
    for label in ("claude:opus", "claude:fable"):       # answered twice: the latest counts
        core.log_append("events", "question-answer", {
            "session": "s", "question": "Which model for case 3?", "options": options,
            "answer": label, "via": "question-tool"})
    built, reads = [], []
    monkeypatch.setattr(debug, "open_cases", lambda root: cases)
    monkeypatch.setattr(kind, "build", lambda core, session, **kw: (
        built.append(kw) or SimpleNamespace(id="job")))
    monkeypatch.setattr("iaso.understand.queue.enqueue", lambda core, job: None)
    real = log.chain_order
    monkeypatch.setattr(log, "chain_order", lambda *a, **k: reads.append(a) or real(*a, **k))
    assert kind.resume_picked(core, "s") == ["job"]
    assert [(b["case"], b["pick"]) for b in built] == [("case-3", "claude:fable")]
    assert len(reads) == 1
    reads.clear()
    waiting = [case["id"] for case in landing._unpicked(iaso_repo)]
    assert waiting == ["case-0", "case-1", "case-2", "case-4"]
    assert len(reads) == 1


def _hermes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    from iaso.understand.dispatch import catalogue

    machine(tmp_path, monkeypatch, "hermes", key=True)
    monkeypatch.setitem(catalogue.CATALOGUE, "hermes", {
        "command": "hermes", "key_env": "OPENROUTER_API_KEY", "jobs": ("agent", "verdict"),
        "models": [{"model": "a:free", "size": "sonnet", "free": True},
                   {"model": "b:free", "size": "opus", "free": True},
                   {"model": "paid-c", "size": "fable", "free": False}]})
    return {"provider": "hermes", "free_only": True}


def test_an_answer_a_run_has_taken_never_answers_a_later_wait(
        iaso_repo: Path, claude_only, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from iaso import selfdebug
    from iaso.api import open_core
    from iaso.understand import selfdebug as kind

    _fix(iaso_repo, Fixer(fixes_nothing), SAME)
    ask = row(iaso_repo)["question"]
    core = open_core(iaso_repo)
    entry = {"session": "s", "question": ask["question"], "options": ask["options"],
             "answer": ask["options"][0]["label"], "via": "question-tool"}
    core.log_append_many("events", [("question-answer", entry)])
    pick, digest = selfdebug.picked(core, row(iaso_repo))
    assert pick == ask["options"][0]["label"] and digest
    (job_id,) = kind.resume_picked(core, "s")
    monkeypatch.setattr(selfdebug, "fix", lambda c, case, **kw: selfdebug.Outcome(
        "waiting", "b", "again", question=ask))
    kind.cascade(core, kind.build(core, "s", case=CASE, pick=pick, answer=digest))
    taken = row(iaso_repo)
    assert taken["consumed"] == [digest]
    assert selfdebug.picked(core, taken) == ("", "")
    assert kind.resume_picked(core, "s") == []
    entry["answer"] = ask["options"][-1]["label"]       # a fresh answer is a new job
    core.log_append_many("events", [("question-answer", entry)])
    (again,) = kind.resume_picked(core, "s")
    assert again != job_id


def test_free_only_survives_a_resume_and_a_paid_pick_is_refused_then(
        iaso_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    bench = _hermes(tmp_path, monkeypatch)
    _fix(iaso_repo, Fixer(fixes_nothing), SAME, benchmark=bench)
    assert row(iaso_repo)["benchmark"] == bench
    paid, _, _ = _fix(iaso_repo, Fixer(fixes_add), SAME, pick="hermes:paid-c")
    assert "not a free model" in paid.detail
    out, _, _ = _fix(iaso_repo, Fixer(fixes_nothing), SAME, pick="hermes:a:free")
    assert out.state == "waiting" and out.question
    assert [o["label"] for o in out.question["options"]] == ["hermes:b:free"]


def test_a_resume_cut_off_after_its_round_started_loses_no_round(
        iaso_repo: Path, claude_only) -> None:  # noqa: F811
    _fix(iaso_repo, Fixer(fixes_nothing), SAME)
    saved = row(iaso_repo)

    class Killed(Fixer):
        def __call__(self, **kw):
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _fix(iaso_repo, Killed(fixes_add), SAME, pick="claude-code:opus")
    cut = row(iaso_repo)
    assert cut["tried"] == saved["tried"] and cut["next_round"] == 2 and cut["resume_pick"]
    after = Fixer(fixes_add)
    done, _, _ = _fix(iaso_repo, after, SAME)           # no pick given: the saved one goes on
    assert done.state == "fixed" and after.models == ["opus"] and done.rounds == saved["tried"]
    assert row(iaso_repo)["resume_pick"] == ""


def test_the_case_file_lock_is_taken_by_token_and_only_a_stale_one_is_broken(
        iaso_repo: Path, claude_only) -> None:  # noqa: F811
    import os
    import time

    path = debug._case_path(iaso_repo, CASE)
    lock = path.with_name(path.name + ".lock")
    lock.write_text("someone else", "utf-8")
    old = time.time() - debug.LOCK_STALE_S - 5
    os.utime(lock, (old, old))
    debug._update(iaso_repo, [CASE], a=1)               # a dead holder's lock is broken
    assert row(iaso_repo)["a"] == 1 and not lock.exists()
    with debug._locked(path):
        lock.write_text("another process's", "utf-8")   # not ours any more
    assert lock.read_text("utf-8") == "another process's"   # we never remove it
    lock.unlink()


def test_a_fix_hosted_elsewhere_keeps_the_wait_and_shows_it_in_the_host_case_file(
        iaso_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from types import SimpleNamespace

    from iaso import selfdebug

    host = tmp_path / "host"
    (host / ".iaso").mkdir(parents=True)
    debug.open_case(host, id=CASE, kind="hook-error", target="t", detail="d")
    ask = {"question": "q?", "options": [{"label": "claude-code:opus", "description": "d"}]}
    debug._update(iaso_repo, [CASE], question=ask, tried=["round 1: x"], next_round=2,
                  waiting="w")
    core = SimpleNamespace(root=host, config=SimpleNamespace(debug=SimpleNamespace(
        self_fix=True, source=str(iaso_repo))))
    monkeypatch.setattr(selfdebug, "fix", lambda src, case, **kw: selfdebug.Outcome(
        "waiting", "b", "w", question=ask))
    selfdebug.handle(core, {"id": CASE, "kind": "hook-error", "target": "t", "detail": "d"})
    src = row(iaso_repo)
    assert src["question"] == ask and src["tried"] == ["round 1: x"] and src["next_round"] == 2
    mine = next(c for c in debug.all_cases(host) if c["id"] == CASE)
    assert mine["question"] == ask and mine["tried"] == ["round 1: x"]   # announced from here


def test_a_resume_that_ends_as_a_report_leaves_nothing_to_resume_at(
        iaso_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    bench = _hermes(tmp_path, monkeypatch)
    _fix(iaso_repo, Fixer(fixes_nothing), SAME, benchmark=bench)
    out, _, _ = _fix(iaso_repo, Fixer(fixes_nothing), SAME, rounds=2, pick="hermes:a:free")
    assert out.state == "reported"
    ended = row(iaso_repo)
    assert ended["resume_pick"] == "" and ended["next_round"] == 0 and ended["tried"] == []
    assert ended["benchmark"] is None
    plain = Fixer(fixes_add)
    done, _, _ = _fix(iaso_repo, plain, SAME)       # a plain fix starts at round 1, no old pick
    assert done.state == "fixed" and plain.models == ["sonnet"]


def test_a_second_answer_does_not_resume_twice_and_a_settled_case_ends_cleanly(
        iaso_repo: Path, claude_only, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from iaso import selfdebug
    from iaso.api import open_core
    from iaso.understand import selfdebug as kind

    _fix(iaso_repo, Fixer(fixes_nothing), SAME)
    core = open_core(iaso_repo)
    ran = []
    monkeypatch.setattr(selfdebug, "fix", lambda c, case, **kw: ran.append(kw) or selfdebug.Outcome(
        "fixed", "b", "ok"))
    first = kind.build(core, "s", case=CASE, pick="claude-code:opus", answer="d1")
    second = kind.build(core, "s", case=CASE, pick="claude-code:fable", answer="d2")
    assert kind.cascade(core, first).answer["state"] == "fixed"
    debug._update(iaso_repo, [CASE], question=None, resume_pick="")     # the first resume took it
    assert kind.cascade(core, second).answer["state"] == "closed" and len(ran) == 1
    debug.resolve(iaso_repo, [CASE])
    assert kind.cascade(core, first).answer["state"] == "closed"        # no StopIteration
