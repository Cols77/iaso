"""SR-344, SR-345: one run against a claude double and an owner double."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from iaso import usage
from iaso.evaluate import run
from iaso.evaluate.tasks import Task


@pytest.fixture(autouse=True)
def no_scratch_left(tmp_path_factory, monkeypatch):
    """report-0ab44aff: a run leaves no iaso-eval-* folder in the temp folder."""
    import tempfile

    temp = tmp_path_factory.mktemp("systemp")
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    yield
    assert list(temp.glob("iaso-eval-*")) == []


class Claude:
    """Records (model, session_id, message); always answers 'ok'."""

    def __init__(self, capped_at=None):
        self.calls, self.capped_at = [], capped_at

    def __call__(self, binary, scratch, message, *, model, session_id, system, timeout_s, env,
                 max_turns=None, ask=None):
        self.calls.append((model, session_id, message))
        self.limits = (timeout_s, max_turns)
        return {"text": "ok", "session_id": "s1", "error": "",
                "capped": self.capped_at == len(self.calls)}


class Owner:
    def __init__(self, asks):
        self.asks, self.calls = asks, 0

    def answer(self, brief, request, reply):
        self.calls += 1
        return {"asks": self.asks, "answer": "ans"}


def task(tmp_path: Path) -> Task:
    (tmp_path / "checks").mkdir(exist_ok=True)
    return Task("simple", "agent", "owner", ["one", "two"], tmp_path / "checks")


def go(tmp_path, claude, owner=None, model="haiku", limits=None):
    return run.run_task(tmp_path / "root", task(tmp_path), model=model, owner=owner or Owner(False),
                        runs_dir=tmp_path / "runs", claude=claude, binary="claude",
                        limits=limits or {"exchanges": 3})


@pytest.mark.sr("SR-344")
def test_the_run_leaves_a_run_folder_and_no_scratch_repository(tmp_path):
    claude = Claude()
    result = go(tmp_path, claude)
    assert not result.scratch.exists() and not result.scratch.parent.exists()
    assert [c[2] for c in claude.calls] == ["one", "two"]
    for name in ("transcript.jsonl", "score.json", "issues.jsonl", ".iaso"):
        assert (result.run_dir / name).exists()
    assert json.loads((result.run_dir / "score.json").read_text())["checks_total"] == 0


@pytest.mark.sr("SR-344")
def test_the_model_is_passed_and_named_in_the_folder(tmp_path):
    claude = Claude()
    result = go(tmp_path, claude, model="sonnet")
    assert {c[0] for c in claude.calls} == {"sonnet"}
    assert result.run_dir.name.endswith("-simple-sonnet")


@pytest.mark.sr("SR-344")
def test_no_claude_raises_before_any_folder(tmp_path, monkeypatch):
    monkeypatch.setattr("iaso.hosts.claude_code.claude_binary", lambda path=None: None)
    with pytest.raises(RuntimeError, match="claude command was not found"):
        run.run_task(tmp_path / "root", task(tmp_path), model="haiku", owner=Owner(False),
                     runs_dir=tmp_path / "runs", claude=Claude())
    assert not (tmp_path / "runs").exists()


@pytest.mark.sr("SR-344")
def test_a_capped_turn_is_marked_and_the_next_request_is_sent(tmp_path):
    claude = Claude(capped_at=1)
    result = go(tmp_path, claude)
    turns = [json.loads(x) for x in (result.run_dir / "transcript.jsonl").read_text().splitlines()]
    assert [t["source"] for t in turns if t["role"] == "agent"] == ["capped", ""]
    assert [c[2] for c in claude.calls] == ["one", "two"]


@pytest.mark.sr("SR-345")
def test_an_owner_who_always_asks_is_answered_three_times(tmp_path):
    claude, owner = Claude(), Owner(True)
    result = go(tmp_path, claude, owner)
    assert result.unanswered == 2   # both requests end on a reply that still asks
    assert [c[2] for c in claude.calls] == ["one", "ans", "ans", "ans", "two", "ans", "ans", "ans"]


@pytest.mark.sr("SR-345")
def test_an_owner_who_asks_nothing_is_called_once_per_request(tmp_path):
    claude, owner = Claude(), Owner(False)
    result = go(tmp_path, claude, owner)
    assert owner.calls == 2 and len(claude.calls) == 2 and result.unanswered == 0


@pytest.mark.sr("SR-344")
def test_claude_turn_lets_the_agent_run_python_and_iaso(tmp_path, monkeypatch):
    """The headless call allows the shell commands the task needs and puts the benchmark
    interpreter's iaso command on the agent's PATH (found in the first live run)."""
    import subprocess
    import sys

    seen = {}

    def fake_run(argv, **kw):
        seen.update(argv=argv, env=kw["env"])
        return subprocess.CompletedProcess(argv, 0, json.dumps(
            {"result": "ok", "session_id": "s9", "num_turns": 2}), "")

    monkeypatch.setattr(run.proctree, "run", fake_run)
    got = run.claude_turn("claude", tmp_path, "hi", model="haiku", session_id=None,
                          system="brief", timeout_s=5)
    assert got["session_id"] == "s9" and not got["capped"]
    assert "Bash(python:*)" in seen["argv"] and "Bash(iaso:*)" in seen["argv"]
    assert seen["env"]["PATH"].startswith(str(Path(sys.executable).parent))


@pytest.mark.sr("SR-344")
def test_claude_turn_is_never_an_attended_session(tmp_path, monkeypatch):
    """eval-52810e26: ``claude -p`` has no question tool, so the headless agent's hooks must not
    take it for the attended session that launched the benchmark: that session's
    CLAUDE_CODE_SESSION_ATTENDED=1 would make the stop and ask gate send the agent after a
    question tool it cannot find, turn after turn."""
    import subprocess

    seen = {}

    def fake_run(argv, **kw):
        seen.update(env=kw["env"])
        return subprocess.CompletedProcess(argv, 0, json.dumps(
            {"result": "ok", "session_id": "s9", "num_turns": 1}), "")

    monkeypatch.setattr(run.proctree, "run", fake_run)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ATTENDED", "1")
    run.claude_turn("claude", tmp_path, "hi", model="haiku", session_id=None, system="brief",
                    timeout_s=5)
    assert seen["env"].get("CLAUDE_CODE_SESSION_ATTENDED") != "1"
    run.claude_turn("claude", tmp_path, "hi", model="haiku", session_id=None, system="brief",
                    timeout_s=5, env={"PATH": "", "CLAUDE_CODE_SESSION_ATTENDED": "1"})
    assert seen["env"].get("CLAUDE_CODE_SESSION_ATTENDED") != "1"


@pytest.mark.sr("SR-344")
def test_two_runs_in_one_second_get_their_own_run_folders(tmp_path, monkeypatch):
    """Two runs of one task and model started in the same second never collide on the folder
    (the run folder name is stamped to the second)."""
    real = run.time.strftime
    monkeypatch.setattr(run.time, "strftime", lambda fmt, *a: "20261031T120000"
                        if fmt == "%Y%m%dT%H%M%S" else real(fmt, *a))
    first, second = go(tmp_path, Claude()), go(tmp_path, Claude())
    assert first.run_dir != second.run_dir
    assert (first.run_dir / "score.json").is_file() and (second.run_dir / "score.json").is_file()


@pytest.mark.sr("SR-345")
def test_without_limits_the_owner_answers_until_the_agent_stops_asking(tmp_path):
    """DEC-308: no limit by default; a named limit applies, and no turn or time cap is passed."""
    class Tires(Owner):
        def answer(self, brief, request, reply):
            self.calls += 1
            return {"asks": self.calls % 6 != 0, "answer": "ans"}
    claude = Claude()
    result = go(tmp_path, claude, Tires(True), limits=run.NO_LIMITS)
    assert result.unanswered == 0 and [c[2] for c in claude.calls].count("ans") == 10
    assert claude.limits == (None, None)
    named = Claude()
    go(tmp_path, named, Owner(False), limits={"turns": 7, "minutes": 2})
    assert named.limits[1] == 7 and 0 < named.limits[0] <= 120


@pytest.mark.sr("SR-344")
def test_claude_turn_gives_the_agent_the_stand_in_question_tool(tmp_path, monkeypatch):
    """DEC-407: with ``ask`` the headless call registers the stand-in MCP server, allows its
    tool, tells the agent to use it, and flags the hooks that a question tool is present; the
    owner's brief sits in a file outside the scratch repository."""
    import subprocess

    from iaso.hosts.claude_code import ask_gate

    seen = {}

    def fake_run(argv, **kw):
        config = json.loads(Path(argv[argv.index("--mcp-config") + 1]).read_text())
        seen.update(argv=argv, env=kw["env"], config=config, cwd=kw["cwd"])
        server = config["mcpServers"][ask_gate.STAND_IN_SERVER]
        seen["ask"] = json.loads(Path(server["env"]["IASO_ASK_CONFIG"]).read_text())
        return subprocess.CompletedProcess(argv, 0, json.dumps({"result": "ok"}), "")

    monkeypatch.setattr(run.proctree, "run", fake_run)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ATTENDED", "1")
    ask = {"brief": "hidden", "request": "one", "owner_model": "haiku"}
    run.claude_turn("claude", tmp_path, "hi", model="haiku", session_id=None, system="brief",
                    timeout_s=5, ask=ask)
    argv = seen["argv"]
    assert ask_gate.STAND_IN_TOOL in argv[argv.index("--allowedTools"):]
    assert argv[argv.index("--append-system-prompt") + 1].startswith("brief")
    assert ask_gate.STAND_IN_TOOL in argv[argv.index("--append-system-prompt") + 1]
    server = seen["config"]["mcpServers"][ask_gate.STAND_IN_SERVER]
    assert server["args"] == ["-P", "-m", "iaso.evaluate.ask_server"]
    assert seen["ask"] == ask and str(tmp_path) not in server["env"]["IASO_ASK_CONFIG"]
    assert seen["env"][ask_gate.STAND_IN_ENV] == "1"
    assert seen["env"].get("CLAUDE_CODE_SESSION_ATTENDED") != "1"


