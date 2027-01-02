"""SR-474: Hermes on OpenRouter free models, a cheap paid fallback that is named, and no key
written to any file (DEC-698 orders the models; DEC-691 allows the paid one)."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
import yaml
from fakecommand import fake_needs_exe
from hosts.fake_hermes import install_fake_hermes, put_on_path
from hosts_helpers import git, make_project

from iaso import cli
from iaso.contracts import DispatchError, Job
from iaso.understand.dispatch import hermes as dispatch_hermes

_REAL_ENV = dict(os.environ)    # before the isolation fixtures strip HOME and the credentials

DEFAULT = "nvidia/nemotron-3-ultra-550b-a55b:free"
ALTERNATES = ["nvidia/nemotron-3.5-super-vl:free", "google/gemma-4-31b-it:free"]
PAID = "deepseek/deepseek-v4.1-flash-1017"
KEY_NAME = "OPENROUTER_API_KEY"
KEY = "sk-or-v1-0123456789abcdef0123456789abcdef-NOT-A-REAL-KEY"
SCHEMA = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}
JOB = Job(id="read-0123456789abcdef", kind="read", session="s1", schema="read.v1")

@pytest.fixture(autouse=True)
def _profiles_in_tmp(request, tmp_path: Path, monkeypatch) -> None:
    """Offline, throwaway Hermes profiles go under tmp_path, never the account's ~/.hermes;
    the live tests use the real profiles folder, where Hermes finds its own packages."""
    if request.node.get_closest_marker("hermes_live") is None:
        from iaso.hosts.hermes import models

        monkeypatch.setattr(models, "profiles_root", lambda: tmp_path / "profiles")



@pytest.fixture
def project(repo: Path, write_record) -> Path:
    make_project(repo, write_record)
    git(repo, "checkout", "-q", "-b", "feature")
    return repo


@pytest.fixture
def hermes_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "hermes-home"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    return home


def _setup(project: Path, capsys) -> tuple[int, str]:
    code = cli.main(["hosts", "install", "hermes", "--model-setup", "--root", str(project)])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def _everywhere(*roots: Path) -> list[Path]:
    return [p for root in roots for p in root.rglob("*") if p.is_file() and ".git" not in p.parts]


@pytest.mark.sr("SR-474")
def test_ex1_model_setup_writes_the_free_chain_and_the_key_only_in_hermes_secrets(
        project: Path, hermes_home: Path, monkeypatch, capsys) -> None:
    (hermes_home / "config.yaml").write_text(
        "agent:\n  max_turns: 7\ndisplay:\n  skin: plain\nmodel:\n  default: some/old:free\n",
        "utf-8")
    monkeypatch.setenv(KEY_NAME, KEY)
    code, out = _setup(project, capsys)
    assert code == 0, out
    config = yaml.safe_load((hermes_home / "config.yaml").read_text("utf-8"))
    assert config["model"]["provider"] == "openrouter"
    assert config["model"]["base_url"] == "https://openrouter.ai/api/v1"
    assert config["model"]["default"] == DEFAULT and config["model"]["default"].endswith(":free")
    chain = config["fallback_providers"]
    assert all(entry["provider"] == "openrouter" for entry in chain)
    # DEC-698: the free alternates in order, the paid model only last
    assert [e["model"] for e in chain if e["model"] != DEFAULT] == [*ALTERNATES, PAID]
    # what the owner had stays
    assert config["agent"] == {"max_turns": 7} and config["display"] == {"skin": "plain"}
    # Hermes loads iaso's project plugin only when the profile enables it
    assert "iaso" in config["plugins"]["enabled"]
    # DEC-712: the key is in Hermes's own secrets file, owner-only, and nowhere else; not printed
    assert KEY not in out
    secrets_file = hermes_home / ".env"
    assert f"{KEY_NAME}={KEY}" in secrets_file.read_text("utf-8").splitlines()
    assert os.name == "nt" or stat.S_IMODE(secrets_file.stat().st_mode) == 0o600
    for path in _everywhere(hermes_home, project):
        if path != secrets_file:
            assert KEY.encode() not in path.read_bytes(), path


@pytest.mark.sr("SR-474")
def test_ex1_model_setup_keeps_the_other_secrets_and_replaces_an_old_key(
        project: Path, hermes_home: Path, monkeypatch, capsys) -> None:
    (hermes_home / ".env").write_text(
        f"TELEGRAM_TOKEN=abc\nexport {KEY_NAME}=old-key\nOTHER=1", "utf-8")
    monkeypatch.setenv(KEY_NAME, KEY)
    assert _setup(project, capsys)[0] == 0
    lines = (hermes_home / ".env").read_text("utf-8").splitlines()
    assert lines == ["TELEGRAM_TOKEN=abc", "OTHER=1", f"{KEY_NAME}={KEY}"]


@pytest.mark.sr("SR-474")
def test_ex1_model_setup_twice_changes_nothing(project: Path, hermes_home: Path,
                                               monkeypatch, capsys) -> None:
    monkeypatch.setenv(KEY_NAME, KEY)
    assert _setup(project, capsys)[0] == 0
    first = (hermes_home / "config.yaml").read_bytes()
    assert _setup(project, capsys)[0] == 0
    assert (hermes_home / "config.yaml").read_bytes() == first


@pytest.mark.sr("SR-474")
def test_model_setup_dry_run_writes_nothing(project: Path, hermes_home: Path,
                                            monkeypatch, capsys) -> None:
    monkeypatch.setenv(KEY_NAME, KEY)
    code = cli.main(["hosts", "install", "hermes", "--model-setup", "--dry-run",
                     "--root", str(project)])
    out = capsys.readouterr().out
    assert code == 0
    assert "nothing written" in out
    assert not (hermes_home / "config.yaml").exists()


@pytest.mark.sr("SR-474")
def test_ex3_model_setup_without_the_key_names_the_variable_and_changes_nothing(
        project: Path, hermes_home: Path, tmp_path: Path, monkeypatch, capsys) -> None:
    fake = install_fake_hermes(tmp_path / "fake")
    put_on_path(monkeypatch, fake)
    monkeypatch.delenv(KEY_NAME, raising=False)
    _code, out = _setup(project, capsys)
    assert KEY_NAME in out
    assert not (hermes_home / "config.yaml").exists()
    assert fake.calls() == []


def _dispatch(fake_model: str, steps: list[str]):
    delegate = dispatch_hermes.HermesCliDelegate()
    return dispatch_hermes.HermesDispatcher(delegate=delegate, model=fake_model, timeout_s=30).run(
        JOB, system="Answer.", user="{}", schema=SCHEMA, on_step=steps.append)


@pytest.mark.sr("SR-474")
def test_ex3_a_job_without_the_key_runs_nothing_and_names_the_variable(
        hermes_home: Path, tmp_path: Path, monkeypatch) -> None:
    (hermes_home / "config.yaml").write_text(
        "model:\n  provider: openrouter\n  default: " + DEFAULT + "\n", "utf-8")
    fake = install_fake_hermes(tmp_path / "fake", json_answer='{"n": 1}')
    put_on_path(monkeypatch, fake)
    monkeypatch.delenv(KEY_NAME, raising=False)
    with pytest.raises(DispatchError) as caught:
        _dispatch(DEFAULT, [])
    assert KEY_NAME in str(caught.value) or KEY_NAME in getattr(caught.value, "message", "")
    assert fake.calls() == []


@pytest.mark.sr("SR-474")
@fake_needs_exe()
def test_ex2_every_free_model_rate_limited_retries_once_on_the_paid_one_and_says_so(
        hermes_home: Path, tmp_path: Path, monkeypatch) -> None:
    (hermes_home / "config.yaml").write_text(
        "model:\n  provider: openrouter\n  default: " + DEFAULT + "\n", "utf-8")
    fake = install_fake_hermes(tmp_path / "fake", fail_free=True, json_answer='{"n": 1}')
    put_on_path(monkeypatch, fake)
    monkeypatch.setenv(KEY_NAME, KEY)
    steps: list[str] = []
    assert _dispatch(DEFAULT, steps) == {"n": 1}
    models = fake.models()
    assert models[0] == DEFAULT
    assert models[-1] == PAID and models.count(PAID) == 1      # retried once, last
    assert all(m.endswith(":free") for m in models[:-1])
    assert any(PAID in step for step in steps), steps          # the run names the paid model


@pytest.mark.sr("SR-474")
@fake_needs_exe()
def test_ex2_a_free_answer_is_never_reported_as_paid(
        hermes_home: Path, tmp_path: Path, monkeypatch) -> None:
    (hermes_home / "config.yaml").write_text(
        "model:\n  provider: openrouter\n  default: " + DEFAULT + "\n", "utf-8")
    fake = install_fake_hermes(tmp_path / "fake", json_answer='{"n": 2}')
    put_on_path(monkeypatch, fake)
    monkeypatch.setenv(KEY_NAME, KEY)
    steps: list[str] = []
    assert _dispatch(DEFAULT, steps) == {"n": 2}
    assert fake.models() == [DEFAULT]
    assert not any(PAID in step or "paid" in step.lower() for step in steps), steps


# ---------------------------------------------------------------------------- live

LIVE = pytest.mark.skipif(
    not (_REAL_ENV.get("IASO_LIVE_HERMES") == "1" and _REAL_ENV.get(KEY_NAME)
         and shutil.which("hermes", path=_REAL_ENV.get("PATH", ""))),
    reason="live: set IASO_LIVE_HERMES=1 with OPENROUTER_API_KEY in the environment and "
           "hermes installed")


@pytest.mark.hermes_live
@pytest.mark.sr("SR-474")
@LIVE
def test_ex1_live_hermes_answers_from_a_free_model_and_no_file_holds_the_key(
        project: Path, tmp_path: Path, monkeypatch, capsys) -> None:
    """The real Hermes in a fresh profile set up by iaso: the usage report names a :free model
    and no file under the profile or the project holds the key."""
    import json

    from hosts.hermes_live_profile import GUARD_BYPASS, live_profile

    hermes_bin = shutil.which("hermes", path=_REAL_ENV["PATH"])
    with live_profile(hermes_bin, _REAL_ENV) as home:
        env = {**_REAL_ENV, **GUARD_BYPASS, "HERMES_HOME": str(home)}
        monkeypatch.setenv("HERMES_HOME", str(home))
        monkeypatch.setenv(KEY_NAME, _REAL_ENV[KEY_NAME])
        code, out = _setup(project, capsys)
        assert code == 0, out
        usage = tmp_path / "usage.json"
        done = subprocess.run(
            [hermes_bin, "-z", "Reply with the single word PONG.", "--usage-file", str(usage)],
            capture_output=True, text=True, env=env, timeout=240, cwd=tmp_path)
        assert done.returncode == 0, done.stderr[-400:]
        assert "PONG" in done.stdout.upper()
        assert json.loads(usage.read_text("utf-8"))["model"].endswith(":free")
        secrets_file = home / ".env"
        assert os.name == "nt" or stat.S_IMODE(secrets_file.stat().st_mode) == 0o600
        for path in _everywhere(home, project):
            if path != secrets_file:
                assert _REAL_ENV[KEY_NAME].encode() not in path.read_bytes(), path


@pytest.mark.sr("SR-476")
def test_model_setup_also_installs_iaso_for_hermes(project: Path, hermes_home: Path,
                                                   monkeypatch, capsys) -> None:
    monkeypatch.setenv(KEY_NAME, KEY)
    code, out = _setup(project, capsys)
    assert code == 0, out
    assert (hermes_home / "plugins" / "iaso" / "plugin.py").exists(), out
    assert not (project / ".hermes" / "plugins" / "iaso").exists()


@pytest.mark.sr("SR-474")
def test_ex4_an_evaluation_profile_holds_the_key_and_is_deleted_after(
        tmp_path: Path, monkeypatch) -> None:
    from iaso.hosts.hermes import models

    fake = install_fake_hermes(tmp_path / "fake")
    put_on_path(monkeypatch, fake)
    monkeypatch.setenv(KEY_NAME, KEY)
    with models.throwaway_profile(shutil.which("hermes")) as home:
        assert home.parent == tmp_path / "profiles"
        secrets_file = home / ".env"
        assert f"{KEY_NAME}={KEY}" in secrets_file.read_text("utf-8").splitlines()
        assert os.name == "nt" or stat.S_IMODE(secrets_file.stat().st_mode) == 0o600
        config = yaml.safe_load((home / "config.yaml").read_text("utf-8"))
        assert config["model"]["default"] == DEFAULT
    assert not home.exists()


@pytest.mark.sr("SR-474")
def test_the_proof_evaluator_profile_is_registered_with_hermes(tmp_path: Path, monkeypatch,
                                                               repo: Path) -> None:
    """report-ad5490b7: a profile folder made by hand is not one Hermes knows, so its shared
    gateway counts one profile, stays parked and refuses the evaluator's session
    ("Gateway inaccessible: profile_parked"). The proof evaluator installs no plugin, so its
    profile is made with ``hermes profile create`` before any session runs."""
    import contextlib

    from iaso.evaluate import hermes_host, proofcheck
    from iaso.hosts.hermes import models

    fake = install_fake_hermes(tmp_path / "fake")
    put_on_path(monkeypatch, fake)
    monkeypatch.setenv("FAKE_HERMES_PROFILES", str(tmp_path / "profiles"))
    monkeypatch.setenv(KEY_NAME, KEY)
    with models.throwaway_profile(shutil.which("hermes"), register=True) as home:
        assert (home / ".env").is_file()
        name = home.name
    created = [c["argv"] for c in fake.calls() if c["argv"][:2] == ["profile", "create"]]
    assert created and created[0][-1] == name
    assert not home.exists()

    # the proof evaluator asks for a registered profile
    asked: list[dict] = []
    monkeypatch.setattr(models, "throwaway_profile",
                        lambda binary, **kw: asked.append(kw)
                        or contextlib.nullcontext(tmp_path / "p"))
    monkeypatch.setattr(hermes_host, "missing", lambda: None)
    monkeypatch.setattr(proofcheck, "_evaluate", lambda *a, **k: None)
    proofcheck.evaluate(repo, "SR-001", "subject", claude=lambda *a, **k: {},
                        binary=shutil.which("hermes"), host="hermes")
    assert asked and asked[0].get("register") is True


@pytest.mark.sr("SR-474")
@pytest.mark.parametrize("delete", ["missing", "timeout"])
def test_ex4_the_key_never_outlives_an_evaluation_profile_whose_delete_fails(
        delete: str, tmp_path: Path, monkeypatch) -> None:
    from iaso.hosts.hermes import models

    monkeypatch.setenv(KEY_NAME, KEY)
    binary = str(tmp_path / "no-hermes")         # missing: the delete cannot even start
    if delete == "timeout":
        put_on_path(monkeypatch, install_fake_hermes(tmp_path / "fake"))
        binary = shutil.which("hermes")
        real = subprocess.run

        def hangs(args, *a, **k):
            if "profile" in args:
                raise subprocess.TimeoutExpired(args, 120)
            return real(args, *a, **k)

        monkeypatch.setattr(models.subprocess, "run", hangs)
    with models.throwaway_profile(binary) as home:
        assert (home / ".env").is_file()
    assert not (home / ".env").exists() and not home.exists()


@pytest.mark.sr("SR-474")
@pytest.mark.parametrize("hangs", [True, False])
def test_the_model_chain_shares_the_one_time_limit(hangs: bool, tmp_path: Path,
                                                   monkeypatch) -> None:
    from types import SimpleNamespace

    from iaso.contracts import timed_out
    from iaso.hosts.hermes import models

    put_on_path(monkeypatch, install_fake_hermes(tmp_path / "fake"))
    monkeypatch.setenv(KEY_NAME, KEY)
    clock = [1000.0]
    monkeypatch.setattr(dispatch_hermes, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    given: list[float] = []

    def once(self, command, model, env, timeout_s):
        given.append(timeout_s)
        if hangs:                    # each model runs to its limit
            clock[0] += timeout_s
            raise timed_out(timeout_s)
        clock[0] += 10               # each model fails fast
        raise DispatchError("run", "rate limited")

    monkeypatch.setattr(dispatch_hermes.HermesCliDelegate, "_once", once)
    with pytest.raises(DispatchError):
        dispatch_hermes.HermesCliDelegate().delegate("p", tools=(), model=DEFAULT,
                                                     timeout_s=60, job_id="j")
    chain = len(models.chain(DEFAULT))
    assert given == ([60] if hangs else [60, 50, 40, 30][:chain])   # never past 60 s in all


@pytest.mark.sr("SR-474")
def test_report_482c4deb_a_chain_that_fails_names_the_models_it_asked(monkeypatch) -> None:
    def once(self, command, model, env, timeout_s):
        raise DispatchError("run", "rate limited")

    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setattr(dispatch_hermes.HermesCliDelegate, "_once", once)
    monkeypatch.setattr(dispatch_hermes.HermesCliDelegate, "_binary", lambda self: "/bin/hermes")
    with pytest.raises(DispatchError) as caught:
        dispatch_hermes.HermesCliDelegate(paid_fallback=False).delegate(
            "p", tools=(), model=DEFAULT, timeout_s=60, job_id="j")
    said = str(caught.value)
    assert DEFAULT in said and "rate limited" in said and PAID not in said


@pytest.mark.sr("SR-474")
@pytest.mark.parametrize("model, calls", [
    (DEFAULT, [DEFAULT]),                                   # its chain already ended on PAID
    ("anthropic/claude-x", ["anthropic/claude-x", PAID]),   # no chain: one paid retry
    ("haiku", ["haiku", PAID]),
])
def test_the_evaluation_calls_the_paid_model_at_most_once(model: str, calls: list[str],
                                                          monkeypatch) -> None:
    from iaso.evaluate import hermes_host

    seen: list[str] = []

    def base(self, prompt, *, tools, model, timeout_s, job_id):
        seen.append(model)
        if model != PAID:
            raise DispatchError("run", "the model failed")
        self.used_model = model
        return "ok"

    monkeypatch.setattr(dispatch_hermes.HermesCliDelegate, "delegate", base)
    log = hermes_host.ModelLog()
    delegate = hermes_host.FallbackDelegate("judge", log, env={})
    try:
        delegate.delegate("p", tools=(), model=model, timeout_s=5, job_id="j")
    except DispatchError:
        pass
    assert seen == calls
    assert log.paid == (["judge"] if PAID in calls else [])


@pytest.mark.sr("SR-474")
def test_paid_fallback_off_keeps_every_hermes_path_on_free_models(
        hermes_home: Path, tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    from iaso.config import UnderstandConfig
    from iaso.evaluate import hermes_host
    from iaso.hosts.hermes import models
    from iaso.understand import dispatch

    assert UnderstandConfig().paid_fallback is True          # DEC-691's default stays
    assert models.chain(DEFAULT)[-1] == PAID
    assert PAID not in models.chain(DEFAULT, paid_fallback=False)
    fake = install_fake_hermes(tmp_path / "fake", fail_free=True, json_answer='{"n": 1}')
    put_on_path(monkeypatch, fake)
    monkeypatch.setenv(KEY_NAME, KEY)
    # the dispatcher built from the config: every free model fails, the job fails with a reason
    understand = UnderstandConfig(dispatch="hermes", model=DEFAULT, paid_fallback=False)
    core = SimpleNamespace(config=SimpleNamespace(understand=understand), root=None)
    with pytest.raises(DispatchError) as caught:
        dispatch.configured(core).run(JOB, system="Answer.", user="{}", schema=SCHEMA,
                                      on_step=lambda _s: None)
    assert str(caught.value)
    # the evaluator's delegate: no second call on the paid model
    delegate = hermes_host.FallbackDelegate("judge", hermes_host.ModelLog(), paid_fallback=False)
    with pytest.raises(DispatchError):
        delegate.delegate("p", tools=(), model=DEFAULT, timeout_s=30, job_id="j")
    # the evaluator's work turn
    out = hermes_host.hermes_turn("hermes", tmp_path, "m", model=DEFAULT, session_id=None,
                                  system="s", timeout_s=30, paid_fallback=False)
    assert out["error"]
    assert PAID not in fake.models()


@pytest.mark.sr("SR-474")
def test_an_evaluation_profile_never_touches_the_process_environment(
        tmp_path: Path, monkeypatch) -> None:
    """report-ebef4ca0: the key went into os.environ around setup and back out, which threads
    running evaluator groups at once could interleave, leaving it there for later children. It
    now goes straight to setup; with paid_fallback False the profile's fallbacks are free."""
    from iaso.hosts.hermes import models

    put_on_path(monkeypatch, install_fake_hermes(tmp_path / "fake"))
    monkeypatch.delenv(KEY_NAME, raising=False)
    before = dict(os.environ)
    with models.throwaway_profile(shutil.which("hermes"), env={KEY_NAME: KEY},
                                  paid_fallback=False) as home:
        assert dict(os.environ) == before
        assert f"{KEY_NAME}={KEY}" in (home / ".env").read_text("utf-8").splitlines()
        config = yaml.safe_load((home / "config.yaml").read_text("utf-8"))
        fallbacks = [f["model"] for f in config["fallback_providers"]]
        assert fallbacks and all(m.endswith(":free") for m in fallbacks)
    assert dict(os.environ) == before


