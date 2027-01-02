"""The band's press on a new study opens the browser room on it (SR-294 EX-3, EX-4).

An ordinary study opens through the panel's key check. A reviewed design preview opens
through the plan's publication path (SR-492). The panel's room capability is derived from
its key, which the agent never holds. A press starts a new room if the panel's room is
unavailable. ``room.json`` in the session folder keeps the origin only."""

from __future__ import annotations

import hashlib
import http.client
import os
import secrets
import subprocess
import sys
import urllib.parse
import webbrowser
from contextlib import closing
from pathlib import Path
from typing import Any

from iaso import study
from iaso.paths import state_dir
from iaso.understand import files

ROOM_FILE = "room.json"


def room_token(key: str) -> str:
    return hashlib.sha256(b"iaso-room:" + bytes.fromhex(key)).hexdigest()


def _alive(origin: str, token: str) -> bool:
    try:
        port = urllib.parse.urlsplit(origin).port
        if port is None or origin != f"http://127.0.0.1:{port}":
            return False
        # A direct connection ignores proxy variables and cannot follow a redirect.
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=2)) as conn:
            conn.request("GET", "/api/studies", headers={"Authorization": "Bearer " + token})
            return conn.getresponse().status == 200
    except (OSError, ValueError, http.client.HTTPException):
        return False


def _start(root: Path, token: str) -> str:
    """``iaso ui`` on a free port, detached from this process (it outlives the press), the
    capability on its stdin; the origin it prints."""
    env = {**os.environ, "IASO_AGENT_SESSION": "", "PYTHONUTF8": "1"}
    from iaso.background import launch

    child = launch(  # kind "room": the sweep leaves it to run as long as it lives (INT-160)
        [sys.executable, "-P", "-m", "iaso", "ui", "--root", str(root), "--port", "0",
         "--token-stdin"], root=root, kind="room", stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, env=env, text=True)
    assert child.stdin is not None and child.stdout is not None
    child.stdin.write(token + "\n")
    child.stdin.close()
    line = child.stdout.readline()      # "Iaso: http://127.0.0.1:<port>/#token=..."
    child.stdout.close()
    origin = line.partition("Iaso: ")[2].partition("/#")[0].strip()
    if not origin.startswith("http://127.0.0.1:"):
        raise OSError("the browser room did not start")
    return origin


def _room(root: Path, session: str, key: str) -> tuple[str, str]:
    """``(origin, token)`` of this panel's room, started when it is not running."""
    token = room_token(key)
    path = files.session_dir(root, session) / ROOM_FILE
    held = files.read_json(path)
    origin = str(held.get("origin") or "") if isinstance(held, dict) else ""
    if not origin or not _alive(origin, token):
        origin = _start(root, token)
        files.write_json_atomic(path, {"origin": origin})
    return origin, token


def open_study(root: Path, session: str, key: str, slug: str) -> dict[str, Any]:
    """Open the room on ``slug`` (starting it when this panel's room is not running), then
    mark the study opened so the band's line goes."""
    if study.get(root, slug)["status"] not in study.WRITTEN:   # LookupError: no such study
        raise LookupError("the study is not written yet")
    origin, token = _room(root, session, key)
    webbrowser.open(f"{origin}/?study={urllib.parse.quote(slug)}#token={token}")
    opened = study.mark(root, slug, "opened")
    return {"origin": origin, "slug": slug, "status": opened["status"]}


def open_overview(root: Path, session: str, key: str) -> dict[str, Any]:
    """Open the room on the overview page (SR-665), starting it when it is not running."""
    origin, token = _room(root, session, key)
    if not webbrowser.open(f"{origin}/?page=overview#token={token}"):
        raise OSError("the default browser did not open")
    return {"origin": origin, "page": "overview"}


def open_loop(root: Path, session: str, key: str) -> dict[str, Any]:
    """Open the room on the loop's page (SR-715), on this session's open loop when it has one."""
    from iaso.understand import cmd_intent, loops

    mine = [d for tree in loops.checkouts(root) for _, d in cmd_intent.loops(tree.path, session)
            if not d.get("handed_to") and not cmd_intent._passed(d, "build")]
    which = str(max(mine, key=lambda d: str(d.get("opened_at") or ""))["digest"]).removeprefix(
        "sha256:")[:12] if mine else ""
    origin, token = _room(root, session, key)
    if not webbrowser.open(f"{origin}/?page=loop" + (f"&loop={which}" if which else "")
                           + f"#token={token}"):
        raise OSError("the default browser did not open")
    return {"origin": origin, "page": "loop", "loop": which}


def open_design_preview(root: Path, slug: str) -> None:
    """Open the newly published preview once, using a fresh local room capability."""
    found = study.get(root, slug)
    if found.get("design_preview") != "yes":
        raise LookupError("This study is not a design preview")
    if found["status"] != "new":
        return
    claim = state_dir(root) / "cache" / "preview-opens" / slug
    claim.parent.mkdir(parents=True, exist_ok=True)
    try:
        claim.touch(exist_ok=False)
    except FileExistsError:
        return
    try:
        reopen_written_study(root, slug)
    except (OSError, webbrowser.Error):
        claim.unlink(missing_ok=True)
        raise


def reopen_written_study(root: Path, slug: str) -> None:
    """Open a written study from the owner's explicit CLI action or preview publication."""
    # WRITTEN includes "new", the state of a preview just published by the plan gate.
    if study.get(root, slug)["status"] not in study.WRITTEN:
        raise LookupError("the study is not written yet")
    token = secrets.token_urlsafe(32)
    origin = _start(root, token)
    url = f"{origin}/?study={urllib.parse.quote(slug)}#token={token}"
    if not webbrowser.open(url):
        raise OSError("the default browser did not open")
    study.mark(root, slug, "opened")
