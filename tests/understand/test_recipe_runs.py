"""``iaso evaluate --recipe``: a run opens a real loop whose stand-in owner picks the recipe, and
the runs are compared. The agent and the owner are doubles; opening and picking are iaso's own."""

# ruff: noqa: F811 - fixtures imported from the sibling test modules
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from core.test_levels import clean  # noqa: F401

from iaso import levels, recipes
from iaso.api import open_core
from iaso.evaluate import cli, recipe
from iaso.evaluate.tasks import Task
from iaso.understand import cmd_intent, files, modelmenu, worker
from understand.test_intent_loop import NO_GAP, SESSION, WORDS, _run, _say
from understand.test_profile import _answer

LEVELS = {"preset": "landing", "gate.probe": "off"}
READER = {"reader": "claude-code:opus"}
CAREFUL = ('levels = """\npreset: landing\ngate.probe: off\n"""\nskip = ["plan"]\n'
           '[models]\nreader = "claude-code:opus"\n')


def _save(name: str, text: str) -> recipes.Recipe:
    path = recipes.folder() / f"{name}.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return recipe.named(name)


@pytest.fixture
def agent(engine_standins: Any, hook_input: Any, monkeypatch: pytest.MonkeyPatch,
          capsys: pytest.CaptureFixture[str]) -> Any:
    """An agent that opens the loop on the first request and has the owner answer its question."""
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ATTENDED", "1")
    monkeypatch.setattr(levels, "SESSION", SESSION)
    engine_standins.dispatcher.script = {"clarify": NO_GAP}

    class Agent:
        def __init__(self) -> None:
            self.picks, self.seen, self.said = True, [], []

        def __call__(self, binary: str, scratch: Path, message: str, *, ask: dict, model: str,
                     **_: Any) -> dict[str, Any]:
            self.said.append((model, message))
            self.turns = self.turns + 1 if _["session_id"] else 1   # the session's total so far
            if message.startswith(recipe.LEAD):
                digest = _say(scratch, message)
                worker.run_once(open_core(scratch), SESSION)    # else the opening waits for it
                capsys.readouterr()
                assert _run(scratch, "open", "--wait") == 0
                asked = json.loads(capsys.readouterr().out.splitlines()[0])
                label = ask["brief"].split("exactly: ")[1].split(". Pick")[0]
                if self.picks:
                    _answer(scratch, hook_input, asked, label)
                data = files.read_json(cmd_intent.loop_path(scratch, SESSION, digest))
                self.seen.append((levels.level("gate.probe", scratch),
                                  modelmenu.pick("reader", scratch),
                                  cmd_intent._skips(data, "plan")))
                # a loop that is done leaves no state behind
                cmd_intent.loop_path(scratch, SESSION, digest).unlink()
            return {"text": "ok", "session_id": "s", "error": "", "capped": False,
                    "raw": json.dumps({"total_cost_usd": 0.25 * self.turns})}
    return Agent()


class Quiet:
    model = "haiku"

    def answer(self, *_: Any) -> dict[str, Any]:
        return {"asks": False, "answer": ""}


def _task(tmp_path: Path) -> Task:
    checks = tmp_path / "checks"
    checks.mkdir(exist_ok=True)
    (checks / "test_it.py").write_text("def test_it():\n    pass\n")
    return Task("sums", "agent", "owner", [WORDS, "and again"], checks)


def _go(tmp_path: Path, agent: Any, *chosen: recipes.Recipe, **kw: Any) -> int:
    return recipe.run(tmp_path / "root", _task(tmp_path), chosen, model=kw.pop("model", "haiku"),
                      owner=Quiet(), claude=agent, binary="claude",
                      runs_dir=tmp_path / "runs", **kw)


@pytest.mark.sr("SR-713")
def test_sr713_ex5_a_loop_and_an_evaluation_run_one_file_with_the_same_setup(
        repo: Path, agent: Any, hook_input: Any, tmp_path: Path,
        capsys: pytest.CaptureFixture[str]) -> None:
    careful = _save("careful", CAREFUL)
    digest = _say(repo, recipe.LEAD + WORDS)
    worker.run_once(open_core(repo), SESSION)
    capsys.readouterr()
    assert _run(repo, "open", "--wait") == 0
    _answer(repo, hook_input, json.loads(capsys.readouterr().out.splitlines()[0]), "careful")
    data = files.read_json(cmd_intent.loop_path(repo, SESSION, digest))
    loop = (levels.level("gate.probe", repo), modelmenu.pick("reader", repo),
            cmd_intent._skips(data, "plan"))

    assert _go(tmp_path, agent, careful, agreed=True) == 0
    assert agent.seen == [loop] == [("off", ("claude-code", "opus"), True)]
    (kept,) = (tmp_path / "runs").rglob("run.json")
    row = json.loads(kept.read_text())
    assert row["setup"] == {"levels": LEVELS, "models": READER, "skip": ["plan"]}
    assert row["setup"]["levels"] == {k: v for k, v in data["levels"].items() if k != "recipe"}
    assert row["recipe"]["agent"] == "haiku" and row["right"] is True and row["usd"] == 0.5
    out = capsys.readouterr().out
    assert "careful ran with: levels " in out and "gate.probe off" in out and "skipped plan" in out


