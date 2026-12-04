"""Hermes on OpenRouter free models (SR-474, DEC-698, DEC-691).

The model order, the profile setup (``iaso hosts install hermes --model-setup``) and the
key rule: the key is read only from ``OPENROUTER_API_KEY`` in the environment and is never
written to any file."""

from __future__ import annotations

import os
from pathlib import Path

KEY_ENV = "OPENROUTER_API_KEY"
BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"
FREE_ALTERNATES = ("nvidia/nemotron-3.5-super-vl:free", "google/gemma-4-31b-it:free")
PAID_MODEL = "deepseek/deepseek-v4.1-flash-1017"


def chain(model: str = DEFAULT_MODEL) -> list[str]:
    """The models to try in order for ``model``: itself, the other free ones, the paid last.
    Only a free model falls back; any other is tried alone."""
    if not model.endswith(":free"):
        return [model]
    return [model, *(m for m in (DEFAULT_MODEL, *FREE_ALTERNATES) if m != model), PAID_MODEL]


def is_paid(model: str) -> bool:
    return model == PAID_MODEL


def missing_key_message() -> str:
    return f"{KEY_ENV} is not set in the environment; Hermes on OpenRouter needs it"


def hermes_home() -> Path:
    return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")


def setup(home: Path | None = None, *, dry_run: bool = False) -> list[str]:
    """Write the OpenRouter provider, the default model and the fallback chain into the
    profile's ``config.yaml``, keeping every other entry. Returns the lines to print.
    ``dry_run`` reads the file and reports what would change, writing nothing."""
    import yaml

    path = (home or hermes_home()) / "config.yaml"
    try:
        loaded = yaml.safe_load(path.read_text("utf-8")) if path.exists() else None
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"{path} cannot be read: {exc}") from exc
    config = loaded if isinstance(loaded, dict) else {}
    model = config.get("model") if isinstance(config.get("model"), dict) else {}
    model.update({"provider": "openrouter", "base_url": BASE_URL, "default": DEFAULT_MODEL})
    config["model"] = model
    config["fallback_providers"] = [{"provider": "openrouter", "model": m}
                                    for m in chain()[1:]]
    text = yaml.safe_dump(config, sort_keys=False, allow_unicode=True)
    changed = not path.exists() or path.read_text("utf-8") != text
    if dry_run:
        state = "would change" if changed else "already set"
        return [f"Hermes model: {DEFAULT_MODEL} on OpenRouter ({path}: {state}, nothing written)",
                "fallbacks: " + ", ".join(chain()[1:])]
    if changed:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, "utf-8")
    return [f"Hermes model: {DEFAULT_MODEL} on OpenRouter ({path})",
            "fallbacks: " + ", ".join(chain()[1:]),
            f"the key is read from {KEY_ENV} in the environment; no file holds it",
            f"a run that falls back to the paid model {PAID_MODEL} says so"]