@pytest.mark.sr("SR-344")
def test_claude_turn_without_ask_adds_no_question_tool(tmp_path, monkeypatch):
    """Without ``ask`` there is no stand-in: no MCP config, no allowed tool, no hook flag."""
    import subprocess

    from iaso.hosts.claude_code import ask_gate

    seen = {}

    def fake_run(argv, **kw):
        seen.update(argv=argv, env=kw["env"])
        return subprocess.CompletedProcess(argv, 0, json.dumps({"result": "ok"}), "")

    monkeypatch.setattr(run.proctree, "run", fake_run)
    monkeypatch.delenv(ask_gate.STAND_IN_ENV, raising=False)
    run.claude_turn("claude", tmp_path, "hi", model="haiku", session_id=None, system="brief",
                    timeout_s=5)
    assert "--mcp-config" not in seen["argv"] and ask_gate.STAND_IN_TOOL not in seen["argv"]
    assert ask_gate.STAND_IN_ENV not in seen["env"]


@pytest.mark.sr("SR-344")
def test_the_scratch_repository_hears_the_stand_in_tool(tmp_path):
    """DEC-407: the scratch settings log the stand-in's answers with the question-answer hook."""
    from iaso.hosts.claude_code import ask_gate

    scratch = run.scratch_repo(tmp_path)
    groups = json.loads((scratch / ".claude" / "settings.json").read_text())["hooks"]["PostToolUse"]
    (heard,) = [g for g in groups if g["matcher"] == ask_gate.STAND_IN_TOOL]
    assert heard["hooks"][0]["command"].endswith("hook question-answer")


