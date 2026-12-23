"""The overview page's data and address (SR-665)."""

from __future__ import annotations

import json

import pytest

from browser.test_server import auth, request, server  # noqa: F401
from iaso import cli, overview

pytestmark = pytest.mark.sr("SR-665")

HELD = {"at": "2026-12-23T10:00:00Z", "project": "shop", "parts": []}


def test_665_the_page_gets_what_the_overview_reads(server, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(overview, "read", lambda root: HELD)
    status, body, _ = request(server, "GET", "/api/overview", **auth(server))
    assert status == 200 and json.loads(body) == HELD


def test_665_without_the_launch_link_nothing_is_read(server, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(overview, "read", lambda root: pytest.fail("read without the link"))
    assert request(server, "GET", "/api/overview")[0] == 401
    foreign = {**auth(server), "Origin": "http://evil.test"}
    assert request(server, "GET", "/api/overview", **foreign)[0] == 403
    assert request(server, "POST", "/api/overview", {}, **auth(server))[0] == 404


def test_665_the_workspace_prints_the_pages_address(repo, monkeypatch, capsys) -> None:
    from iaso.browser import server as module

    class Stub:
        origin, token = "http://127.0.0.1:8765", "demo"

        def serve_forever(self) -> None:
            raise KeyboardInterrupt

        def server_close(self) -> None:
            pass

    monkeypatch.setattr(module, "make_server", lambda service, **options: Stub())
    assert cli.main(["ui", "--root", str(repo)]) == 0
    first, second = capsys.readouterr().out.splitlines()
    assert first == "Iaso: http://127.0.0.1:8765/#token=demo"
    assert second == "Overview: http://127.0.0.1:8765/?page=overview#token=demo"
