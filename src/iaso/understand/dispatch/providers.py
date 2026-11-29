"""Which provider a model job runs on (ENGINE; INT-143, SR-462, SR-463, SR-465).

``provider_of(core, session, role)`` is the ordered list of provider names
(``claude-code``, ``codex``, ``hermes``, ``openrouter``) the job may use; another provider is
tried only from this list, so no subscription is borrowed. The order of the sources:

1. the owner's own settings, ``$IASO_HOME/config.yaml``: ``understand.roles.<role>`` for that
   role, then ``understand.dispatch`` (one name or several in order). Only these switch provider.
2. the agent the session's SessionStart hook recorded (``record_agent``), else the agent the
   running process itself says it is (the session marker its shell carries);
3. the only provider installed;
4. otherwise the environment of Claude Code or Hermes, else ``NoModel`` naming the setting.

A project's committed ``understand.dispatch`` never picks the provider (SR-465): one naming
another is ignored and said once. Another agent's environment variables never decide over a
recorded agent."""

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


def _record_path(core: Any, session: str) -> Path:
    from iaso.understand import files

    return files.session_dir(_root(core), session) / "agent.json"


def record_agent(core: Any, session: str, agent: str) -> None:
    """The session's SessionStart hook says which coding agent the session runs in."""
    from iaso.understand import files

    if session and agent in AGENTS:
        files.write_json_atomic(_record_path(core, session), {"agent": agent})


def agent_of(core: Any, session: str | None) -> str | None:
    """The agent recorded for ``session``, else None."""
    from iaso.understand import files

    if not session:
        return None
    data = files.read_json(_record_path(core, session))
    agent = data.get("agent") if isinstance(data, dict) else None
    return agent if agent in AGENTS else None


def process_agent(environ: Any = None) -> str | None:
    """The agent this process runs under by the session marker, else None."""
    value = (os.environ if environ is None else environ).get(MARKER, "")
    return value if value in AGENTS else None


def hook_agent() -> str:
    """The agent a hook runs in: Codex and Hermes set the marker; anything else is Claude Code."""
    return process_agent() or "claude-code"


def names_of(text: object) -> list[str]:
    return [c.strip().lower() for c in str(text or "").split(",") if c.strip()]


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


def project_names(core: Any) -> list[str]:
    """The providers the project's committed ``understand.dispatch`` names (``auto``: none)."""
    config = getattr(core, "config", None)
    names = names_of(getattr(getattr(config, "understand", None), "dispatch", "auto"))
    return [n for n in names if n != "auto"]


def provider_of(core: Any, session: str | None = None, role: str | None = None) -> list[str]:
    """The providers, in order, a job of ``session`` (``role``: judge, evaluator, self-fix, ...)
    may run on. Raises ``NoModel`` with the line to show when none can be named."""
    session = session or session_in_use.get()
    owner = owner_settings()
    roles = owner.get("roles")
    if role and isinstance(roles, dict) and roles.get(role):
        return _checked(names_of(roles[role]), f"understand.roles.{role}")
    named = [n for n in names_of(owner.get("dispatch")) if n != "auto"]
    if named:
        return _checked(named, "understand.dispatch")
    agent = agent_of(core, session) or process_agent()
    if agent:
        return [agent]
    installed = _installed()
    if len(installed) == 1:
        return installed
    from iaso.understand.dispatch import host_dispatcher

    host = host_dispatcher()
    if host:
        return [host]
    from iaso.launcher import iaso_home

    where = iaso_home() / "config.yaml"
    raise NoModel("no model configured: no coding agent is behind this work and "
                  + ("both claude and codex are installed" if len(installed) > 1
                     else "none of claude, codex or hermes is installed")
                  + f", so set which provider to use (understand.dispatch in {where})")


def project_notice(core: Any, chosen: list[str]) -> str | None:
    """The line to say once when the project's ``understand.dispatch`` names other providers
    than the ones used, or None."""
    project = project_names(core)
    if not project or project == chosen:
        return None
    from iaso.launcher import iaso_home

    return (f"the project setting understand.dispatch ({', '.join(project)}) does not switch "
            f"provider: using {', '.join(chosen)}; only your own settings "
            f"({iaso_home() / 'config.yaml'}) do")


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
