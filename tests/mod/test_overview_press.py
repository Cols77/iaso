"""The band's overview button (SR-665): ``iaso mod room --overview``, run by the panel with its
key, starts the workspace when it is not running and opens the browser on the overview page.
An agent's own run is refused by the check ``--study`` goes through (test_launch, SR-294 EX-2)."""

from __future__ import annotations

import pytest

from iaso.browser import launch
from mod.helpers import DIGEST, KEY, OTHER_KEY, run_mod

pytestmark = pytest.mark.sr("SR-665")

ORIGIN = "http://127.0.0.1:50123"


@pytest.fixture
def seen(repo, monkeypatch, capsys):
    """The panel registered, and no real workspace or browser."""
    assert run_mod(monkeypatch, capsys, repo, "hello", stdin={"key_digest": DIGEST})[0] == 0
    seen = {"started": [], "opened": [], "alive": False}
    monkeypatch.setattr(launch, "_start",
                        lambda root, token: seen["started"].append(token) or ORIGIN)
    monkeypatch.setattr(launch, "_alive", lambda origin, token: seen["alive"])
    monkeypatch.setattr(launch.webbrowser, "open",
                        lambda url: seen["opened"].append(url) or True)
    return seen


def test_665_ex6_the_press_starts_the_workspace_and_opens_the_overview(
        repo, seen, monkeypatch, capsys) -> None:
    code, answer, _ = run_mod(monkeypatch, capsys, repo, "room", "--overview", stdin={"key": KEY})
    token = launch.room_token(KEY)
    assert code == 0 and answer == {"origin": ORIGIN, "page": "overview"}
    assert seen["started"] == [token]
    assert seen["opened"] == [f"{ORIGIN}/?page=overview#token={token}"]
    seen["alive"] = True                    # a second press uses the workspace that runs
    assert run_mod(monkeypatch, capsys, repo, "room", "--overview", stdin={"key": KEY})[0] == 0
    assert len(seen["started"]) == 1 and len(seen["opened"]) == 2


@pytest.mark.parametrize("stdin", [{}, {"key": OTHER_KEY}])
def test_665_ex7_without_the_panels_key_nothing_opens(
        repo, seen, monkeypatch, capsys, stdin) -> None:
    assert run_mod(monkeypatch, capsys, repo, "room", "--overview", stdin=stdin)[0] == 3
    assert seen["started"] == [] and seen["opened"] == []


def test_665_a_browser_that_does_not_open_is_an_error(repo, seen, monkeypatch, capsys) -> None:
    monkeypatch.setattr(launch.webbrowser, "open", lambda url: False)
    code, _, err = run_mod(monkeypatch, capsys, repo, "room", "--overview", stdin={"key": KEY})
    assert code == 1 and "did not open" in err
