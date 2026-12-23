"""SR-633: the owner's comment on a part of the design page reaches the loop's agent."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest
from browser.test_server import auth, request
from understand import test_intent_loop
from understand.test_intent_loop import DIGEST, SESSION

from iaso.api import open_core
from iaso.study import comments, living
from iaso.understand import cmd_intent, coverage, files, loops

intent = test_intent_loop.intent
PAGE = "p1"
BODY = "## Which loop\n\nIt.\n\n```mermaid\nflowchart LR\n    A --> B\n```\n\n## Status\n\nDrawn.\n"
SAID = {"part": "Diagram 1 in Which loop", "text": "The arrow goes  the other way"}


@pytest.fixture
def room(intent: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    from iaso.browser.server import make_server
    from iaso.browser.service import BrowserService

    monkeypatch.setattr(loops, "claude_sessions", lambda: {})
    path = cmd_intent.loop_path(intent, SESSION, DIGEST)
    cmd_intent.save(path, {**files.read_json(path), "intent": "INT-001", "preview_loop": PAGE})
    living.publish(intent, loop=PAGE, stage="sketch", title="It", body=BODY, records=[])
    httpd = make_server(BrowserService(intent), port=0, token="test-token")
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()
    thread.join()


def _send(room: Any, data: dict[str, str], headers: Any = None) -> tuple[int, Any]:
    status, body, _ = request(room, "POST", f"/api/studies/{living.draft(PAGE)}/comment", data,
                              **(auth(room) if headers is None else headers))
    return status, body


@pytest.mark.sr("SR-633")
def test_ex1_ex2_the_agent_reads_the_words_unchanged_with_their_part(room, intent):
    status, body = _send(room, SAID)
    assert status == 200
    [shown] = json.loads(body)["comments"]
    assert shown["read"] is False
    told = loops.message_label(loops.take_inbox(intent, SESSION))
    assert SAID["text"] in told and SAID["part"] in told and "question tool" in told
    assert [c["read"] for c in comments.of(intent, PAGE)] == [True]
    given = coverage._inputs(open_core(intent), SESSION, "INT-001", [], "")
    assert given["design_comments"] == [{"part": SAID["part"], "comment": SAID["text"]}]


@pytest.mark.sr("SR-633")
def test_ex3_without_the_rooms_token_nothing_reaches_the_agent(room, intent):
    assert _send(room, SAID, {})[0] in (401, 403)
    assert loops.take_inbox(intent, SESSION) == [] and comments.of(intent, PAGE) == []


@pytest.mark.sr("SR-633")
def test_a_part_the_page_does_not_have_is_refused(room):
    assert _send(room, {**SAID, "part": "Elsewhere"})[0] == 400


@pytest.mark.sr("SR-633")
def test_an_unread_comment_waits_for_the_session_that_takes_the_loop_over(room, intent):
    """DEC-1018: no session reads it; the page says it waits; the next session gets it."""
    assert _send(room, SAID)[0] == 200
    assert cmd_intent.run("intent", ["adopt", "--intent", "INT-001", "--from-session", SESSION,
                                     "--root", str(intent), "--session", "s-next"]) == 0
    assert [c["read"] for c in comments.of(intent, PAGE)] == [False]
    assert SAID["text"] in loops.message_label(loops.take_inbox(intent, "s-next"))
    assert [c["read"] for c in comments.of(intent, PAGE)] == [True]