@pytest.mark.sr("SR-474")
def test_ex4_profiles_an_evaluator_left_behind_lose_their_key_and_go(
        tmp_path: Path, monkeypatch) -> None:
    """report-ba4b4059 (live smoke 2026-12-07): evaluators killed by a terminal's timeout left
    four profiles with the key file in them. The next profile sweeps every one whose process is
    gone (and one named the old way, once an hour old), keeping those of live processes."""
    import json
    import time

    from iaso.hosts.hermes import models

    put_on_path(monkeypatch, install_fake_hermes(tmp_path / "fake"))
    monkeypatch.setenv(KEY_NAME, KEY)
    root = models.profiles_root()
    gone = subprocess.Popen(["true"])
    gone.wait()                                      # a process id nobody holds any more
    here, there = models._host(), "another-host"
    names = {"dead": (f"iaso-eval-{gone.pid}-aaaa1111", here),
             "live": (f"iaso-eval-{os.getpid()}-bbbb2222", here),
             "elsewhere": (f"iaso-eval-{gone.pid}-eeee5555", there),   # a shared home
             "old": ("iaso-eval-cccc3333", None), "young": ("iaso-eval-dddd4444", None),
             "digits": ("iaso-eval-12345678", None)}            # old-style, not a process id
    for name, host in names.values():
        (root / name).mkdir(parents=True)
        (root / name / ".env").write_text(f"{KEY_NAME}={KEY}\n", "utf-8")
        if host:
            (root / name / models.OWNER_FILE).write_text(json.dumps({"host": host}), "utf-8")
    broken = root / f"iaso-eval-{gone.pid}-ffff6666"                 # cannot be cleaned
    (broken / ".env").mkdir(parents=True)
    (broken / models.OWNER_FILE).write_text(json.dumps({"host": here}), "utf-8")
    hour_ago = time.time() - models.LEFT_BEHIND_S - 60
    os.utime(root / names["old"][0], (hour_ago, hour_ago))
    with models.throwaway_profile(shutil.which("hermes")) as home:
        assert home.name.startswith(f"iaso-eval-{os.getpid()}-")
        assert json.loads((home / models.OWNER_FILE).read_text("utf-8"))["host"] == here
        gone_now = {k for k, (n, _h) in names.items() if not (root / n).exists()}
        assert gone_now == {"dead", "old"}
        assert (root / names["live"][0] / ".env").exists()
    assert not home.exists()