@pytest.mark.sr("SR-567")
def test_the_scratch_repository_checks_a_stand_in_call_first(tmp_path):
    """As the plugin's hooks.json: a question a real session is refused is refused here too."""
    from iaso.hosts.claude_code import ask_gate

    scratch = run.scratch_repo(tmp_path)
    groups = json.loads((scratch / ".claude" / "settings.json").read_text())["hooks"]["PreToolUse"]
    (checked,) = [g for g in groups if g["matcher"] == ask_gate.STAND_IN_TOOL]
    assert checked["hooks"][0]["command"].endswith("hook pre-tool")


@pytest.mark.sr("SR-396")
def test_the_stand_in_answer_is_logged_before_the_agent_goes_on(tmp_path):
    """report-787ac9d0: the scripted owner answers at once and the agent's next step captures
    the evaluator pick, which reads the logged answer (``proof.require_pick``): a hook the host
    runs in the background logs it too late, and the pick is refused."""
    from iaso.hosts.claude_code import ask_gate

    scratch = run.scratch_repo(tmp_path)
    groups = json.loads((scratch / ".claude" / "settings.json").read_text())["hooks"]["PostToolUse"]
    (heard,) = [g for g in groups if g["matcher"] == ask_gate.STAND_IN_TOOL]
    assert not any(hook.get("async") for hook in heard["hooks"])


