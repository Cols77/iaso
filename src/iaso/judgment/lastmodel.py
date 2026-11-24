"""SR-460: which decision model gave the last judgment, kept for the band (``judge.json`` in
iaso's state folder). Never raises: the band is not worth a failed judgment."""

from __future__ import annotations

import json
from pathlib import Path

from iaso.paths import state_dir

NAMES = {"heygen/heygen-decision-1-turbo": "HeyGen Decision Turbo",
         "perplexity/pplx-decider-v1.3:free": "Perplexity Decider V1.3"}
NO_CREDITS = "HeyGen has no more credits; Perplexity Decider V1.3 is answering"


def _path(root: Path) -> Path:
    return state_dir(Path(root)) / "judge.json"


def record(root: Path, model: str) -> None:
    try:
        path = _path(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"model": model}), encoding="utf-8")
    except OSError:
        pass


def band_fields(root: Path) -> dict[str, str]:
    """``judge_model`` (display name, "" before any judgment) and ``judge_notice``."""
    try:
        model = str(json.loads(_path(root).read_text(encoding="utf-8")).get("model") or "")
    except (OSError, ValueError, AttributeError):
        model = ""
    return {"judge_model": NAMES.get(model, model),
            "judge_notice": NO_CREDITS if model.startswith("perplexity/") else ""}
