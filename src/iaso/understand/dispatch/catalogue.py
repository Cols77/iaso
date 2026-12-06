"""The provider catalogue and the parts of iaso that run a model (SR-482).

One entry per provider says how to tell it is usable here, its models (size, free) and the kinds
of job it can run. Adding a provider (a Gemini subscription) is one more entry in ``CATALOGUE``.
``eligible(part)`` lists what the owner's menu may offer for a part, and what is not offered and
why."""

from __future__ import annotations

import os
import shutil
from collections.abc import Mapping
from typing import Any

from iaso.config import LEVELS, PROVIDER_DEFAULTS
from iaso.hosts.hermes import models as hermes_models
from iaso.understand.dispatch import providers

# job kinds: agent (coding agent work), verdict (a tool-less answer), decision (the judge's)
_OPENROUTER = (("anthropic/claude-haiku-4.5", "haiku", False),
               (hermes_models.PAID_MODEL, "sonnet", False),
               ("google/gemma-4-31b-it:free", "haiku", True),
               ("nvidia/nemotron-3.5-super-vl:free", "sonnet", True),
               (hermes_models.DEFAULT_MODEL, "opus", True))

CATALOGUE: dict[str, dict[str, Any]] = {
    # shortcut: "usable" is the binary on PATH, not a sign-in check; add one when it bites
    "claude-code": {"label": "Claude Code", "binary": "claude", "kinds": ("agent", "verdict"),
                    "models": tuple((n, n, False) for n in LEVELS)},
    "codex": {"label": "Codex", "binary": "codex", "kinds": ("agent", "verdict"),
              "models": tuple((m, s, False) for s, m in PROVIDER_DEFAULTS["codex"].items()
                              if s != "fable")},
    "hermes": {"label": "Hermes", "binary": "hermes", "key_env": hermes_models.KEY_ENV,
               "kinds": ("agent", "verdict"), "models": _OPENROUTER},
    "openrouter": {"label": "OpenRouter", "key_env": hermes_models.KEY_ENV,
                   "kinds": ("verdict", "decision"), "models": _OPENROUTER},
}

# part -> job kind, default size, and providers it cannot run through yet (with the one flag)
PARTS: dict[str, dict[str, Any]] = {
    "judge": {"kind": "decision", "size": "sonnet"},
    "reader": {"kind": "verdict", "size": "haiku"},
    "verdict": {"kind": "verdict", "size": "haiku"},       # understand.judge_model
    "repin": {"kind": "verdict", "size": "sonnet"},
    "diagnose": {"kind": "verdict", "size": "opus"},
    "fixer": {"kind": "agent", "size": "opus"},
    # report-b58c2a9d: proofcheck needs claude; drop this flag once its fix is in
    "evaluator": {"kind": "agent", "size": "sonnet", "cannot": ("hermes",)},
    "workflow": {"kind": "agent", "size": "sonnet"},
}


def _unusable(entry: Mapping[str, Any], part: str, environ: Mapping[str, str]) -> str | None:
    """Why the provider is not usable here, else None."""
    if entry.get("binary") and not shutil.which(entry["binary"]):
        return f"{entry['binary']} is not installed"
    key = entry.get("key_env")
    if key and not environ.get(key):
        return (f"the {part} needs the OpenRouter key: {key} is not set"
                if entry["label"] == "OpenRouter" else f"needs the OpenRouter key {key}, not set")
    return None


def eligible(part: str, environ: Mapping[str, str] | None = None,
             agent: str | None = None) -> dict[str, Any]:
    """``{"offered": [{provider, model, size, free, recommended, reason}], "not_offered":
    [{provider, reason}]}``: the agent in use first, the recommended model first of all (the
    part's size on the agent in use)."""
    spec = PARTS[part]
    environ = os.environ if environ is None else environ
    agent = agent or providers.process_agent() or "claude-code"
    order = sorted(CATALOGUE, key=lambda p: p != agent)   # stable: the rest keep catalogue order
    offered: list[dict[str, Any]] = []
    not_offered: list[dict[str, str]] = []
    for name in order:
        entry = CATALOGUE[name]
        reason = (f"the {part} cannot run through {entry['label']} yet"
                  if name in spec.get("cannot", ()) else
                  f"{entry['label']} cannot run the {part}'s kind of job ({spec['kind']})"
                  if spec["kind"] not in entry["kinds"] else _unusable(entry, part, environ))
        if reason:
            not_offered.append({"provider": name, "reason": reason})
            continue
        offered += [{"provider": name, "model": m, "size": s, "free": f, "recommended": False,
                     "reason": ""} for m, s, f in entry["models"]]
    best = next((o for o in offered if o["size"] == spec["size"]), None)
    if best:
        best.update(recommended=True, reason=f"the shipped {spec['size']} model of "
                    f"{CATALOGUE[best['provider']]['label']}, the part's default size")
        offered.remove(best)
        offered.insert(0, best)
    return {"offered": offered, "not_offered": not_offered}
