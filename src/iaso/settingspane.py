"""INT-162, SR-543: the settings pane's engine, shared by the band's pane (``iaso mod settings``).

``read`` answers every tab's current value; ``save`` saves one change in the owner's own settings
on this machine, never the project's committed settings, and answers the refusal, else None.
A tab is a key of ``_SAVERS``; each one saves where its own setting lives."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from iaso import ownerstore
from iaso.capture import evaluatorpref

TABS = ["models", "self-fix", "default agent", "evaluator mode"]


def read(root: str | Path) -> dict[str, Any]:
    from iaso.api import open_core

    mode = evaluatorpref.ALWAYS if evaluatorpref.always(open_core(root)) else evaluatorpref.ASK
    from iaso.understand import modelmenu
    from iaso.understand.dispatch import providers

    return {"tabs": TABS, "models": modelmenu.menu(root), "evaluator_mode": mode,
            "self_fix": self_fix(), "default_agent": agent_defaults(),
            "agents": list(providers.AGENTS), "providers": list(providers.PROVIDERS)}


def agent_defaults() -> dict[str, str]:
    """SR-548: the provider the owner set as default for each coding agent's sessions."""
    from iaso.understand.dispatch import providers

    value = providers.owner_settings().get("agent_defaults")
    return dict(value) if isinstance(value, dict) else {}


def self_fix() -> str:
    """SR-545: what a failed unattended fix round does: wait (default), stay or up."""
    from iaso.understand.dispatch import providers

    value = providers.owner_settings().get("self_fix")
    return value if value in ("stay", "up") else "wait"


def _save_self_fix(root: Path, value: str = "", **_: Any) -> str | None:
    if value not in ("wait", "stay", "up"):
        return f"self-fix is wait, stay or up, not {value!r}"
    _write_owner("self_fix", value)
    return None


def _save_default_agent(root: Path, agent: str = "", value: str = "", **_: Any) -> str | None:
    from iaso.understand.dispatch import providers

    if agent not in providers.AGENTS:
        return f"default agent is for {', '.join(providers.AGENTS)}, not {agent!r}"
    if value not in providers.PROVIDERS:
        return f"the default is one of {', '.join(providers.PROVIDERS)}, not {value!r}"
    _write_owner("agent_defaults", {**agent_defaults(), agent: value})
    return None


def _write_owner(key: str, value: Any) -> None:
    import yaml

    from iaso.launcher import iaso_home

    path = iaso_home() / "config.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except OSError:
        data = {}
    # shortcut: rewriting the file drops its comments, keep only its values
    data.setdefault("understand", {})[key] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def _save_evaluator_mode(root: Path, value: str = "", **_: Any) -> str | None:
    from iaso.api import open_core

    if value not in (evaluatorpref.ALWAYS, evaluatorpref.ASK):
        return f"evaluator mode is always or ask, not {value!r}"
    # the log entry counts only without an agent session marker (evaluatorpref._valid)
    payload = {evaluatorpref.KEY: value, "by": "owner"}
    entry = open_core(root).log_append("events", "config", payload)
    ownerstore.record(root, entry)    # the owner's word: the store holds it (evaluatorpref._valid)
    return None


def _save_models(root: Path, part: str = "", choice: str = "", **_: Any) -> str | None:
    from iaso.understand import modelmenu

    return modelmenu.save(part, choice, root)


_SAVERS = {"models": _save_models, "evaluator mode": _save_evaluator_mode,
           "self-fix": _save_self_fix,
           "default agent": _save_default_agent}


def save(root: str | Path, tab: str, **change: Any) -> str | None:
    saver = _SAVERS.get(tab)
    return saver(Path(root), **change) if saver else f"no such tab: {tab}"