@pytest.mark.sr("SR-344")
def test_the_scratch_repository_has_a_judge_by_default(tmp_path):
    """eval-8ba65c4a: with no judge named, the agent's capture is never checked, and the agent
    may not change the config to fix that."""
    from iaso.config import load_config

    scratch = run.scratch_repo(tmp_path)
    assert load_config(scratch).judgment.backend == "judge"


@pytest.mark.sr("SR-344")
def test_the_run_judges_with_the_judge_of_the_repository_it_runs_from(tmp_path):
    """The credential's provider is the host's: the preset default would look for another key."""
    from iaso.config import load_config

    root = tmp_path / "root"
    (root / ".iaso").mkdir(parents=True)
    (root / ".iaso" / "config.yaml").write_text(
        "judgment:\n  backend: jev\n  jev:\n    provider: openrouter\n", encoding="utf-8")
    kept = tmp_path / "kept"
    shutil.copytree(go(tmp_path, Claude()).run_dir / ".iaso", kept / ".iaso")
    judgment = load_config(kept).judgment
    assert judgment.backend == "judge"
    assert judgment.judge["credential_env"] == "OPENROUTER_API_KEY"


@pytest.mark.sr("SR-344")
def test_the_scratch_repository_tests_with_the_hosts_python(tmp_path):
    """report-e1a601a7: the scratch tests run where pytest is, the host project's interpreter."""
    from iaso.config import load_config

    host = tmp_path / "host"
    (host / ".venv" / "bin").mkdir(parents=True)
    (host / ".venv" / "bin" / "python").write_text("", encoding="utf-8")
    (host / ".iaso").mkdir()
    scratch = run.scratch_repo(tmp_path / "s", host=host)
    assert load_config(scratch).verify.python == str(host / ".venv" / "bin" / "python")
    assert load_config(run.scratch_repo(tmp_path / "t")).verify.python == sys.executable


def test_a_new_run_folder_removes_the_older_runs_of_its_series(tmp_path: Path) -> None:
    """report-d5a411ff: runs of one series do not pile up; other series are left alone."""
    for n in ("20260101T000001-proof-SR-1", "20260101T000002-proof-SR-1",
              "20260101T000003-proof-SR-1", "20260101T000001-proof-SR-2"):
        (tmp_path / n).mkdir()
    new = run._new_run_dir(tmp_path, "20260101T000004-proof-SR-1")
    assert sorted(d.name for d in tmp_path.iterdir()) == [
        "20260101T000001-proof-SR-2", "20260101T000003-proof-SR-1", new.name]


@pytest.mark.sr("SR-346")
def test_a_question_put_through_the_tool_is_in_the_transcript_and_the_score(tmp_path):
    """A live agent asked three times through the tool and its score said 0 questions."""
    class Asks(Claude):
        def __call__(self, *args, **kw):
            return {**super().__call__(*args, **kw),
                    "asked": [{"question": "Colour?\\n- red", "answer": "red"}]}

    result = go(tmp_path, Asks())
    turns = [json.loads(x) for x in (result.run_dir / "transcript.jsonl").read_text().splitlines()]
    assert [(t["role"], t["source"]) for t in turns[:4]] == [
        ("owner", "script"), ("agent", "question"), ("owner", "scripted-owner"), ("agent", "")]
    assert (result.score["questions_asked"], result.score["questions_answered"]) == (2, 2)


@pytest.mark.sr("SR-344")
def test_the_agent_is_told_the_iaso_command_it_may_run(tmp_path, monkeypatch):
    """With no iaso on the PATH the skills said ``uv run --no-sync iaso``: every step refused."""
    import shutil

    monkeypatch.setenv("PATH", str(Path(shutil.which("git")).parent))
    scratch = run.scratch_repo(tmp_path)
    skill = scratch / ".claude" / "skills" / "iaso-intent" / "SKILL.md"
    assert "`iaso intent open --wait`" in skill.read_text(encoding="utf-8")
    settings = scratch / ".claude" / "settings.json"
    assert "uv run --no-sync" not in settings.read_text(encoding="utf-8")


