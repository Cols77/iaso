"""SR-592: the loop's own instructions ask, at each stage, only for what that stage allows, and
the agent learns its stage before a refusal. Found 2026-12-23: the shipped build workflow and
the iaso-intent skill wrote acceptance tests at plan, where tests are frozen."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

INTENT = "INT-170"
TEMPLATES = Path(__file__).resolve().parents[2] / "src/iaso/hosts/claude_code/templates"


def _at(repo: Path, stage: str) -> None:
    from iaso import stages

    stages.set_stage(repo, INTENT, stage)


def _reason(got: dict) -> str:
    out = got.get("hookSpecificOutput", got)
    return str(out.get("permissionDecisionReason") or out.get("reason") or "")


@pytest.mark.sr("SR-592")
def test_592_the_build_workflow_writes_tests_only_after_the_plan_gate() -> None:
    text = (TEMPLATES / "workflows/intent-build.js").read_text(encoding="utf-8")
    plan = text[text.index("phase('Plan')"):text.index("phase('Build')")]
    build = text[text.index("phase('Build')"):]
    assert not re.search(r"'Write the acceptance tests", plan)
    assert "write no test and no code" in plan
    assert build.index("Write the acceptance tests") < build.index("const buildPrompt")


@pytest.mark.sr("SR-592")
def test_592_the_skill_writes_and_deletes_tests_at_build_only() -> None:
    text = (TEMPLATES / "skills/iaso-intent/SKILL.md").read_text(encoding="utf-8")
    stage_b = text[text.index("Stage B,"):text.index("Stage C,")]
    assert "deleted in the same commit" not in stage_b
    assert "written at build" in stage_b and "deleted at build" in stage_b
    assert "intent reopen" in text[:text.index("Stage A,")]


@pytest.mark.sr("SR-592")
def test_592_the_stage_line_names_what_is_frozen_and_the_next_step(repo: Path) -> None:
    from iaso import stages

    assert stages.describe(repo) == ""
    _at(repo, "clarify")
    assert "frozen: code and tests" in stages.describe(repo)
    stages.advance(repo, INTENT)
    line = stages.describe(repo)
    assert "at plan" in line and "iaso intent gate plan" in line and "--to clarify" in line
    stages.advance(repo, INTENT)
    assert "frozen: the intent's records" in stages.describe(repo)


@pytest.mark.sr("SR-592")
def test_592_the_proven_refusal_names_no_gate(repo: Path) -> None:
    from iaso.hosts.claude_code import pretool

    _at(repo, "proven")
    reason = _reason(pretool.decide(repo, "s1", "Edit", {"file_path": str(repo / "src/x.py")}))
    assert "Pass the gate" not in reason and "--to build" in reason


@pytest.mark.sr("SR-592")
def test_592_a_probe_outside_the_checkout_is_never_frozen(repo: Path, tmp_path: Path) -> None:
    from iaso.hosts.claude_code import pretool

    probe = tmp_path.parent / f"{tmp_path.name}-probe" / "tests" / "probe.py"
    _at(repo, "plan")
    assert _reason(pretool.decide(repo, "s1", "Edit", {"file_path": str(probe)})) == ""
    command = f"cd {repo} && cat > {probe} <<'E'\nprint(1)\nE\npython {probe}"
    assert "frozen" not in _reason(pretool.decide(repo, "s1", "Bash", {"command": command}))


@pytest.mark.sr("SR-592", "SR-374")
def test_592_the_prompt_says_the_stage_once_per_stage(repo: Path, hook_input) -> None:
    import io

    from iaso import stages
    from iaso.hosts.claude_code import prompt

    def says(text: str) -> bool:
        out = io.StringIO()
        event = hook_input("UserPromptSubmit", prompt=text, session_id="s1")
        assert prompt.main(stdin=io.StringIO(event), stdout=out, root=repo) == 0
        return "frozen: " in out.getvalue()

    assert not says("hello")
    _at(repo, "clarify")
    assert not says("/iaso idea a dark theme")     # SR-646: an idea gets its confirmation only
    assert says("hello there")
    assert not says("and another thing")
    stages.advance(repo, INTENT)
    assert says("go on")
    assert not says("go on again")
