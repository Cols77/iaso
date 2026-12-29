"""SR-477: iaso evaluate with Hermes doing the work and the checking, and no Claude at all."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest
import yaml
from fakecommand import fake_needs_exe, system_path
from hosts.fake_hermes import install_fake_hermes, put_on_path

from iaso import cli

_REAL_ENV = dict(os.environ)    # before the isolation fixtures strip HOME and the credentials

FREE = "nvidia/nemotron-3-ultra-550b-a55b:free"
PAID = "deepseek/deepseek-v4.1-flash-1017"
KEY = "sk-or-v1-0123456789abcdef0123456789abcdef-NOT-A-REAL-KEY"
OWNER_SAYS_NOTHING = '{"asks": false, "answer": ""}'

@pytest.fixture(autouse=True)
def _profiles_in_tmp(request, tmp_path: Path, monkeypatch) -> None:
    """Offline, throwaway Hermes profiles go under tmp_path, never the account's ~/.hermes;
    the live tests use the real profiles folder, where Hermes finds its own packages."""
    if request.node.get_closest_marker("hermes_live") is None:
        from iaso.hosts.hermes import models

        monkeypatch.setattr(models, "profiles_root", lambda: tmp_path / "profiles")



def _evaluate(root: Path, runs: Path, *extra: str) -> int:
    return cli.main(["evaluate", "simple", "--host", "hermes", "--model", FREE,
                     "--owner-model", FREE, "--rounds", "0", "--no-limits",
                     "--runs-dir", str(runs), "--root", str(root), *extra])


def _without_claude(monkeypatch, fake) -> None:
    """Hermes first on PATH, no ``claude`` after it, no Claude credential in the environment."""
    put_on_path(monkeypatch, fake, keep_system=False)
    monkeypatch.setenv("PATH", str(fake.bin_dir) + os.pathsep + system_path())
    assert shutil.which("claude") is None
    for name in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)


def _everything_written(runs: Path, out: str) -> str:
    text = [out]
    for path in runs.rglob("*"):
        if path.is_file() and path.stat().st_size < 2_000_000:
            text.append(path.read_text("utf-8", errors="replace"))
    return "\n".join(text)


@pytest.mark.sr("SR-477")
@fake_needs_exe()
def test_ex1_hermes_works_judges_and_plays_the_owner_with_no_claude(
        repo: Path, tmp_path: Path, monkeypatch, capsys) -> None:
    fake = install_fake_hermes(tmp_path / "fake", json_answer=OWNER_SAYS_NOTHING,
                               reply="I wrote nothing yet.")
    _without_claude(monkeypatch, fake)
    runs = tmp_path / "runs"
    assert _evaluate(repo, runs) == 0
    out = capsys.readouterr().out
    calls = fake.calls()
    turns = [c for c in calls if c["argv"][:1] != ["profile"]]
    work = [c for c in turns if c["has_iaso"]]           # started in the scratch repository
    assert work, "Hermes did not work in the scratch repository"
    # DEC-712: every turn ran in one throwaway Hermes profile, deleted when the run ended
    homes = {c["env"]["HERMES_HOME"] for c in turns}
    assert len(homes) == 1 and None not in homes, homes
    assert not Path(homes.pop()).exists()
    assert all(c["has_plugin"] for c in work)             # with iaso installed for Hermes
    assert all(c["model"] == FREE for c in work)
    # the scratch repository names Hermes as the judge's route
    config = yaml.safe_load(work[0]["iaso_config"]) or {}
    assert config["understand"]["dispatch"] == "hermes"
    # the stand-in owner answered through Hermes too, on the free model
    owner = [c for c in calls if "owner's picture" in c["prompt"]]
    assert owner and all(c["model"] == FREE for c in owner)
    assert not any(c["env"]["has_claude_token"] for c in calls)
    # the run completed and wrote its score; the report names the model that was used
    assert list(runs.glob("*/score.json"))
    assert FREE in _everything_written(runs, out)
    assert PAID not in _everything_written(runs, out)


@pytest.mark.sr("SR-477")
def test_ex1_a_run_that_fell_back_to_the_paid_model_names_it(
        repo: Path, tmp_path: Path, monkeypatch, capsys) -> None:
    fake = install_fake_hermes(tmp_path / "fake", fail_free=True,
                               json_answer=OWNER_SAYS_NOTHING, reply="I wrote nothing yet.")
    _without_claude(monkeypatch, fake)
    runs = tmp_path / "runs"
    assert _evaluate(repo, runs) == 0
    report = _everything_written(runs, capsys.readouterr().out)
    assert PAID in report
    assert PAID in fake.models()


@pytest.mark.sr("SR-477")
def test_ex1_without_the_key_the_evaluation_runs_nothing_and_names_the_variable(
        repo: Path, tmp_path: Path, monkeypatch, capsys) -> None:
    fake = install_fake_hermes(tmp_path / "fake", json_answer=OWNER_SAYS_NOTHING)
    _without_claude(monkeypatch, fake)
    monkeypatch.delenv("OPENROUTER_API_KEY")
    runs = tmp_path / "runs"
    assert _evaluate(repo, runs) != 0
    assert "OPENROUTER_API_KEY" in capsys.readouterr().out
    assert fake.calls() == []


# ---------------------------------------------------------------------------- live

LIVE = pytest.mark.skipif(
    not (_REAL_ENV.get("IASO_LIVE_HERMES") == "1" and _REAL_ENV.get("OPENROUTER_API_KEY")
         and shutil.which("hermes", path=_REAL_ENV.get("PATH", ""))),
    reason="live: set IASO_LIVE_HERMES=1 with OPENROUTER_API_KEY in the environment and "
           "hermes installed")


@pytest.mark.hermes_live
@pytest.mark.sr("SR-477")
@LIVE
def test_ex1_live_iaso_evaluate_with_hermes_and_no_claude_credentials(
        repo: Path, tmp_path: Path, monkeypatch, capsys) -> None:
    import json

    env = {k: v for k, v in _REAL_ENV.items()
           if k not in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY")
           and not k.startswith("CLAUDE_")}
    for name in list(os.environ):
        monkeypatch.delenv(name)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent) + os.pathsep + env["PATH"])
    runs = tmp_path / "runs"
    code = cli.main(["evaluate", "simple", "--host", "hermes", "--model", FREE,
                     "--owner-model", FREE, "--rounds", "0", "--max-minutes", "20",
                     "--max-exchanges", "2", "--runs-dir", str(runs), "--root", str(repo)])
    out = capsys.readouterr().out
    assert code == 0, out
    (score,) = runs.glob("*/score.json")
    assert "checks_total" in json.loads(score.read_text("utf-8"))
    assert ":free" in _everything_written(runs, out)
    # iaso's hooks ran inside Hermes: the scratch repository's prompt hook logged the
    # agent's turns as coming from Hermes through the hook, not by hand
    prompts = [json.loads(line) for path in runs.rglob("prompts.jsonl")
               for line in path.read_text("utf-8").splitlines() if line.strip()]
    from_hermes = [p for p in prompts if p.get("host") == "hermes"]
    assert from_hermes, f"no iaso prompt hook fired inside Hermes: {prompts}"
    assert all(p.get("via") == "hook" for p in from_hermes), from_hermes
    # the only other entries are the run's own record of the task it hands over
    assert all(p.get("via") == "turn" for p in prompts if p.get("host") != "hermes"), prompts


@pytest.mark.sr("SR-477")
@fake_needs_exe()
def test_ex1_hermes_defaults_every_role_to_the_free_model_never_haiku(
        repo: Path, tmp_path: Path, monkeypatch, capsys) -> None:
    fake = install_fake_hermes(tmp_path / "fake", json_answer=OWNER_SAYS_NOTHING,
                               reply="I wrote nothing yet.")
    _without_claude(monkeypatch, fake)
    runs = tmp_path / "runs"
    code = cli.main(["evaluate", "simple", "--host", "hermes", "--rounds", "0", "--no-limits",
                     "--runs-dir", str(runs), "--root", str(repo)])
    assert code == 0, capsys.readouterr().out
    models = [c["model"] for c in fake.calls() if c["argv"][:1] != ["profile"]]
    assert models and all(m == FREE for m in models), models
    (used,) = runs.glob("*/models.json")
    assert "haiku" not in used.read_text("utf-8")


@pytest.mark.sr("SR-477")
def test_hermes_refuses_a_model_that_is_not_an_openrouter_id(
        repo: Path, tmp_path: Path, monkeypatch, capsys) -> None:
    fake = install_fake_hermes(tmp_path / "fake")
    _without_claude(monkeypatch, fake)
    code = cli.main(["evaluate", "simple", "--host", "hermes", "--owner-model", "haiku",
                     "--rounds", "0", "--no-limits", "--root", str(repo)])
    assert code == 2
    assert "haiku" in capsys.readouterr().out
    assert fake.calls() == []


@pytest.mark.sr("SR-344")
def test_hermes_gets_no_key_but_the_openrouter_one():
    """report-95c8be62: Hermes may run python, so other keys and tokens stay out."""
    from iaso.evaluate import hermes_host

    env = {"HOME": "/h", "GH_TOKEN": "x", "STRIPE_API_KEY": "x", "OPENAI_API_KEY": "x",
           "ANTHROPIC_API_KEY": "x", "CLAUDE_CODE_OAUTH_TOKEN": "x", "OPENROUTER_API_KEY": "r"}
    assert hermes_host.clean_env(env) == {"HOME": "/h", "OPENROUTER_API_KEY": "r"}