@pytest.mark.sr("SR-344")
def test_the_evaluator_gets_no_key_but_its_login_and_the_judges(monkeypatch, tmp_path):
    """report-95c8be62: the evaluator may run python, so other keys and tokens stay out."""
    import subprocess

    seen = []

    def fake_run(argv, **kw):
        seen.append(kw["env"])
        return subprocess.CompletedProcess(argv, 0, json.dumps({"result": "ok"}), "")

    monkeypatch.setattr(run.proctree, "run", fake_run)
    env = {"PATH": "", "HOME": "/h", "GH_TOKEN": "x", "STRIPE_API_KEY": "x",
           "ANTHROPIC_API_KEY": "a", "CLAUDE_CODE_OAUTH_TOKEN": "c",
           "OPENAI_API_KEY": "o", "OPENROUTER_API_KEY": "r"}
    run._claude_call("claude", tmp_path, "hi", model="haiku", session_id=None, system="",
                     timeout_s=5, env=env, max_turns=None, extra=[], tools=[])
    run._codex_call("codex", tmp_path, "hi", model="", resume=False, system="", timeout_s=5,
                    env=env, extra=[], answer=tmp_path / "answer.txt")
    claude, codex = ({k for k in got if k.endswith(("_TOKEN", "_API_KEY"))} for got in seen)
    assert claude == {"ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "OPENROUTER_API_KEY"}
    assert codex == {"OPENAI_API_KEY", "OPENROUTER_API_KEY"}
    assert all(got["HOME"] == "/h" for got in seen)


def test_a_codex_call_is_counted_with_its_host(tmp_path: Path, monkeypatch) -> None:
    """report-e52fa781: only Claude's calls were, so the totals left Codex out."""
    from iaso import usage

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.setattr(run.proctree, "run", lambda argv, **kw: subprocess.CompletedProcess(
        argv, 1, "", "boom"))
    got = run._codex_call("codex", tmp_path, "hi", model="m", resume=False, system="",
                          timeout_s=5, env={}, extra=[], answer=tmp_path / "answer.txt")
    monkeypatch.undo()
    run.record_use(tmp_path, "proof SR-001", "m", 1.0, got)
    row = json.loads((tmp_path / ".git" / usage.FILE).read_text(encoding="utf-8"))
    assert (row["host"], row["result"], row["input"]) == ("codex", "error", None)
    assert "proof SR-001 m: 1 calls (1 failed, 1 of unknown use)" in usage.totals(tmp_path)[0]


def _env_given(monkeypatch, tmp_path: Path, env: dict, host: str = "claude") -> dict:
    """The environment the evaluator's own process gets when iaso's has ``env``."""
    seen = []

    def fake_run(argv, **kw):
        seen.append(kw["env"])
        return subprocess.CompletedProcess(argv, 0, json.dumps({"result": "ok"}), "")

    monkeypatch.setattr(run.proctree, "run", fake_run)
    if host == "codex":
        run._codex_call("codex", tmp_path, "hi", model="", resume=False, system="", timeout_s=5,
                        env=env, extra=[], answer=tmp_path / "answer.txt")
    else:
        run._claude_call("claude", tmp_path, "hi", model="haiku", session_id=None, system="",
                         timeout_s=5, env=env, max_turns=None, extra=[], tools=[])
    return seen[0]


@pytest.mark.sr("SR-344")
@pytest.mark.parametrize("host", ["claude", "codex"])
def test_the_evaluator_gets_no_secret_under_another_usual_name(monkeypatch, tmp_path, host):
    """report-95c8be62: not every secret's name ends in _API_KEY or _TOKEN."""
    secrets = ("OAUTH_CLIENT_SECRET", "AWS_SECRET_ACCESS_KEY", "AWS_ACCESS_KEY_ID",
               "AWS_BEARER_TOKEN_BEDROCK", "GITHUB_PAT", "DB_PASSWORD", "IASO_WORKER",
               "PGPASSWORD", "MYSQL_PWD", "SMTP_PASS", "SSH_PASSPHRASE", "NPM_CONFIG__AUTHTOKEN",
               "NGROK_AUTHTOKEN", "STRIPE_API_KEYS", "GITHUB_TOKENS", "APP_SECRETS")
    needed = {"CODEX_HOME": str(tmp_path), "HTTPS_PROXY": "p", "SSL_CERT_FILE": "c",
              "GOPATH": "g", "SSH_KEY_PATH": "k", "PWD": "/w", "OLDPWD": "/o",
              "CLAUDE_CODE_MAX_OUTPUT_TOKENS": "9", "MAX_THINKING_TOKENS": "9",
              "CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS": "9", "GIT_CONFIG_COUNT": "1",
              "GIT_CONFIG_KEY_0": "safe.directory", "GIT_CONFIG_VALUE_0": "*"}
    got = _env_given(monkeypatch, tmp_path, {**dict.fromkeys(secrets, "x"), **needed}, host)
    assert not set(secrets) & set(got)
    assert needed.items() <= got.items()


@pytest.mark.sr("SR-344")
@pytest.mark.parametrize("login", [
    {"GIT_CONFIG_KEY_0": "url.https://x-access-token:FAKE@github.com/.insteadOf",
     "GIT_CONFIG_VALUE_0": "https://github.com/"},
    {"GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
     "GIT_CONFIG_VALUE_0": "AUTHORIZATION: basic FAKE"},
    {"GIT_CONFIG_PARAMETERS": "'http.extraheader'='AUTHORIZATION: basic FAKE'"}])
def test_the_evaluator_gets_no_login_from_gits_settings(monkeypatch, tmp_path, login):
    got = _env_given(monkeypatch, tmp_path, {"GIT_CONFIG_COUNT": "1", **login, "GOPATH": "g"})
    assert "GOPATH" in got and not [k for k in got if k.startswith("GIT_CONFIG")]


@pytest.mark.sr("SR-344")
def test_the_evaluator_keeps_the_login_its_provider_is_set_to(monkeypatch, tmp_path):
    aws = {"AWS_SECRET_ACCESS_KEY": "a", "ACME_KEY": "k", "OTHER_KEY": "o"}
    bedrock = _env_given(monkeypatch, tmp_path, {**aws, "CLAUDE_CODE_USE_BEDROCK": "1"})
    assert "AWS_SECRET_ACCESS_KEY" in bedrock and "ACME_KEY" not in bedrock
    config = tmp_path / "config.toml"
    config.write_text('model_provider = "acme"\n[model_providers.acme]\nenv_key = "ACME_KEY"\n'
                      '[model_providers.other]\nenv_key = "OTHER_KEY"\n')
    env = {**aws, "CODEX_HOME": str(tmp_path)}
    assert set(aws) & set(_env_given(monkeypatch, tmp_path, env, "codex")) == {"ACME_KEY"}
    config.write_text('model_provider = "amazon-bedrock"\n')
    assert set(aws) & set(_env_given(monkeypatch, tmp_path, env, "codex")) == {
        "AWS_SECRET_ACCESS_KEY"}


@pytest.mark.sr("SR-344")
@pytest.mark.parametrize("switch,kept", [
    ("CLAUDE_CODE_USE_BEDROCK", "AWS_SECRET_ACCESS_KEY"),
    ("CLAUDE_CODE_USE_MANTLE", "AWS_SECRET_ACCESS_KEY"),
    ("CLAUDE_CODE_USE_ANTHROPIC_AWS", "AWS_SECRET_ACCESS_KEY"),
    ("CLAUDE_CODE_USE_FOUNDRY", "AZURE_CLIENT_SECRET")])
def test_a_cloud_login_is_kept_only_when_its_switch_is_on(monkeypatch, tmp_path, switch, kept):
    """report-95c8be62: Claude Code logs in to each of these with the cloud's own variables."""
    cloud = {"AWS_SECRET_ACCESS_KEY": "a", "AZURE_CLIENT_SECRET": "z"}
    on = _env_given(monkeypatch, tmp_path, {**cloud, switch: "1"})
    assert set(cloud) & set(on) == {kept}
    off = _env_given(monkeypatch, tmp_path, {**cloud, switch: "0"})
    assert not set(cloud) & set(off)


@pytest.mark.sr("SR-344")
def test_the_evaluator_keeps_the_client_certificate_claude_logs_in_with(monkeypatch, tmp_path):
    mtls = {"CLAUDE_CODE_CLIENT_CERT": "c", "CLAUDE_CODE_CLIENT_KEY": "k",
            "CLAUDE_CODE_CLIENT_KEY_PASSPHRASE": "p"}
    assert mtls.items() <= _env_given(monkeypatch, tmp_path, mtls).items()


@pytest.mark.sr("SR-344")
@pytest.mark.parametrize("host", ["claude", "codex"])
def test_a_named_key_does_not_keep_the_secrets_its_name_begins(monkeypatch, tmp_path, host):
    """report-95c8be62: the project chooses the judge's name, so as a prefix it let others in."""
    (tmp_path / "config.toml").write_text(
        'model_provider = "acme"\n[model_providers.acme]\nenv_key = "ACME_KEY"\n')
    others = {"TEAM_KEY_ADMIN_TOKEN": "x", "ACME_KEY_ADMIN_TOKEN": "x",
              "OPENROUTER_API_KEY_ADMIN": "x"}
    env = {**others, "TEAM_KEY": "j", "ACME_KEY": "k", "OPENROUTER_API_KEY": "r",
           run.EVAL_JUDGE_ENV: "TEAM_KEY", "CODEX_HOME": str(tmp_path)}
    got = _env_given(monkeypatch, tmp_path, env, host)
    assert not set(others) & set(got)
    assert {"TEAM_KEY", "OPENROUTER_API_KEY"} <= set(got)
    assert ("ACME_KEY" in got) == (host == "codex")


def _pre_tool(scratch: Path, tool: str, tool_input: dict) -> str:
    """What the scratch repository's registered PreToolUse hooks answer for one call."""
    groups = json.loads((scratch / ".claude" / "settings.json").read_text())["hooks"]["PreToolUse"]
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(scratch),
           "PYTHONPATH": str(Path(run.__file__).resolve().parents[2]),
           "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", "")}
    env.pop("IASO_JOB", None)
    data = json.dumps({"session_id": "s1", "cwd": str(scratch), "tool_name": tool,
                       "tool_input": tool_input})
    return "".join(
        subprocess.run(hook["command"], shell=True, input=data, capture_output=True, text=True,
                       cwd=scratch, env=env, timeout=60).stdout
        for group in groups if re.fullmatch(group.get("matcher") or ".*", tool)
        for hook in group["hooks"])