@pytest.mark.sr("SR-474")
def test_ex4_a_profile_with_no_host_marker_is_swept_only_once_old(
        tmp_path: Path, monkeypatch) -> None:
    """batch-ten review: a <pid>-<hex> profile with no host marker (killed between its folder
    and its marker) was never taken, stranding its key file; it goes by the age rule."""
    import time

    from iaso.hosts.hermes import models

    put_on_path(monkeypatch, install_fake_hermes(tmp_path / "fake"))
    monkeypatch.setenv(KEY_NAME, KEY)
    root = models.profiles_root()
    gone = subprocess.Popen(["true"])
    gone.wait()
    old, young = root / f"iaso-eval-{gone.pid}-aaaa1111", root / f"iaso-eval-{gone.pid}-bbbb2222"
    running = root / f"iaso-eval-{os.getpid()}-cccc3333"   # a live evaluator past the hour
    for p in (old, young, running):
        p.mkdir(parents=True)
        (p / ".env").write_text(f"{KEY_NAME}={KEY}\n", "utf-8")
    hour_ago = time.time() - models.LEFT_BEHIND_S - 60
    for p in (old, running):
        os.utime(p, (hour_ago, hour_ago))
    with models.throwaway_profile(shutil.which("hermes")):
        assert not old.exists() and (young / ".env").exists() and (running / ".env").exists()
