"""The model menu (ENGINE; INT-150, SR-481): which model each part of iaso runs, and the
owner's pick saved in their own ``$IASO_HOME/config.yaml`` under ``understand.parts.<part>``
(``provider`` and ``model``). Never the project's settings. A part with no pick keeps today's
resolution."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from iaso.contracts import NoModel


def pick(part: str | None, root: Any = None) -> tuple[str, str] | None:
    """The owner's (provider, model) for ``part``, else None: that of the recipe they picked for
    the loop open in ``root`` first (SR-713), then the one for this machine."""
    from iaso import levels
    from iaso.understand.dispatch import providers

    part = {"self-fix": "fixer"}.get(part or "", part or "")   # dispatch's role name
    if root is not None and (own := (levels.loop_recipe(root).get("models") or {}).get(part)):
        provider, _, model = str(own).partition(":")
        return provider, model
    named = (providers.owner_settings().get("parts") or {}).get(part)
    if isinstance(named, dict) and named.get("provider") and named.get("model"):
        return str(named["provider"]), str(named["model"])
    return None


def model_for(part: str, root: Any) -> tuple[str, str]:
    """The (provider, model) ``part`` runs now: the owner's pick, else the size's model."""
    from iaso.config import load_config, model_of
    from iaso.understand.dispatch import catalogue, providers

    if (named := pick(part)):
        return named
    config = load_config(Path(root))
    if part == "judge":     # the decision model the judge's settings name
        return "openrouter", str(config.judgment.judge.get("model") or "")
    # the part's own setting (a size or a model), else the part's default size
    field = {"reader": "model", "verdict": "judge_model", "repin": "repin_model",
             "diagnose": "diagnose_model", "fixer": "repin_model"}.get(part)
    size = str(getattr(config.understand, field)) if field else catalogue.PARTS[part]["size"]
    provider = providers.resolve(Path(root), None, part)[0][0]
    return provider, model_of(config, size, provider)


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
        return f"{choice!r} is not eligible for {part} here (see `iaso models menu`)"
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
