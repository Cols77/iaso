"""A reviewed plan publishes the change study in the browser room."""

import json
from pathlib import Path

import pytest

from iaso import study
from iaso.browser import launch
from understand import test_intent_loop
from understand.fakes import agree_plan
from understand.test_intent_loop import SESSION, _run

intent = test_intent_loop.intent

BODY = """## Today and after landing

```mermaid
flowchart LR
    Today --> ManualReview
    Proposed --> AutomaticReview
```
"""
CLIP = "\n```video\nreview-order\n```\n"


@pytest.fixture
def plan(intent, tmp_path, monkeypatch):
    findings = tmp_path / "review.json"
    findings.write_text("[]", encoding="utf-8")
    assert _run(intent, "gate", "clarify", "--intent", "INT-001",
                "--findings", str(findings)) == 0
    body = tmp_path / "preview.md"
    body.write_text(BODY, encoding="utf-8")
    urls = []
    monkeypatch.setattr(launch, "_start", lambda root, token: "http://127.0.0.1:51820")

    def open_browser(url):
        urls.append(url)
        return True

    monkeypatch.setattr(launch.webbrowser, "open", open_browser)
    agree_plan(intent, SESSION)
    args = ("gate", "plan", "--intent", "INT-001", "--findings", str(findings),
            "--preview-file", str(body))
    return intent, findings, body, urls, args


@pytest.mark.sr("SR-491")
def test_reviewed_plan_publishes_the_current_and_proposed_workflow(plan):
    root, _, _, _, args = plan
    assert _run(root, *args) == 0
    [preview] = study.studies(root)
    assert "Today --> ManualReview" in preview["body"]
    assert "Proposed --> AutomaticReview" in preview["body"]


@pytest.mark.sr("SR-491")
def test_refused_plan_does_not_publish_a_preview(plan):
    root, findings, _, urls, args = plan
    findings.write_text(json.dumps([{"level": "high", "what": "The design needs review"}]),
                        encoding="utf-8")
    assert _run(root, *args) == 1
    assert study.studies(root) == []
    assert urls == []


@pytest.mark.sr("SR-492")
def test_plan_opens_the_new_study_once(plan, capsys):
    root, _, _, urls, args = plan
    assert _run(root, *args) == 0
    [preview] = study.studies(root)
    assert preview["status"] == "opened"
    [url] = urls
    assert url.startswith(f"http://127.0.0.1:51820/?study={preview['slug']}#token=")
    assert url.split("#token=", 1)[1] not in capsys.readouterr().out
    assert _run(root, *args) == 0
    assert len(urls) == 1
    assert len(study.studies(root)) == 1


@pytest.mark.sr("SR-492")
def test_preview_remains_new_when_browser_is_unavailable(plan, monkeypatch, capsys):
    root, _, _, _, args = plan
    monkeypatch.setattr(launch.webbrowser, "open", lambda url: False)
    assert _run(root, *args) == 0
    [preview] = study.studies(root)
    assert preview["status"] == "new"
    assert preview["slug"] in capsys.readouterr().err


@pytest.mark.sr("SR-493")
def test_reviewed_preview_keeps_its_mermaid_diagram(plan):
    root, _, _, _, args = plan
    assert _run(root, *args) == 0
    [preview] = study.studies(root)
    assert preview["depth"] == "diagrams"
    assert "```mermaid\nflowchart LR" in preview["body"]


@pytest.mark.sr("SR-493")
def test_video_preview_is_readable_before_the_clip_renders(plan):
    from iaso.study import video

    root, _, body, urls, args = plan
    body.write_text(BODY + CLIP, encoding="utf-8")
    assert _run(root, *args) == 0
    [preview] = study.studies(root)
    assert preview["depth"] == "video"
    assert "Today and after landing" in preview["body"]
    assert video.clips_in(preview["body"]) == ["review-order"]
    assert (preview.get("clips") or {}) == {}
    assert len(urls) == 1


@pytest.mark.sr("SR-491")
def test_installed_intent_routes_supply_the_reviewed_preview():
    checkout = Path(__file__).resolve().parents[2]
    hosts = (checkout / "plugin", checkout / "src/iaso/hosts/claude_code/templates")
    for host in hosts:
        skill = (host / "skills/iaso-intent/SKILL.md").read_text(encoding="utf-8")
        workflow = (host / "workflows/intent-build.js").read_text(encoding="utf-8")
        for instructions in (skill, workflow):
            assert "intent gate plan --" in instructions
            assert "--preview-file <markdown>" in instructions
            assert "current" in instructions and "branch lands" in skill