@pytest.mark.sr("SR-717")
def test_sr717_several_recipes_run_the_same_task_with_the_same_model_and_are_compared(
        agent: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    careful, trial = _save("careful", CAREFUL), recipe.named("trial")
    assert _go(tmp_path, agent, careful, trial, times=2, agreed=True) == 0
    assert [m for m, _ in agent.said] == ["haiku"] * 8
    assert [m for _, m in agent.said][:2] == [recipe.LEAD + WORDS, "and again"]
    out = capsys.readouterr().out
    assert "careful: 2 of 2 right" in out and "trial: 2 of 2 right" in out
    assert "undecided" in out and "no change proposed" in out
    assert len(list((tmp_path / "runs").rglob("run.json"))) == 4    # none replaced by a later one
    assert not levels.machine_file().exists()


@pytest.mark.sr("SR-717")
def test_sr717_a_paid_evaluation_says_its_price_and_waits(
        agent: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    trial = recipe.named("trial")
    assert _go(tmp_path, agent, trial, times=4) == 3
    assert "4 runs with haiku, about $0.40 in all (a rough guess" in capsys.readouterr().out
    assert not agent.said
    assert _go(tmp_path, agent, trial, agreed=True) == 0
    ran = len(agent.said)
    assert _go(tmp_path, agent, trial, times=4) == 3 and len(agent.said) == ran
    assert "4 runs with haiku, about $2.00 in all ($0.50 each in 1 earlier)" in (
        capsys.readouterr().out)
    assert _go(tmp_path, agent, trial, model="some/model:free") == 0        # free: no price


@pytest.mark.sr("SR-717")
def test_sr717_a_run_whose_loop_never_took_the_recipe_is_not_counted(
        agent: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    agent.picks = False
    assert _go(tmp_path, agent, recipe.named("trial"), agreed=True) == 1
    assert "not counted" in capsys.readouterr().out
    assert not list((tmp_path / "runs").rglob("run.json"))


@pytest.mark.sr("SR-713")
@pytest.mark.parametrize(("text", "says"), [
    ('levels = "gate.prob: off"', "gate.prob"), ("iaso = false", "benchmark's own runner")])
def test_sr713_an_evaluation_refuses_a_recipe_it_cannot_run(
        text: str, says: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = recipes.folder() / "bad.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    assert cli.run("evaluate", ["simple", "--recipe", "bad", "--root", str(tmp_path)]) == 2
    assert says in capsys.readouterr().out
    assert not (tmp_path / ".iaso").exists()


@pytest.mark.sr("SR-713")
def test_sr713_an_evaluation_runs_with_the_agent_model_its_recipe_names() -> None:
    opus, sonnet = (_save(n, f'agent = "claude-{n}-5-6"\neffort = "high"\n')
                    for n in ("opus", "sonnet"))
    trial = recipe.named("trial")
    assert recipe.agent([opus, trial], None, "haiku") == "claude-opus-5-6"
    assert recipe.agent([opus, sonnet], "haiku", None) == "haiku"       # the one named wins
    assert recipe.agent([trial], None, "haiku") == "haiku"
    with pytest.raises(ValueError, match="different agent models"):
        recipe.agent([opus, sonnet], None, None)


@pytest.mark.sr("SR-717")
def test_sr717_a_case_with_a_recipe_says_its_price_and_waits_too(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    case, ran = tmp_path / "case", []
    case.mkdir()
    (case / "requests.json").write_text('["add it", "and again"]')
    monkeypatch.setattr("iaso.evaluate.run.run_task", lambda *a, **k: ran.append(k["model"]))
    monkeypatch.setattr(recipe, "keep", lambda *a: {"right": True})
    monkeypatch.delenv("IASO_EVAL_WORKSPACE", raising=False)
    argv = ["case", str(case), "--recipe", "trial", "--root", str(tmp_path)]
    assert cli.run("evaluate", argv) == 3 and not ran
    assert "1 runs with haiku, about $0.10 in all" in capsys.readouterr().out
    assert cli.run("evaluate", [*argv, "--price-agreed"]) == 0 and ran == ["haiku"]
    monkeypatch.setenv("IASO_EVAL_WORKSPACE", str(tmp_path))    # the evaluator the owner picked
    assert cli.run("evaluate", [*argv, "--runs-dir", str(tmp_path / "runs")]) == 0
