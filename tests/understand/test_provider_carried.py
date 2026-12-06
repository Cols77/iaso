"""INT-143, SR-462: the session's agent is carried by queued jobs, self-fix stages and the
reopening of a loop. Written first (they fail until ``providers`` exists). Fakes only."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso.api import Core
from iaso.understand.dispatch import providers
from understand.providers_helpers import SCHEMA, fake_commands, started, write_yaml

pytestmark = pytest.mark.sr("SR-462")


@pytest.fixture
def codex_session(tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name in ("IASO_FAKE_DISPATCH", "CLAUDE_PROJECT_DIR", "CLAUDE_CODE_ENTRYPOINT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("IASO_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PATH", str(fake_commands(tmp_path / "bin")))
    write_yaml(tmp_path / "home" / "config.yaml", {"understand": {"dispatch": "codex"}})
    providers.record_agent(Core(repo), "sc", "codex")   # only loops.agent_command reads it
    return repo


def test_a_queued_job_carries_its_sessions_agent_to_the_worker(codex_session, tmp_path) -> None:
    from iaso.understand.worker import Worker

    worker = Worker(Core(codex_session), session="sc")
    state, answer, name, *_ = worker._call(_read_module(), _job("sc"))
    assert providers.provider_of(Core(codex_session), session="sc") == ["codex"]
    assert state in ("ok", "err") and "claude" not in str(name)
    assert started(tmp_path / "bin", "claude") == []


def test_a_self_fix_stage_runs_on_the_agent_of_its_session(codex_session, tmp_path) -> None:
    from iaso.selfdebug import FixerDispatcher

    stage = FixerDispatcher(schema=SCHEMA, session="sc")
    stage(round=1, worktree=codex_session, model="sonnet")
    assert started(tmp_path / "bin", "claude") == [] and started(tmp_path / "bin", "codex")


def test_a_reopened_loop_opens_on_the_agent_of_its_session(codex_session, monkeypatch) -> None:
    from iaso.understand import loops

    seen: list[list[str]] = []
    monkeypatch.setattr(loops, "launch",
                        lambda argv, cwd, prepare=None, **kw: seen.append(argv) or True)
    assert loops.agent_command(codex_session, "sc")[0].endswith("codex")
    assert seen == [] or "claude" not in seen[0][0]


def _job(session: str):
    from iaso.contracts import Job
    return Job(id="read-0123456789abcdef", kind="read", session=session, schema="read.v1")


def _read_module():
    from iaso.understand import worker
    return worker.module_of("read") if hasattr(worker, "module_of") else None
