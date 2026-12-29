"""Run review, return visits and delivery through the intent and study entry points."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from iaso import study
from iaso.api import open_core
from iaso.browser.service import BrowserService
from iaso.study import cli as study_cli
from iaso.understand import cmd_intent, loops
from tests.conftest import git
from tests.understand import test_design_preview
from tests.understand.fakes import owner_answers_plan
from tests.understand.test_intent_loop import SESSION, _run, intent  # noqa: F401

pytest_plugins = [test_design_preview.__name__]


def _inputs(plan, text, capsys, *, root=None, session=SESSION):
    checkout, findings, body, _, _ = plan
    root = root or checkout
    body.write_text(text, encoding="utf-8")
    plan_file = body.with_name("plan.md")
    plan_file.write_text("Exercise both outcomes through the normal entry point (SR-040/EX-1).",
                         encoding="utf-8")
    flags = ["--intent", "INT-001", "--plan-file", str(plan_file), "--preview-file", str(body)]
    capsys.readouterr()
    assert cmd_intent.run("intent", ["review-plan", *flags, "--session", session,
                                     "--root", str(root)]) == 0
    candidate = json.loads(capsys.readouterr().out)
    findings.write_text(json.dumps({"revision": candidate["revision"], "findings": []}))
    assert cmd_intent.run("intent", ["verify", "--intent", "INT-001", "--show", "--session",
                                     session, "--root", str(root)]) == 0   # SR-620: shown first
    owner_answers_plan(root, session)
    capsys.readouterr()
    return candidate, ["gate", "plan", *flags, "--findings", str(findings)]


@pytest.mark.sr("SR-511")
def test_cold_return_after_declining_media_shows_the_reviewed_brief(plan, capsys):
    root, _, _, urls, _ = plan
    candidate, gate = _inputs(plan, "Today the owner sees Save. The proposal says Keep Draft. "
                              "The label is clearer and the action stays the same.", capsys)
    assert _run(root, *gate) == 0
    [brief] = study.studies(root)
    assert brief["depth"] == "md"
    assert "worktree" not in brief["presentation"]
    assert str(root) not in (root / ".iaso" / "studies" / f"{brief['slug']}.md").read_text()
    propose = ["propose", "--for-preview", brief["slug"], "--title", "Walk through the label",
               "--why", "See the moment the label changes", "--depth", "video", "--session",
               SESSION, "--root", str(root)]
    assert study_cli.run("study", propose) == 0
    idea = next(row for row in study.studies(root) if row.get("preview_of"))
    study.choose(root, idea["slug"], None)  # simulate the owner's choice in the band
    assert study_cli.run("study", propose) == 0
    assert study.get(root, idea["slug"])["status"] == "declined"
    assert len(study.studies(root)) == 2
    capsys.readouterr()
    assert _run(root, "status", "--json") == 0
    [state] = json.loads(capsys.readouterr().out)
    assert state["presentation"]["revision"] == candidate["revision"]
    assert Path(state["presentation"]["worktree"]) == root   # as_posix spelling is the same path
    row = {"root": str(root), "session": SESSION, "id": state["digest"],
           "goal_full": "Understand the new label", "progress": "build", "done": [], "left": [],
           "branch": "main"}
    assert brief["slug"] in loops.brief(row, state, "new-session")
    room = BrowserService(root)
    shown = room.open_study(brief["slug"])["body"]
    assert "Today the owner sees Save" in shown and "Reviewed proposal" in shown
    room.mark_study(brief["slug"], {"mark": "known"})
    assert cmd_intent.loops(root, SESSION)[0][1]["step"] == "build"
    assert len(urls) == 1


@pytest.mark.sr("SR-511")
def test_optional_walkthrough_coalesces_with_an_existing_plan_offer(plan, capsys):
    root, _, _, _, _ = plan
    study_args = ["--session", SESSION, "--root", str(root)]
    assert study_cli.run("study", ["propose", "--title", "An open design question",
                                   "--why", "A separate choice", "--depth", "md", *study_args]) == 0
    [idea] = study.studies(root)
    _, gate = _inputs(plan, "The proposed design can be read at a glance.", capsys)
    assert _run(root, *gate) == 0
    [brief] = [row for row in study.studies(root) if row.get("presentation")]
    assert study_cli.run("study", ["propose", "--for-preview", brief["slug"],
                                   "--title", "Same stage walkthrough",
                                   "--why", "See the sequence", "--depth", "video",
                                   *study_args]) == 0
    assert len(study.studies(root)) == 2
    assert study.get(root, idea["slug"])["status"] == "idea"


@pytest.mark.sr("SR-511")
def test_review_is_bound_to_the_same_loop_and_plan_across_retries(plan, capsys):
    root, findings, body, urls, _ = plan
    old, gate = _inputs(plan, "First version", capsys)
    findings_a = findings.read_text()
    body.write_text("Edited version", encoding="utf-8")
    assert _run(root, *gate) == 2
    assert not study.studies(root)
    new, gate = _inputs(plan, "Edited version", capsys)
    assert old["revision"] != new["revision"]
    assert _run(root, *gate) == 0
    assert _run(root, *gate) == 0
    assert len(urls) == 1
    [first] = study.studies(root)
    _, gate = _inputs(plan, "Another version", capsys)
    assert _run(root, *gate) == 0
    opened = BrowserService(root).open_study(first["slug"])["body"]    # SR-632: the same page
    assert "Another version" in opened and "supersedes this presentation" not in opened
    old, gate = _inputs(plan, "First version", capsys)
    findings.write_text(findings_a, encoding="utf-8")
    assert _run(root, *gate) == 2
    assert len(study.studies(root)) == len(urls) == 1


@pytest.mark.sr("SR-511")
def test_two_sessions_and_coordinator_use_explicit_worktree(plan, capsys):
    root, findings, body, _, _ = plan
    revision, _ = _inputs(plan, "A plan in the primary checkout", capsys)
    git(root, "add", ".")
    git(root, "commit", "-m", "fixture records")
    other = root.parent / "other"
    git(root, "worktree", "add", "-b", "other", str(other))
    # The same words in another checkout/session must not claim the primary review.
    source = cmd_intent.loops(root, SESSION)[0][1]
    path = cmd_intent.open_loop(other, "coordinated", source["digest"])
    original = cmd_intent.loops(other, "coordinated")[0][1]
    original["stages"]["clarify"] = {"state": "passed"}
    original["intent"] = "INT-001"
    cmd_intent.save(path, original)
    second, gate = _inputs(plan, "A plan in the other checkout", capsys, root=other,
                           session="coordinated")
    assert second["loop"] != revision["loop"]
    assert cmd_intent.run("intent", [*gate, "--root", str(other),
                                     "--session", "coordinated"]) == 0
    assert not study.studies(root)
    [brief] = study.studies(other)
    assert body.read_text() in brief["body"]
    assert Path(second["worktree"]) == other   # as_posix spelling is the same path
    assert Path(findings).is_file()


@pytest.mark.sr("SR-511")
def test_legacy_baseline_is_unknown_unless_the_reference_is_established(plan, capsys):
    root, _, _, _, _ = plan
    path, state = cmd_intent.loops(root, SESSION)[0]
    state.pop("baseline", None)
    cmd_intent.save(path, state)
    candidate, gate = _inputs(plan, "Earlier behaviour has not been established.", capsys)
    assert not candidate["baseline"]
    assert _run(root, *gate) == 0
    [brief] = study.studies(root)
    opened = BrowserService(root).open_study(brief["slug"])
    assert "no established baseline commit" in opened["body"]


@pytest.mark.sr("SR-511")
def test_a_new_review_cannot_replace_the_open_loops_baseline(plan, capsys):
    root, _, _, _, _ = plan
    initial, gate = _inputs(plan, "An opening brief.", capsys)
    git(root, "commit", "--allow-empty", "-m", "the branch moves after the loop opens")
    later = git(root, "rev-parse", "HEAD").strip()
    assert initial["baseline"] != later
    assert _run(root, *gate, "--baseline", later) == 2
    assert "already has a different pinned baseline" in capsys.readouterr().err
    assert _run(root, *gate) == 0


@pytest.mark.sr("SR-512")
def test_delivery_tracks_current_proof_and_git_landing(plan, capsys, monkeypatch):
    from iaso.capture import proof
    root, _, body, _, _ = plan
    # Put the second requirement and its post-merge proof plan in place before review.
    requirement = root / open_core(root).index()["SR-040"].path
    record = yaml.safe_load(requirement.read_text().split("---")[1])
    record["proof"] = {"plan": "check the merged label", "kind": "command", "post_merge": True}
    requirement.write_text("---\n" + yaml.safe_dump(record) + "---\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "before the change")
    base = git(root, "branch", "--show-current").strip()
    git(root, "switch", "-c", "planned-change")
    candidate, gate = _inputs(plan, "The proposal labels a saved draft Keep Draft.", capsys)
    assert _run(root, *gate) == 0
    [brief] = study.studies(root)
    source = root / "label.txt"
    source.write_text("Keep as Draft", encoding="utf-8")
    git(root, "add", source.name)
    git(root, "commit", "-m", "implement the label")
    body.write_text("The shipped wording is Keep as Draft. The draft receives the same action.",
                    encoding="utf-8")
    assert _run(root, "delivery", "--intent", "INT-001", "--revision", candidate["revision"],
                "--file", str(body), "--source", source.name) == 0
    room = BrowserService(root)
    opened = lambda: room.open_study(brief["slug"])["body"]  # noqa: E731
    assert "Implementation recorded on the branch" in opened()
    assert "Keep as Draft" in opened() and "Post-merge proof pending." in opened()
    script = root / "proof.sh"
    script.write_text("printf 'ready\n'\n", encoding="utf-8")
    record["evidence"] = {"where": script.name, "passed": False,
                          "guided": {"digest": proof._digest(root, script.name)}}
    requirement.write_text("---\n" + yaml.safe_dump(record) + "---\n", encoding="utf-8")
    assert "Guided check waiting for the owner" in opened()
    with monkeypatch.context() as approved:
        approved.setattr(proof, "owner_confirmed", lambda core, record_id: True)
        assert "The owner confirmed the guided check" in opened()
    record.pop("evidence")
    requirement.write_text("---\n" + yaml.safe_dump(record) + "---\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "keep the reviewed design and delivery")
    git(root, "switch", base)
    git(root, "merge", "--no-ff", "planned-change", "-m", "land the change")
    assert "Landed at" in opened() and "Post-merge proof pending." in opened()
    for word in ("First proof result", "Replacement proof result"):
        proof_file = root / "proof.txt"
        proof_file.write_text(word, encoding="utf-8")
        record["evidence"] = {"where": proof_file.name, "summary": word, "passed": True}
        requirement.write_text("---\n" + yaml.safe_dump(record) + "---\n", encoding="utf-8")
        git(root, "add", proof_file.name, str(requirement))
        git(root, "commit", "-m", word)
        assert word in opened()
    assert "First proof result" not in opened()
    assert "The proposal labels a saved draft Keep Draft." in opened()
    git(root, "rm", "proof.txt")
    git(root, "commit", "-m", "remove the proof output")
    assert "Proof evidence changed or is unavailable" in opened()
    source.write_text("Save", encoding="utf-8")
    git(root, "add", source.name)
    git(root, "commit", "-m", "change the delivered behaviour")
    assert "Delivery evidence changed" in opened() and "Keep as Draft" not in opened()


@pytest.mark.sr("SR-513")
def test_late_media_review_cannot_publish_after_a_replan(plan, capsys, monkeypatch):
    from iaso.study import video

    root, _, _, _, _ = plan
    _, gate = _inputs(plan, "The gate compares the plan and the review.", capsys)
    assert _run(root, *gate) == 0
    [brief] = study.studies(root)
    assert study_cli.run("study", ["propose", "--for-preview", brief["slug"], "--title",
                                   "Follow the late result", "--why", "The order matters",
                                   "--depth", "video", "--root", str(root),
                                   "--session", SESSION]) == 0
    [walkthrough] = [s for s in study.studies(root) if s.get("preview_of")]
    slug, clip = walkthrough["slug"], "order"
    study.choose(root, slug, "video")
    study.add(root, slug, "Compare the two outcomes.\n\n```video\norder\n```")
    board = {"question": "Which plan passes?", "goals": ["Read the race"], "context": "plan gate",
             "beats": [{"subtitle": "Plan B awaits review.", "shows": "Result stops before B.",
                        "seconds": 4, "recap": True}]}
    video.storyboard(root, slug, clip, json.dumps(board))
    media = video.path(root, slug, clip, ".mp4")
    media.write_bytes(b"first render")
    video.path(root, slug, clip, ".vtt").write_text(video.vtt(board), encoding="utf-8")
    video._set(root, slug, clip, "checking")
    revision = video._clip_revision(root, slug, clip)
    media.write_bytes(b"replacement render")
    with pytest.raises(ValueError, match="different render"):
        video.check(root, slug, clip, True, "", "independent", revision=revision, heard=True)
    revision = video._clip_revision(root, slug, clip)
    with pytest.raises(ValueError, match="listening"):
        video.check(root, slug, clip, True, "", "independent", revision=revision)
    monkeypatch.setattr(video, "_check_tracks", lambda *args: None)  # container checked separately
    video.check(root, slug, clip, True, "", "independent", revision=revision, heard=True)
    room = BrowserService(root)
    assert room.study_media(slug, clip, "video")[0] == b"replacement render"
    video._set(root, slug, clip, "rendering")
    _, gate = _inputs(plan, "The new plan also checks the brief.", capsys)
    assert _run(root, *gate) == 0
    media.write_bytes(b"late render completes")
    video._set(root, slug, clip, "checking")
    revision = video._clip_revision(root, slug, clip)
    with pytest.raises(ValueError, match="previous plan revision"):
        video.check(root, slug, clip, True, "", "independent", revision=revision, heard=True)
    assert "previous plan revision" in room.open_study(slug)["body"]
    with pytest.raises(LookupError):
        room.study_media(slug, clip, "video")


@pytest.mark.sr("SR-511")
def test_replanning_after_adoption_marks_the_other_worktrees_review_historical(plan, capsys):
    root, _, _, _, _ = plan
    candidate, gate = _inputs(plan, "The result follows the original plan.", capsys)
    assert _run(root, *gate) == 0
    [brief] = study.studies(root)
    git(root, "add", ".")
    git(root, "commit", "-m", "keep the reviewed design")
    other = root.parent / "adopted"
    git(root, "worktree", "add", "-b", "adopted", str(other))
    assert cmd_intent.run("intent", ["adopt", "--intent", "INT-001", "--from-session", SESSION,
                                     "--root", str(other), "--session", "new-owner"]) == 0
    updated, gate = _inputs(plan, "The review also includes a before example.", capsys,
                            root=other, session="new-owner")
    assert updated["loop"] == candidate["loop"]
    assert cmd_intent.run("intent", [*gate, "--root", str(other), "--session", "new-owner"]) == 0
    opened = BrowserService(root).open_study(brief["slug"])
    assert "supersedes this presentation" in opened["body"]
