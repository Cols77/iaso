"""Which provider a model job runs on (ENGINE; INT-143, SR-462, SR-463, SR-465).

``provider_of(core, session, role)`` is the ordered list of provider names
(``claude-code``, ``codex``, ``hermes``, ``openrouter``) the job may use; another provider is
tried only from this list, so no subscription is borrowed. iaso's settings decide, the first
that names providers wins:

1. the owner's own settings, ``$IASO_HOME/config.yaml``: ``understand.roles.<role>`` for that
   role, then ``understand.dispatch`` (one name or several in order); a model the owner
   picked for the role in the model menu (``understand.parts``) puts its provider first and
   keeps the rest of the list that names providers as its fallback;
2. the project's ``understand.dispatch`` (the owner's own settings override it);
3. ``auto`` (the default): the only provider installed, else the agent the running process says
   it is (Codex's session marker, Claude Code's or Hermes's environment), else a fixed default,
   Claude Code first, then Codex, then Hermes, said once (``resolve``'s notice); ``NoModel``
   only when none is installed. The coding agent a session was opened in never decides."""

from __future__ import annotations

import os
import shutil
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from iaso.contracts import NoModel

PROVIDERS = ("claude-code", "codex", "hermes", "openrouter")
AGENTS = ("claude-code", "codex", "hermes")
MARKER = "IASO_AGENT_SESSION"
# the session whose job is being asked (the worker sets it), so a deep caller needs no argument
session_in_use: ContextVar[str | None] = ContextVar("iaso_session_in_use", default=None)


def _root(core: Any) -> Path:
    # A Path has its own .root attribute ("/"), so a path or string is the root.
    return Path(core if isinstance(core, (str, Path)) else core.root)


def process_agent(environ: Any = None) -> str | None:
    """The agent this process runs under by the session marker, else None."""
    value = (os.environ if environ is None else environ).get(MARKER, "")
    return value if value in AGENTS else None


def names_of(text: object) -> list[str]:
    parts = text if isinstance(text, (list, tuple)) else str(text or "").split(",")
    return [str(c).strip().lower() for c in parts if str(c).strip()]


def owner_settings() -> dict[str, Any]:
    """``understand`` of the owner's own ``$IASO_HOME/config.yaml`` (empty when absent)."""
    from iaso.launcher import iaso_home

    path = iaso_home() / "config.yaml"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    try:
        import yaml

        data = yaml.safe_load(text) or {}
    except Exception:  # noqa: BLE001 - an unreadable personal file names nothing
        return {}
    section = data.get("understand") if isinstance(data, dict) else None
    return section if isinstance(section, dict) else {}


def _checked(names: list[str], where: str) -> list[str]:
    for name in names:
        if name not in PROVIDERS:
            raise NoModel(f"no model configured: {name!r} in {where} is not a provider "
                          "(claude-code, codex, hermes or openrouter)")
    return names


def _installed() -> list[str]:
    found = []
    for provider, command in (("claude-code", "claude"), ("codex", "codex"),
                              ("hermes", "hermes")):
        if shutil.which(command):
            found.append(provider)
    return found


def provider_of(core: Any, session: str | None = None, role: str | None = None) -> list[str]:
    """The providers, in order, a job (``role``: judge, evaluator, self-fix, ...) may run on.
    Raises ``NoModel`` with the line to show when none can be named."""
    return resolve(core, session, role)[0]


def resolve(core: Any, session: str | None = None,
            role: str | None = None) -> tuple[list[str], str | None]:
    """``provider_of`` and, when the fixed default chose, the line to say once about it."""
    from iaso.understand import modelmenu

    named = _named(core, role)
    # SR-481: a named model names its provider
    if (named_pick := modelmenu.pick(role, getattr(core, "root", None))):
        # SR-465: a pick lives only in the owner's own settings, so it is as strong as any
        # provider setting: it leads, and the ordered list the settings name stays its fallback
        first = _checked([named_pick[0]], f"understand.parts.{role}")[0]
        return [first, *[n for n in named if n != first]], None
    agent = process_agent()
    defaults = owner_settings().get("agent_defaults")
    if agent and isinstance(defaults, dict) and defaults:   # SR-548: one default per agent
        if agent in defaults:
            where = f"understand.agent_defaults.{agent}"
            return _checked([str(defaults[agent]).strip().lower()], where), None
        if named:
            return named, f"no default is set for {agent}: using the settings order"
    if named:
        return named, None
    installed = _installed()
    if len(installed) == 1:
        return installed, None
    from iaso.understand.dispatch import host_dispatcher

    host = process_agent() or host_dispatcher()
    if host:
        return [host], None
    from iaso.launcher import iaso_home

    where = iaso_home() / "config.yaml"
    if not installed:
        raise NoModel("no model configured: none of claude, codex or hermes is installed, so "
                      f"install one or set which provider to use (understand.dispatch in {where})")
    return [installed[0]], (f"no provider is set: using {installed[0]} (the default order is "
                            f"claude-code, codex, hermes); set understand.dispatch in {where} "
                            "to choose")


def _named(core: Any, role: str | None) -> list[str]:
    """The providers the first setting that names any names, in order; [] for ``auto``."""
    owner = owner_settings()
    roles = owner.get("roles")
    if role and isinstance(roles, dict) and (
            named := [n for n in names_of(roles.get(role)) if n != "auto"]):
        return _checked(named, f"understand.roles.{role}")
    named = [n for n in names_of(owner.get("dispatch")) if n != "auto"]
    if named:
        return _checked(named, "understand.dispatch")
    config = getattr(core, "config", None)
    if config is None and isinstance(core, (str, Path)):   # a bare root: read its settings
        from iaso.config import load_config

        config = load_config(Path(core))
    named = [n for n in names_of(getattr(getattr(config, "understand", None), "dispatch", "auto"))
             if n != "auto"]
    return _checked(named, "the project's understand.dispatch")


def _flag(core: Any, name: str) -> Path:
    from iaso.paths import state_dir

    return state_dir(_root(core)) / "cache" / name


def said_before(core: Any, name: str, text: str) -> bool:
    """Whether ``text`` was said already (the flag ``name`` holds it)."""
    try:
        return text in _flag(core, name).read_text(encoding="utf-8").splitlines()
    except OSError:
        return False


def remember_said(core: Any, name: str, text: str) -> None:
    path = _flag(core, name)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as out:
            out.write(text.replace("\n", " ") + "\n")
    except OSError:
        pass
