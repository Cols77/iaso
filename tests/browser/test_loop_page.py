"""The loop's page (``looppage``, served by the room): the map set up from a recipe and saved under
a name (SR-715), and a running loop with what its checks did, changed while it runs (SR-716)."""

# ruff: noqa: F811 - fixtures imported from the sibling test modules
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest
from conftest import git
from core.test_levels import clean, machine  # noqa: F401
from understand.test_intent_loop import DIGEST, SESSION, _findings, _run
from understand.test_intent_loop import intent as intent  # noqa: PLC0414 - the fixture

from browser.test_server import auth, request
from iaso import levels, looppage, recipes
from iaso.api import open_core
from iaso.understand import cmd_intent, files, modelmenu, profile
from iaso.understand.dispatch import catalogue

LOOP = DIGEST.removeprefix("sha256:")[:12]
GATE = ("--intent", "INT-001", "--findings")


@pytest.fixture(autouse=True)
def this_session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(levels, "SESSION", SESSION)


@pytest.fixture
def room(intent: Path) -> Any:
    from iaso.browser.server import make_server
    from iaso.browser.service import BrowserService

    httpd = make_server(BrowserService(intent), port=0, token="test-token")
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()
    thread.join()


def _post(room: Any, path: str, data: dict) -> tuple[int, dict]:
    status, body, _ = request(room, "POST", path, data, **auth(room))
    return status, json.loads(body)


def _get(room: Any, path: str) -> dict:
    status, body, _ = request(room, "GET", path, **auth(room))
    assert status == 200, body
    return json.loads(body)


def _state(root: Path) -> dict:
    return files.read_json(cmd_intent.loop_path(root, SESSION, DIGEST))


@pytest.mark.sr("SR-715")
def test_every_check_and_every_part_is_on_the_map() -> None:
    assert {c for step in looppage.STEPS for c in step[4]} == set(levels.CHECKS)
    assert {p for step in looppage.STEPS for p in step[5]} == set(catalogue.PARTS) \
        == set(looppage.PARTS)
    assert {step[3] for step in looppage.STEPS} - {""} == set(recipes.SKIPS)


@pytest.mark.sr("SR-715")
def test_sr715_ex1_the_map_shows_each_step_set_as_each_recipe_says(room: Any) -> None:
    machine("preset: trial", "gate.form: block")
    got = _get(room, "/api/loop")
    assert [s["title"] for s in got["steps"]] == [
        "Your request", "Clarify", "Plan review", "Build", "Proof", "Merge", "At any time"]
    by = {r["name"]: r for r in got["recipes"]}
    assert [r["name"] for r in got["recipes"]] == ["", "trial", "landing", "clarify", "full"]
    assert by[""]["levels"]["gate.sketch"] == "warn" and by[""]["levels"]["gate.form"] == "block"
    assert by["full"]["levels"]["gate.sketch"] == "block"
    assert by["landing"]["levels"]["merge.tests"] == "block"
    assert got["checks"]["merge.owner-words"]["fixed"] and got["loops"][0]["id"] == LOOP


@pytest.mark.sr("SR-715")
def test_sr715_ex2_a_changed_map_is_saved_under_a_name_and_can_start_a_loop(room: Any) -> None:
    status, got = _post(room, "/api/recipes", {
        "from": "trial", "name": "My way", "levels": {"gate.sketch": "block"},
        "models": {"fixer": "claude-code:opus"}, "skip": ["plan"]})
    assert status == 200 and got["name"] == "My way"
    saved = recipes.find("my way")
    assert saved and saved.loop and saved.skip == ("plan",)
    assert saved.levels == {"preset": "trial", "gate.sketch": "block"}     # the rest follows trial
    assert saved.models == {"fixer": "claude-code:opus"}
    again = {"from": "My way", "name": "my WAY", "levels": {"gate.sketch": "off"}}
    status, got = _post(room, "/api/recipes", again)
    assert status == 409 and "already a recipe My way" in got["error"]
    assert _post(room, "/api/recipes", {**again, "replace": True})[0] == 200
    assert recipes.find("My way").levels["gate.sketch"] == "off"
    assert [p.name for p in recipes.folder().iterdir()] == ["My way.toml"]