@pytest.mark.sr("SR-344")
def test_the_scratch_repository_refuses_a_hand_edit_of_a_record(tmp_path):
    """report-be4231dc: the plugin's pre-tool hook carries the record guard; the scratch
    repository runs it, so a proof that an edit of a record is refused is checked live."""
    scratch = run.scratch_repo(tmp_path)
    record = scratch / ".iaso" / "requirements" / "SR-001.md"
    assert '"deny"' in _pre_tool(scratch, "Edit", {"file_path": str(record)})
    assert '"deny"' in _pre_tool(scratch, "Bash",
                                 {"command": "echo x > .iaso/requirements/SR-001.md"})
    # the scripted task is done in the scratch checkout itself: ordinary work stays allowed
    assert _pre_tool(scratch, "Write", {"file_path": str(scratch / "app.py")}) == ""


def _codex_refuses(scratch: Path, tool: str, text: str) -> str:
    """Why the PreToolUse hook installed for Codex refuses a call, "" when it does not."""
    (group,) = json.loads((scratch / ".codex" / "hooks.json").read_text())["hooks"]["PreToolUse"]
    data = {"hook_event_name": "PreToolUse", "session_id": "s1", "cwd": str(scratch),
            "tool_name": tool, "tool_input": {"command": text}}
    out = subprocess.run(group["hooks"][0]["command"], shell=True, input=json.dumps(data),
                         capture_output=True, text=True, cwd=scratch, check=True,
                         timeout=60).stdout
    shown = json.loads(out or "{}").get("hookSpecificOutput") or {}
    return shown["permissionDecisionReason"] if shown.get("permissionDecision") == "deny" else ""


