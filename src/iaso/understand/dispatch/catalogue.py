"""The provider catalogue and the parts of iaso that run a model (SR-482).

One entry per provider says how to tell it is usable here, its models (size, free) and the kinds
of job it can run. Adding a provider (a Gemini subscription) is one more entry in ``CATALOGUE``.
``eligible(part)`` lists what the owner's menu may offer for a part, and what is not offered and
why."""

from __future__ import annotations

import shutil
from typing import Any

from iaso.config import JUDGE_PRESET, LEVELS, PROVIDER_DEFAULTS
from iaso.hosts.hermes import models as hermes_models
from iaso.understand.dispatch import providers

# jobs: "agent" (coding agent work), "verdict" (a tool-less answer) or "decision" (OpenRouter's
# decision endpoint, the judge's); a model's own "jobs" narrows its provider's
_DECIDERS = [{"model": JUDGE_PRESET["model"], "size": "sonnet", "free": False,
              "jobs": ("decision",)},
             {"model": JUDGE_PRESET["fallback_model"], "size": "sonnet",
              "free": JUDGE_PRESET["fallback_model"].endswith(":free"), "jobs": ("decision",)}]
_OPENROUTER = [{"model": m, "size": s, "free": f, "jobs": ("agent", "verdict")} for m, s, f in (
    ("anthropic/claude-haiku-4.5", "haiku", False), (hermes_models.PAID_MODEL, "sonnet", False),
    ("google/gemma-4-31b-it:free", "haiku", True),
    ("nvidia/nemotron-3.5-super-vl:free", "sonnet", True),
    (hermes_models.DEFAULT_MODEL, "opus", True))]

CATALOGUE: dict[str, dict[str, Any]] = {
    # shortcut: usable means the command is on PATH (and the key set), not a sign-in check
    "claude-code": {"label": "Claude Code", "command": "claude", "key_env": None,
                    "jobs": ("agent", "verdict"),
                    "models": [{"model": n, "size": n, "free": False} for n in LEVELS]},
    "codex": {"label": "Codex", "command": "codex", "key_env": None, "jobs": ("agent", "verdict"),
              "models": [{"model": m, "size": s, "free": False}
                         for s, m in PROVIDER_DEFAULTS["codex"].items() if s != "fable"]},
    "hermes": {"label": "Hermes", "command": "hermes", "key_env": hermes_models.KEY_ENV,
               "jobs": ("agent", "verdict"), "models": _OPENROUTER},
    "openrouter": {"label": "OpenRouter", "command": None, "key_env": hermes_models.KEY_ENV,
                   "jobs": ("verdict", "decision"), "models": _DECIDERS + _OPENROUTER},
}

# Off until report-3f272f4d lands: the Hermes evaluator verified a candidate it never tested
# (a case rebuilds in a fresh scratch repository), so the menu does not offer it yet
EVALUATOR_VIA_HERMES = False

# part -> job, default size; "only" limits the providers (the judge's decisions are OpenRouter's)
PARTS: dict[str, dict[str, Any]] = {
    "judge": {"job": "decision", "size": "sonnet", "only": ("openrouter",)},
    "reader": {"job": "verdict", "size": "haiku"},
    "verdict": {"job": "verdict", "size": "haiku"},      # understand.judge_model
    "repin": {"job": "verdict", "size": "sonnet"},
    "diagnose": {"job": "verdict", "size": "opus"},
    "fixer": {"job": "agent", "size": "sonnet"},     # SR-388: Sonnet-like, up on failure
    "evaluator": {"job": "agent", "size": "sonnet"},
    # iaso's shipped workflows run in Claude Code only
    "workflow": {"job": "agent", "size": "sonnet", "only": ("claude-code",)},
}


def _unusable(name: str, part: str) -> str | None:
    """Why provider ``name`` cannot serve ``part`` here, else None."""
    entry, spec = CATALOGUE[name], PARTS[part]
    if name == "hermes" and part == "evaluator" and not EVALUATOR_VIA_HERMES:
        return "the evaluator cannot run through Hermes yet"
    if spec.get("only") and name not in spec["only"]:
        only = " or ".join(CATALOGUE[n].get("label", n) for n in spec["only"])
        return f"the {part} runs through {only} only"
    if spec["job"] not in entry["jobs"]:
        return f"{entry.get('label', name)} cannot run the {part}'s job ({spec['job']})"
    if entry["command"] and not shutil.which(entry["command"]):
        return f"{entry['command']} is not installed"
    from iaso.judgment.decider import key_source

    # the judge's own lookup: the environment, the env file the owner named, the user store
    if entry["key_env"] and not key_source(None, name=entry["key_env"]):
        return f"the {part} needs the OpenRouter key: {entry['key_env']} is not set"
    return None


def eligible(part: str, agent: str | None = None) -> dict[str, Any]:
    """``{"offered": [{provider, model, size, free, recommended, reason}], "not_offered":
    [{provider, reason}]}``: the agent in use first, then the recommended model of all first (the
    part's size on the agent in use)."""
    agent = agent or providers.process_agent() or "claude-code"
    offered: list[dict[str, Any]] = []
    not_offered: list[dict[str, str]] = []
    for name in sorted(CATALOGUE, key=lambda p: p != agent):   # stable: the rest keep their order
        if reason := _unusable(name, part):
            not_offered.append({"provider": name, "reason": reason})
            continue
        offered += [{"provider": name, **{k: v for k, v in m.items() if k != "jobs"},
                     "recommended": False, "reason": ""}
                    for m in CATALOGUE[name]["models"]
                    if PARTS[part]["job"] in m.get("jobs", CATALOGUE[name]["jobs"])]
    size = PARTS[part]["size"]
    if best := next((o for o in offered if o["size"] == size), None):
        label = CATALOGUE[best["provider"]].get("label", best["provider"])
        best.update(recommended=True, reason=f"the shipped {size} model of {label}, "
                    "the part's default size")
        offered.remove(best)
        offered.insert(0, best)
    return {"offered": offered, "not_offered": not_offered}