@pytest.mark.sr("SR-715")
@pytest.mark.parametrize("asked", [
    {"name": "../out"}, {"name": ""}, {"name": "Hints only"}, {"name": "trial"},
    {"name": "x", "levels": {"guard.owner-words": "off"}},
    {"name": "x", "levels": {"*": "off"}}, {"name": "x", "levels": {"gate.form": "never"}},
    {"name": "x", "levels": {"gate.form": "off\nmerge.owner-words: off"}},
    {"name": "x", "levels": ["off"]}, {"name": "x", "skip": ["clarify"]},
    {"name": "x", "skip": "plan"},
    {"name": "x", "models": {"fixer": 'claude-code:opus"\nskip = ["proof"]'}},
])
def test_what_makes_no_sense_is_refused_and_nothing_is_saved(room: Any, asked: dict) -> None:
    assert _post(room, "/api/recipes", asked)[0] == 400
    assert not list(recipes.folder().glob("**/*")) if recipes.folder().exists() else True


@pytest.mark.sr("SR-715")
def test_sr715_ex3_without_the_owners_press_nothing_changes(
        room: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    for path in ("/api/recipes", f"/api/loop/{LOOP}"):
        data = {"name": "x", "levels": {"gate.form": "off"}}
        assert request(room, "POST", path, data, Origin=room.origin,
                       **{"Content-Type": "application/json"})[0] == 401      # no room key
        assert request(room, "POST", path, data, **{
            **auth(room), "Origin": "http://evil.test"})[0] == 403
    from iaso.mod.session import Refused

    monkeypatch.setattr("iaso.approvals.marker", lambda: SESSION)       # an agent's own shell
    with pytest.raises(Refused):
        looppage.save(Path("."), {"name": "x"})
    with pytest.raises(Refused):
        looppage.change(Path("."), LOOP, {"levels": {"gate.form": "off"}})
    assert recipes.find("x") is None


@pytest.mark.sr("SR-716")
def test_sr716_ex1_a_check_that_happens_shows_with_its_reason(room: Any, intent: Path) -> None:
    levels.set_loop(intent, ["trial"])
    assert _get(room, f"/api/loop/{LOOP}")["did"] == {}
    assert levels.stop("gate.sketch", "the sketch was not shown", intent) == ""
    got = _get(room, f"/api/loop/{LOOP}")
    assert got["step"] == "clarify" and got["did"]["gate.sketch"]["times"] == 1
    (event,) = got["did"]["gate.sketch"]["latest"]
    assert event["level"] == "warn" and event["why"] == "the sketch was not shown"
    levels.SESSION = "another"
    levels.stop("gate.form", "not this loop's", intent)
    assert "gate.form" not in _get(room, f"/api/loop/{LOOP}")["did"]


@pytest.mark.sr("SR-716")
def test_sr716_ex2_a_check_to_come_is_changed_and_the_record_says_so(
        room: Any, intent: Path, tmp_path: Path) -> None:
    levels.set_loop(intent, ["trial"])
    status, got = _post(room, f"/api/loop/{LOOP}", {
        "levels": {"gate.proof": "off", "gate.assumptions": "block"},
        "models": {"fixer": "claude-code:opus"}})
    assert status == 200 and got["levels"]["gate.proof"] == "off"
    levels.forget()
    assert levels.level("gate.proof", intent) == "off"
    assert levels.level("gate.assumptions", intent) == "block"
    assert levels.level("gate.sketch", intent) == "warn"        # the rest is as it was
    assert modelmenu.pick("fixer", intent) == ("claude-code", "opus")
    (change,) = got["changes"]
    assert {"what": "gate.proof", "from": "warn", "to": "off"} in change["changed"]
    assert got["recipe"] == "trial, changed"
    low = _findings(tmp_path)
    assert _run(intent, "gate", "clarify", *GATE, low) == 0
    assert _run(intent, "gate", "plan", *GATE, low) == 0
    assert _run(intent, "done", "--intent", "INT-001") == 0
    done = {e.kind: e.payload for e in open_core(intent).events()}
    assert done["intent-done"]["changes"][0]["changed"] == change["changed"]
    assert done["loop-setup"]["profile"]["name"] == "trial, changed"


@pytest.mark.sr("SR-716")
def test_sr716_ex3_what_already_ran_keeps_its_result_and_its_level(
        room: Any, intent: Path) -> None:
    levels.set_loop(intent, ["trial"])
    levels.stop("gate.sketch", "the sketch was not shown", intent)
    _status, got = _post(room, f"/api/loop/{LOOP}", {"levels": {"gate.sketch": "block"}})
    assert got["did"]["gate.sketch"]["latest"][0]["level"] == "warn"
    levels.forget()
    assert levels.stop("gate.sketch", "still not shown", intent) == "still not shown"
    latest = _get(room, f"/api/loop/{LOOP}")["did"]["gate.sketch"]["latest"]
    assert [e["level"] for e in latest] == ["block", "warn"]


@pytest.mark.sr("SR-716")
def test_a_change_made_while_a_gate_runs_is_not_lost(room: Any, intent: Path) -> None:
    path, before = cmd_intent.loop_path(intent, SESSION, DIGEST), _state(intent)
    _post(room, f"/api/loop/{LOOP}", {"levels": {"gate.proof": "off"}, "skip": ["proof"]})
    cmd_intent.save(path, {**before, "stopped": "the clarify gate"})    # read before the press
    held = _state(intent)
    assert held["stopped"] == "the clarify gate" and held["levels"]["gate.proof"] == "off"
    assert held["recipe"]["skip"] == ["proof"] and len(held["changes"]) == 1


@pytest.mark.sr("SR-716")
def test_the_plan_review_is_skipped_while_due_and_not_once_over(
        room: Any, intent: Path, tmp_path: Path) -> None:
    levels.set_loop(intent, ["trial"])
    low = _findings(tmp_path)
    assert _run(intent, "gate", "clarify", *GATE, low) == 0
    assert _state(intent)["step"] == "plan"
    assert _post(room, f"/api/loop/{LOOP}", {"skip": ["plan"]})[0] == 200
    assert _run(intent, "gate", "plan", *GATE, low) == 0
    held = _state(intent)
    assert held["step"] == "build" and held["stages"]["plan"]["state"] == "skipped"
    status, got = _post(room, f"/api/loop/{LOOP}", {"skip": []})
    assert status == 400 and "already over" in got["error"]


@pytest.mark.sr("SR-716")
def test_a_change_reaches_the_merge_of_the_loops_branch(room: Any, intent: Path) -> None:
    git(intent, "checkout", "-q", "-b", "intent/x")
    git(intent, "config", "branch.intent/x.iasoloop", profile._id(_state(intent)))
    assert levels.level("merge.links", intent) == "block"
    _post(room, f"/api/loop/{LOOP}", {"levels": {"merge.links": "off"}})
    levels.forget()
    assert levels.level("merge.links", intent) == "off"
    assert levels.level("merge.tests", intent) == levels.level("merge.owner-words", intent) \
        == "block"


@pytest.mark.sr("SR-716")
def test_a_loop_that_is_over_changes_no_more(room: Any, intent: Path) -> None:
    cmd_intent.loop_path(intent, SESSION, DIGEST).unlink()
    assert _post(room, f"/api/loop/{LOOP}", {"levels": {"gate.form": "off"}})[0] == 404


@pytest.mark.sr("SR-715")
def test_the_bands_press_opens_the_page_on_this_sessions_loop(
        intent: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    from mod.helpers import DIGEST as KEY_DIGEST
    from mod.helpers import KEY, run_mod

    from iaso.browser import launch

    seen: list[str] = []
    monkeypatch.setattr(launch, "_start", lambda *_a: "http://127.0.0.1:50123")
    monkeypatch.setattr(launch.webbrowser, "open", lambda url: seen.append(url) or True)
    assert run_mod(monkeypatch, capsys, intent, "hello", "--session", SESSION,
                   stdin={"key_digest": KEY_DIGEST})[0] == 0
    press = ("room", "--loop-map", "--session", SESSION)
    assert run_mod(monkeypatch, capsys, intent, *press, stdin={"key": "0" * 64})[0] != 0
    assert seen == []
    assert run_mod(monkeypatch, capsys, intent, *press, stdin={"key": KEY})[0] == 0
    assert seen == [f"http://127.0.0.1:50123/?page=loop&loop={LOOP}#token={launch.room_token(KEY)}"]


@pytest.mark.sr("SR-716")
def test_sr716_in_mains_folder_the_page_shows_the_guard_level_that_holds(
        repo: Path, tmp_path: Path) -> None:
    machine("guard.main: block")
    cmd_intent.open_loop(repo, SESSION, DIGEST)
    levels.set_loop(repo, ["trial"])
    got = looppage.loop(repo, LOOP)
    assert got["levels"]["guard.main"] == levels.level("guard.main", repo) == "block"
    assert got["later"]["guard.main"] == "warn" and "gate.sketch" not in got["later"]
    assert got["levels"]["gate.sketch"] == levels.level("gate.sketch", repo) == "warn"
    copy = tmp_path / "copy"
    git(repo, "worktree", "add", "-q", "-b", "copy", str(copy))
    assert _run(copy, "adopt") == 0
    got = looppage.loop(copy, LOOP)
    assert got["levels"]["guard.main"] == levels.level("guard.main", copy) == "warn"
    assert got["later"] == {}
