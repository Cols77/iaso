# ruff: noqa: F811
"""SR-308: an ended intent loop removes its own working files and no one else's."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso.api import open_core
from iaso.capture import proof
from iaso.understand import cmd_intent, files
from understand.fakes import agree_plan, no_design
from understand.test_intent_loop import DIGEST, SESSION, _findings, _run, intent  # noqa: F401, F811

pytestmark = pytest.mark.sr("SR-308")


def _passed_plan(intent: Path, tmp_path: Path) -> tuple[Path, Path]:
    clarify, plan = _findings(tmp_path, "low"), tmp_path / "plan.json"
    plan.write_text(Path(clarify).read_text(encoding="utf-8"), encoding="utf-8")
    _run(intent, "gate", "clarify", "--intent", "INT-001", "--findings", clarify)
    agree_plan(intent, SESSION)
    no_design(intent)
    _run(intent, "gate", "plan", "--intent", "INT-001", "--findings", str(plan))
    return Path(clarify), plan


def _proved(intent: Path) -> None:
    proof.set_plan(open_core(intent), "SR-040", "run the command and see it", "command")
    (intent / "out.txt").write_text("it worked\n", encoding="utf-8")
    proof.set_evidence(open_core(intent), "SR-040", "out.txt", "it printed", True)


def test_ex1_done_removes_the_loops_own_files_and_keeps_the_records(
        intent: Path, tmp_path: Path) -> None:
    clarify, plan = _passed_plan(intent, tmp_path)
    _proved(intent)
    result = files.results_dir(intent, SESSION) / "j1.json"
    result.parent.mkdir(parents=True)
    result.write_text("{}", encoding="utf-8")
    assert _run(intent, "done", "--intent", "INT-001") == 0
    assert not any(p.exists() for p in (clarify, plan, result,
                                        cmd_intent.loop_path(intent, SESSION, DIGEST)))
    assert (intent / ".iaso" / "requirements" / "SR-040.md").exists()


def test_ex2_another_loops_files_are_untouched(intent: Path, tmp_path: Path) -> None:
    other = cmd_intent.open_loop(intent, "other", "sha256:" + "c" * 64)
    other_result = files.results_dir(intent, "other") / "j.json"
    other_result.parent.mkdir(parents=True)
    other_result.write_text("{}", encoding="utf-8")
    _passed_plan(intent, tmp_path)
    _proved(intent)
    assert _run(intent, "done", "--intent", "INT-001") == 0
    assert other.exists() and other_result.exists()


def test_ex3_a_refused_done_removes_nothing(intent: Path, tmp_path: Path) -> None:
    clarify, plan = _passed_plan(intent, tmp_path)
    assert _run(intent, "done", "--intent", "INT-001") == 1     # no proof shown
    assert clarify.exists() and plan.exists()
    assert cmd_intent.loop_path(intent, SESSION, DIGEST).exists()


@pytest.mark.sr("SR-590")
@pytest.mark.parametrize(("to", "gates"), [("clarify", ("clarify", "plan")), ("plan", ("plan",)),
                                           ("build", ())])
def test_a_reopened_loop_goes_through_its_gates_again(
        intent: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture, to: str, gates: tuple[str, ...]) -> None:
    """Benchmark forge-j: reopen said "reopened at plan" and every gate said no loop was open."""
    from iaso import stages

    monkeypatch.setattr(stages, "is_work_copy", lambda root: True)
    stages.set_stage(intent, "INT-001", "clarify")
    path = cmd_intent.loop_path(intent, SESSION, DIGEST)
    opened = files.read_json(path)["opened_at"]
    _passed_plan(intent, tmp_path)
    _proved(intent)
    assert _run(intent, "done", "--intent", "INT-001") == 0 and not path.exists()
    assert _run(intent, "reopen", "--intent", "INT-001", "--to", to, "--reason", "it changed") == 0
    loop = files.read_json(path)
    assert loop["step"] == to and loop["opened_at"] == opened      # the same loop
    capsys.readouterr()
    assert _run(intent, "status") == 0
    assert f"{to} open" in capsys.readouterr().out
    # the reopen's own question is the owner's: answered here, so that only the gates are tried
    monkeypatch.setattr(cmd_intent, "_questions_open", lambda *a: [])
    for gate in gates:
        if gate == "plan":
            agree_plan(intent, SESSION)
            no_design(intent)
        assert _run(intent, "gate", gate, "--intent", "INT-001",
                    "--findings", _findings(tmp_path, "low")) == 0
    assert stages.current(intent, "INT-001") == "build"
    assert _run(intent, "done", "--intent", "INT-001") == 0 and not path.exists()


@pytest.mark.sr("SR-590")
def test_a_reopen_with_no_loop_left_says_how_to_get_one(
        intent: Path, capsys: pytest.CaptureFixture) -> None:
    from iaso import stages

    stages.set_stage(intent, "INT-001", "clarify")
    stages.advance(intent, "INT-001")
    cmd_intent.loop_path(intent, SESSION, DIGEST).unlink()
    assert _run(intent, "reopen", "--intent", "INT-001", "--to", "clarify", "--reason", "x") == 0
    assert "/iaso intent" in capsys.readouterr().out