def _hermes_refuses(tool: str, args: dict) -> str:
    """Why the plugin installed for Hermes refuses a call, "" when it does not."""
    from iaso.hosts.hermes import install

    source = (install.plugin_dir() / "plugin.py").read_text(encoding="utf-8")
    plugin = {"__name__": "iaso_hermes_scratch"}
    exec(compile(source, "plugin.py", "exec"), plugin)
    refused = plugin["pre_tool_call"](session_id="s1", tool_name=tool, args=args)
    return refused["message"] if refused else ""


@pytest.mark.sr("SR-384")
@pytest.mark.sr("SR-259")
@pytest.mark.parametrize("agent", ["codex", "hermes"])
def test_the_codex_and_hermes_scratch_takes_the_tasks_edits_and_no_hand_edit_of_a_record(
        tmp_path, monkeypatch, agent):
    """report-47ecc6c7: the scripted task is done in the scratch checkout on every host. The
    installed hook runs as its own process: the test's own has no guard of main's checkout."""
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    monkeypatch.setenv("PYTHONPATH", str(Path(run.__file__).resolve().parents[2]))
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"])
    scratch = run.scratch_repo(tmp_path, agent=agent, judge_model="m")
    monkeypatch.chdir(scratch)

    def edit(path: str) -> str:
        if agent == "hermes":
            return _hermes_refuses("write_file", {"path": path, "content": "x = 1\n"})
        return _codex_refuses(scratch, "apply_patch",
                              f"*** Begin Patch\n*** Add File: {path}\n+x = 1\n*** End Patch\n")

    def shell(command: str) -> str:
        return (_hermes_refuses("terminal", {"command": command}) if agent == "hermes"
                else _codex_refuses(scratch, "Bash", command))

    assert edit("app.py") == ""
    assert shell("echo x > app.py") == shell("git add app.py && git commit -m app") == ""
    record = ".iaso/requirements/SR-001.md"
    assert "iaso capture" in edit(record)
    assert "iaso capture" in shell(f"echo x > {record}")


