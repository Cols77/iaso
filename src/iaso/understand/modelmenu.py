"""The model menu (ENGINE; INT-150, SR-481): which model each part of iaso runs, and the
owner's pick saved in their own ``$IASO_HOME/config.yaml`` under ``understand.parts.<part>``
(``provider`` and ``model``). Never the project's settings. A part with no pick keeps today's
resolution."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from iaso.contracts import NoModel


def pick(part: str | None) -> tuple[str, str] | None:
    """The owner's (provider, model) for ``part``, else None."""
    from iaso.understand.dispatch import providers

    named = (providers.owner_settings().get("parts") or {}).get(part or "")
    if isinstance(named, dict) and named.get("provider") and named.get("model"):
        return str(named["provider"]), str(named["model"])
    return None


def model_for(part: str, root: Any) -> tuple[str, str]:
    """The (provider, model) ``part`` runs now: the owner's pick, else the size's model."""
    from iaso.config import load_config, model_of
    from iaso.understand.dispatch import catalogue, providers

    if (named := pick(part)):
        return named
    provider = providers.resolve(Path(root), None, part)[0][0]
    return provider, model_of(load_config(Path(root)), catalogue.PARTS[part]["size"], provider)


def menu(root: Any) -> list[dict[str, Any]]:
    from iaso.understand.dispatch import catalogue, providers

    rows = []
    for part in catalogue.PARTS:
        try:
            provider, model = model_for(part, root)
        except NoModel:
            provider, model = "", ""
        rows.append({"part": part, "current": {"provider": provider, "model": model},
                     **catalogue.eligible(part, agent=providers.process_agent())})
    return rows


def save(part: str, choice: str, root: Any) -> str | None:
    """Save ``provider:model`` for ``part``; the refusal when it is not eligible, else None."""
    import yaml

    from iaso.launcher import iaso_home
    from iaso.understand.dispatch import catalogue, providers

    provider, _, model = choice.partition(":")
    if part not in catalogue.PARTS:
        return f"{part!r} is not a part ({', '.join(catalogue.PARTS)})"
    offered = catalogue.eligible(part, agent=providers.process_agent())["offered"]
    if not any(e["provider"] == provider and e["model"] == model for e in offered):
        return f"{choice!r} is not eligible for {part} here; run `iaso models menu` to see which are"
    path = iaso_home() / "config.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except OSError:
        data = {}
    # shortcut: rewriting the file drops its comments, keep only its values
    data.setdefault("understand", {}).setdefault("parts", {})[part] = {
        "provider": provider, "model": model}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return None
