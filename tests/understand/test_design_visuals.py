"""INT-172: design presentations are visual, complete and linked to concept notes (SR-602..SR-607).

The acceptance tests are written before the build: each fails now because the feature is
missing. Assumed names, settled in the plan: concept notes are ``.iaso/concepts/<slug>.md``;
a presentation links one as ``[words](concept:<slug>)``; ``iaso.concepts`` holds
``write_note(root, slug, title, summary, body, explains=[ids])``, ``index(root)`` (one line
per note), ``check(root)`` (problems naming broken links and orphan notes) and
``stale(root)`` (slugs whose explained records changed)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from iaso import study
from iaso.api import open_core
from iaso.capture.records import rewrite
from tests.understand import test_design_preview
from tests.understand.test_intent_loop import SESSION, _run, intent  # noqa: F401

pytest_plugins = [test_design_preview.__name__]

SECTIONS = ("Which loop", "Change at a glance", "Where it sits", "Changed part: gate",
            "Cost and limits", "Status")


def brief(*, drop: str = "", link: str = "concept:judge", extra: str = "") -> str:
    """A presentation of the fixed structure; ``drop`` removes one section."""
    diagram = "```mermaid\nflowchart LR\n    Today --> Gate\n    Gate --> After\n```\n"
    bodies = {
        "Which loop": "Loop design-visuals, INT-172, plan stage.\n",
        "Change at a glance": "Today and after landing.\n\n" + diagram,
        "Where it sits": diagram + "Touches INT-100.\n",
        "Changed part: gate": f"{diagram}The [judge]({link}) checks it.\n{extra}",
        "Cost and limits": "One more check at the plan gate.\n",
        "Status": "```mermaid\ntimeline\n    designed : plan\n```\nNext: build.\n",
    }
    return "\n".join(f"## {name}\n\n{bodies[name]}" for name in SECTIONS if name != drop)


def note(root: Path, slug: str = "judge") -> None:
    """A concept note as a plain file, so these tests do not depend on the note API."""
    folder = root / ".iaso" / "concepts"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{slug}.md").write_text(
        "---\ntitle: The judge\nsummary: Decides what the owner confirmed.\nexplains: []\n---\n"
        "```mermaid\nflowchart LR\n    Records --> Judge --> Verdict\n```\n", encoding="utf-8")


def refused(root, plan, capsys, text: str, *words: str) -> None:
    _, _, body, _, args = plan
    body.write_text(text, encoding="utf-8")
    capsys.readouterr()
    assert _run(root, *args()) != 0
    out = capsys.readouterr()
    assert all(w.lower() in (out.out + out.err).lower() for w in words)
    assert study.studies(root) == []


@pytest.mark.sr("SR-602")
def test_ex7_missing_status_section_is_named_and_not_published(plan, capsys):
    note(plan[0])
    refused(plan[0], plan, capsys, brief(drop="Status"), "status")


@pytest.mark.sr("SR-511")
def test_a_presentation_without_its_cost_is_named_and_not_published(plan, capsys):
    note(plan[0])
    refused(plan[0], plan, capsys, brief(drop="Cost and limits"), "cost and limits")


@pytest.mark.sr("SR-602")
def test_ex7_link_to_no_note_is_named_and_not_published(plan, capsys):
    refused(plan[0], plan, capsys, brief(link="concept:nowhere"), "nowhere")


@pytest.mark.sr("SR-602")
def test_a_presentation_without_a_diagram_is_refused(plan, capsys):
    note(plan[0])
    text = brief().replace("```mermaid", "```text")
    refused(plan[0], plan, capsys, text, "mermaid")


@pytest.mark.sr("SR-602")
def test_a_diagram_that_does_not_parse_is_refused(plan, capsys):
    note(plan[0])
    bad = brief().replace("flowchart LR", "flowchart sideways??", 1)
    refused(plan[0], plan, capsys, bad, "diagram")


@pytest.mark.sr("SR-602")
def test_a_diagram_can_start_with_comments_and_blank_lines(plan):
    root, _, body, _, args = plan
    note(root)
    text = brief().replace("flowchart LR", "%% Draft ([\n\nflowchart LR", 1)
    body.write_text(text, encoding="utf-8")
    assert _run(root, *args()) == 0
    [published] = study.studies(root)
    assert "%% Draft ([" in published["body"]


@pytest.mark.sr("SR-602")
def test_a_comment_only_diagram_is_refused(plan, capsys):
    note(plan[0])
    text = brief().replace(
        "flowchart LR\n    Today --> Gate\n    Gate --> After",
        "%% First comment\n\n%% Second comment",
        1,
    )
    refused(plan[0], plan, capsys, text, "diagram 1", "does not parse")


@pytest.mark.sr("SR-602")
@pytest.mark.parametrize("edge", ["Gate -->", "Gate -->|unfinished label"])
def test_a_diagram_with_an_unfinished_edge_is_refused(plan, capsys, edge):
    note(plan[0])
    text = brief().replace("Gate --> After", edge, 1)
    refused(plan[0], plan, capsys, text, "diagram 1", "does not parse")


@pytest.mark.sr("SR-605")
def test_text_cut_with_an_ellipsis_is_refused(plan, capsys):
    note(plan[0])
    refused(plan[0], plan, capsys, brief(extra="The judge reads the records and then...\n"),
            "complete")


@pytest.mark.sr("SR-602")
def test_ex6_a_complete_presentation_is_published(plan):
    root, _, body, _, args = plan
    note(root)
    body.write_text(brief(), encoding="utf-8")
    assert _run(root, *args()) == 0
    [published] = study.studies(root)
    assert all(f"## {s}" in published["body"] for s in SECTIONS)
    assert "concepts used" not in published["body"].lower()  # SR-603 EX-3: no list at the end


@pytest.mark.sr("SR-603")
def test_ex5_a_link_to_a_concept_with_no_note_is_refused_naming_it(plan, capsys):
    refused(plan[0], plan, capsys, brief(link="concept:plan-gate"), "plan-gate")


@pytest.mark.sr("SR-603")
def test_ex4_clicking_a_concept_link_opens_its_note_in_the_room(repo):
    from iaso import concepts
    from iaso.browser.service import BrowserService

    concepts.write_note(repo, "judge", "The judge", "Decides.",
                        "```mermaid\nflowchart LR\n    A --> B\n```\nSee [gate](concept:gate).\n")
    opened = BrowserService(repo).concept("judge")
    assert opened["title"] == "The judge" and "```mermaid" in opened["body"]
    with pytest.raises(LookupError):
        BrowserService(repo).concept("nowhere")


@pytest.mark.sr("SR-603")
def test_ex2_an_existing_note_is_linked_and_no_new_note_is_written(plan):
    from iaso import concepts

    root, _, body, _, args = plan
    note(root, "held-merges")
    body.write_text(brief(link="concept:held-merges"), encoding="utf-8")
    before = sorted(p.name for p in (root / ".iaso" / "concepts").glob("*.md"))
    assert _run(root, *args()) == 0
    assert sorted(p.name for p in (root / ".iaso" / "concepts").glob("*.md")) == before
    assert concepts.check(root) == []


@pytest.mark.sr("SR-607")
def test_ex1_a_benchmark_run_publishes_no_presentation_and_no_note(plan, monkeypatch):
    from iaso.evaluate.run import EVALUATOR_SANDBOX  # the existing benchmark-run signal

    root, findings, body, _, _ = plan
    monkeypatch.setenv(EVALUATOR_SANDBOX, "1")
    body.write_text(brief(), encoding="utf-8")
    assert _run(root, "gate", "plan", "--intent", "INT-001", "--findings", str(findings),
                "--preview-file", str(body)) == 0
    assert study.studies(root) == []
    assert not list((root / ".iaso").glob("concepts/*.md"))


RECORD = ("---\nid: SR-040\ntitle: Gate rule\nfeature: FEAT-001\nstatement: {s}\nexamples:\n"
          "- id: EX-1\n  given: a\n  when: b\n  then: c\n---\n")


@pytest.mark.sr("SR-604")
def test_ex1_a_note_is_out_of_date_when_its_record_is_reworded(repo, write_record):
    from iaso import concepts

    write_record(repo, RECORD.format(s="the gate refuses"))
    concepts.write_note(repo, "gate", "The gate", "What the gate refuses.",
                        "```mermaid\nflowchart LR\n    A --> B\n```\n", explains=["SR-040"])
    assert concepts.stale(repo) == []
    core = open_core(repo)
    rewrite(core, core.index()["SR-040"], {"statement": "the gate holds"})
    assert concepts.stale(repo) == ["gate"]


@pytest.mark.sr("SR-604")
def test_ex2_a_broken_link_and_an_orphan_note_are_named(repo):
    from iaso import concepts

    concepts.write_note(repo, "gate", "The gate", "A gate.",
                        "```mermaid\nflowchart LR\n    A --> B\n```\nSee [x](concept:ghost).\n")
    concepts.write_note(repo, "alone", "Alone", "Nothing links here.",
                        "```mermaid\nflowchart LR\n    A --> B\n```\n")
    problems = " ".join(concepts.check(repo))
    assert "ghost" in problems and "alone" in problems


@pytest.mark.sr("SR-604")
def test_ex3_a_new_note_is_listed_with_a_one_line_summary(repo):
    from iaso import concepts

    concepts.write_note(repo, "gate", "The gate", "What the gate refuses.",
                        "```mermaid\nflowchart LR\n    A --> B\n```\n")
    [line] = [x for x in concepts.index(repo) if "gate" in x]
    assert "What the gate refuses." in line and "\n" not in line


@pytest.mark.sr("SR-607")
@pytest.mark.skipif(sys.platform == "win32", reason="the agent double is a script")
@pytest.mark.parametrize("asked", [False, True])
def test_ex1_the_agent_of_an_evaluation_publishes_and_opens_nothing(
        plan, tmp_path, monkeypatch, asked):
    """A case that asks for the design page gets it, or no check of it could show anything
    (2026-12-30); it opens nothing either way. The agent is a process of its own in the scratch
    project, so only that project can tell it that nobody looks: its previews opened in the
    owner's browser."""
    import iaso
    from iaso.evaluate import run
    from iaso.evaluate.tasks import Task

    root, findings, body, _, _ = plan
    body.write_text(brief(link="concept:none").replace("[judge](concept:none)", "judge"),
                    encoding="utf-8")
    seen = tmp_path / "seen.json"
    agent = tmp_path / "claude"
    agent.write_text(f"""#!{sys.executable}
import json, pathlib, shutil, sys
sys.stdin.read()
from iaso import study
from iaso.browser import launch
from iaso.understand import cmd_intent
from tests.understand.fakes import reviewed
here = pathlib.Path.cwd()
shutil.copytree({str(root / ".iaso")!r}, here / ".iaso", dirs_exist_ok=True,
                ignore=shutil.ignore_patterns("config.yaml"))
urls = []
launch._start = lambda root, token: "http://127.0.0.1:51820"
launch.webbrowser.open = lambda url: urls.append(url) or True
cmd_intent._stage_judge = lambda *a, **k: []      # no model answers in a test
for loop in here.glob(".iaso/session/*/intent/*.json"):     # that commit is in another project
    loop.write_text(json.dumps({{**json.loads(loop.read_text()), "baseline": None}}))
given = pathlib.Path({str(findings)!r}), pathlib.Path({str(body)!r})
args = reviewed(here, {SESSION!r}, *given) if {asked!r} else (
    "gate", "plan", "--intent", "INT-001", "--findings", str(given[0]))
code = cmd_intent.run("intent", [*args, "--root", str(here), "--session", {SESSION!r}])
pathlib.Path({str(seen)!r}).write_text(json.dumps([code, urls, len(study.studies(here))]))
print(json.dumps({{"result": "ok", "session_id": "s1"}}))
""", encoding="utf-8")
    agent.chmod(0o755)
    here = Path(__file__).resolve().parents[2]
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(map(str, (
        Path(iaso.__file__).parents[1], here, here / "tests"))))
    (tmp_path / "checks").mkdir()

    class Owner:
        def answer(self, brief, request, reply):
            return {"asks": False, "answer": ""}

    done = run.run_task(tmp_path / "host",
                        Task("t", "agent", "owner", ["go"], tmp_path / "checks", asked),
                        model="haiku", owner=Owner(), runs_dir=tmp_path / "runs",
                        claude=run.claude_turn, binary=str(agent), limits={"exchanges": 1})
    assert seen.exists(), (done.run_dir / "transcript.jsonl").read_text(encoding="utf-8")
    assert json.loads(seen.read_text(encoding="utf-8")) == [0, [], int(asked)]