@pytest.mark.sr("SR-477")
@pytest.mark.parametrize("paid", [True, False])
def test_report_482c4deb_a_hermes_case_spends_no_more_than_its_project_may(
        tmp_path, monkeypatch, capsys, paid):
    from iaso.config import LEVELS, load_config, model_of
    from iaso.evaluate import hermes_host

    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    host = tmp_path / "host"
    (host / ".iaso").mkdir(parents=True)
    (host / ".iaso" / "config.yaml").write_text(
        f"understand:\n  paid_fallback: {str(paid).lower()}\n", encoding="utf-8")
    config = load_config(run.scratch_repo(tmp_path / "s", host=host, agent="hermes",
                                          judge_model="x/y:free"))
    assert config.understand.paid_fallback is paid
    assert {model_of(config, level, "hermes") for level in LEVELS} == {"x/y:free"}
    capsys.readouterr()
    assert hermes_host.paid_allowed(host) is paid       # a free run says what still costs
    assert ("still ask heygen/" in capsys.readouterr().out) is not paid


def test_the_scratch_hook_matches_the_tools_and_time_limit_the_plugin_does(tmp_path):
    from iaso.hosts.claude_code import install

    plugin = Path(__file__).resolve().parents[2] / "plugin" / "hooks" / "hooks.json"
    (group,) = json.loads(plugin.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    assert install.PLUGIN_PRE_TOOL_MATCHER == group["matcher"]
    settings = json.loads((run.scratch_repo(tmp_path) / ".claude" / "settings.json").read_text())
    (scratch,) = [g for g in settings["hooks"]["PreToolUse"] if g["matcher"] == group["matcher"]]
    # report-be4231dc: a hung pre-tool hook is cut as soon as the plugin's would be
    assert scratch["hooks"][0]["timeout"] == group["hooks"][0]["timeout"]


@pytest.mark.sr("SR-344")
def test_the_agent_keeps_the_key_variable_the_repositorys_judge_names(monkeypatch, tmp_path):
    """report-95c8be62: the judge's key may have a name of its own; a case's agent reaches it."""
    from iaso.capture.configfile import update_section
    from iaso.commands import init_repo

    root = tmp_path / "root"
    root.mkdir()
    init_repo(root)
    update_section(root, "judgment", {"backend": "judge",
                                      "judge": {"credential_env": "TEAM_API_KEY"}})
    monkeypatch.setenv("TEAM_API_KEY", "j")
    monkeypatch.setenv("OTHER_KEY", "o")
    given = []

    def claude(*args, env, **kw):
        given.append(env)
        return {"text": "ok", "session_id": "s1", "error": "", "capped": False}

    go(tmp_path, claude)
    got = _env_given(monkeypatch, tmp_path, given[0])
    assert got.get("TEAM_API_KEY") == "j" and "OTHER_KEY" not in got


@pytest.mark.sr("SR-717")
def test_a_continued_session_costs_its_last_total_not_the_sum_of_them(tmp_path):
    """Claude Code prices a resumed session as a whole: each turn is logged at its own share."""
    totals = iter((0.10, 0.25))

    class Priced(Claude):
        def __call__(self, *a, **kw):
            return {**super().__call__(*a, **kw),
                    "raw": json.dumps({"total_cost_usd": next(totals)})}

    subprocess.run(["git", "init", "-q", str(tmp_path / "root")], check=True)
    result = go(tmp_path, Priced())
    assert json.loads((result.run_dir / "score.json").read_text())["usd"] == 0.25
    rows = (tmp_path / "root" / ".git" / usage.FILE).read_text().splitlines()
    assert [round(json.loads(r)["cost_usd"], 2) for r in rows] == [0.10, 0.15]
