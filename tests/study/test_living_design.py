"""INT-180: one design study per loop, from the sketch to the design the project keeps (SR-632)."""

from __future__ import annotations

import subprocess

import pytest

from iaso import study
from iaso.browser import launch
from iaso.browser.service import BrowserService
from iaso.study import living, preview

SKETCH = "## Which loop\n\nIt.\n\n```mermaid\nflowchart LR\n    A --> B\n```\n"
PLAN = SKETCH + "\n## What changed since the last stage\n\nThe order.\n"


def put(root, stage="sketch", body=SKETCH, revision="", **where):
    shown = {"revision": revision, "previous": "", "baseline": "", "sources": []}
    return living.publish(root, loop="l1", stage=stage, title="A loop", body=body, records=[],
                          presentation=shown if revision else None, **where)


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                          check=True).stdout


@pytest.mark.sr("SR-632")
def test_ex1_and_ex2_the_browser_opens_on_the_sketch_only(repo, monkeypatch):
    urls = []
    monkeypatch.setattr(launch, "_start", lambda root, token: "http://127.0.0.1:51820")
    monkeypatch.setattr(launch.webbrowser, "open", lambda url: urls.append(url) or True)
    launch.open_design_preview(repo, put(repo))
    assert len(urls) == 1 and "study=draft-l1" in urls[0]
    slug = put(repo, "plan", PLAN)
    launch.open_design_preview(repo, slug)
    assert len(urls) == 1
    [shown] = BrowserService(repo).studies()["studies"]
    assert (shown["status"], shown["stage"], shown["title"]) == (
        "new", "plan", "Planned design: A loop")      # what the room's notice and the band read


@pytest.mark.sr("SR-632")
def test_ex3_a_later_stage_must_say_what_changed(repo):
    put(repo)
    with pytest.raises(ValueError, match="What changed since the last stage"):
        put(repo, "plan", SKETCH)
    assert study.get(repo, "draft-l1")["stage"] == "sketch"
    put(repo, body=SKETCH + "\nRedrawn.\n")           # a redraw is the same stage
    put(repo, "plan", PLAN)


@pytest.mark.sr("SR-632")
def test_the_same_text_is_not_new_again(repo):
    study.mark(repo, put(repo), "opened")
    put(repo)
    assert study.get(repo, "draft-l1")["status"] == "opened"


@pytest.mark.sr("SR-632")
def test_ex5_the_project_keeps_the_final_design_and_no_draft(repo):
    put(repo, body=SKETCH + "\nOne.\n", worktree="/somewhere", session="s")
    put(repo, body=SKETCH + "\nTwo.\n", worktree="/somewhere", session="s")
    put(repo, "plan", PLAN + "\n```video\norder\n```\n", worktree="/somewhere", session="s")
    clip = study.folder(repo) / "draft-l1.order.vtt"
    clip.write_text("WEBVTT\n", encoding="utf-8")
    assert "draft-" not in git(repo, "status", "--short", "-uall")
    name = living.finish(repo, "l1")
    kept = git(repo, "status", "--short", "-uall", "--", ".iaso/studies").split()[1::2]
    assert sorted(kept) == [".iaso/studies/design-l1.md", ".iaso/studies/design-l1.order.vtt"]
    text = (study.folder(repo) / f"{name}.md").read_text(encoding="utf-8")
    assert "The order." in text and "/somewhere" not in text and "session" not in text
    assert living.finish(repo, "l1") == name          # a second call changes nothing


@pytest.mark.sr("SR-632")
def test_the_ignore_line_is_written_once(repo):
    put(repo)
    put(repo, body=SKETCH + "\nTwo.\n")
    exclude = (repo / ".git" / "info" / "exclude").read_text(encoding="utf-8")
    assert exclude.count("/.iaso/studies/draft-*") == 1


@pytest.mark.sr("SR-513")
def test_a_redrawn_design_is_current_and_an_older_walkthrough_is_not(repo):
    slug = put(repo, "plan", PLAN, revision="r1")
    idea = study.propose(repo, title="Walk", why="w", depth="video", loop="l1", step="plan",
                         preview_of=slug)
    assert preview.current(repo, study.get(repo, idea))
    put(repo, "plan", PLAN + "\nMore.\n", revision="r2")
    assert preview.current(repo, study.get(repo, slug))
    assert not preview.current(repo, study.get(repo, idea))


@pytest.mark.sr("SR-632")
def test_a_walkthrough_follows_the_design_to_its_final_name(repo):
    slug = put(repo, "plan", PLAN, revision="r1")
    idea = study.propose(repo, title="Walk", why="w", depth="video", loop="l1", step="plan",
                         preview_of=slug)
    name = living.finish(repo, "l1")
    walk = study.get(repo, idea)
    assert walk["preview_of"] == name and preview.current(repo, walk)
