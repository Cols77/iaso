"""SR-519 EX-5, DEC-260: a judge job that failed is retried with a larger budget than the last
time, and only the third failure in a row is a debug case."""

from __future__ import annotations

import json
import types
from pathlib import Path

import pytest

from iaso.api import open_core
from iaso.understand import dispatch, files, worker

pytestmark = pytest.mark.sr("SR-519")


def test_each_retry_gets_a_larger_budget(repo: Path, monkeypatch) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "x")        # the claude-code dispatcher
    core = open_core(repo)
    base = core.config.understand.timeout_s
    assert dispatch.configured(core).timeout_s == base
    token = dispatch.budget_scale.set(3)
    try:
        assert dispatch.configured(core).timeout_s == 3 * base
    finally:
        dispatch.budget_scale.reset(token)
    assert dispatch.configured(core).timeout_s == base


def test_the_scale_follows_the_failures_in_a_row(repo: Path) -> None:
    assert worker.budget_scale_for(repo, "s1") == 1
    path = files.failures_path(repo, "s1")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"v": 1, "consecutive": 2, "last": {}}), encoding="utf-8")
    assert worker.budget_scale_for(repo, "s1") == 3
    path.write_text(json.dumps({"v": 1, "consecutive": 40, "last": {}}), encoding="utf-8")
    assert worker.budget_scale_for(repo, "s1") == 4     # report-39f53dd5: it grew for good


def test_a_cascade_kind_also_runs_with_the_larger_budget(repo: Path, monkeypatch) -> None:
    seen: list[int] = []

    def cascade(core, job, **kw):
        seen.append(dispatch.budget_scale.get())
        return types.SimpleNamespace(answer={}, dispatcher="d", left=(), line="")

    module = types.SimpleNamespace(cascade=cascade, schema={}, Waiting=RuntimeError)
    monkeypatch.setattr(worker, "budget_scale_for", lambda root, session: 3)
    monkeypatch.setattr(worker.agents, "load", lambda kind: "")
    w = worker._Pass.__new__(worker._Pass)
    w.root, w.session, w.core = repo, "s1", None
    w._call(module, types.SimpleNamespace(kind="k", session="s1"))
    assert seen == [3] and dispatch.budget_scale.get() == 1
