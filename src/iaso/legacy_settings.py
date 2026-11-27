"""Old settings and old log entries read as the judge that replaced JEV (SR-461).

The one place that may name the old judge: a repository's ``config.yaml`` and the log entries
written before the change keep their old words, and are read as the new ones. Nothing here
writes the old names back.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

_OLD = "jev"
OLD_SETUP_KIND = f"{_OLD}-setup"
_DROPPED = ("provider", "model", "validated_against", "credential_env", "path", "fallback_model")


def old_user_config_path(config: Path) -> Path:
    """The retired filename for the user-level env-file pointer."""
    return config.with_name(f"{_OLD}.json")


def old_user_store_path(store: Path) -> Path:
    """The retired filename for the raw credential store."""
    return store.with_name(_OLD)


def read_old_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    """``config.yaml`` content with the old judge's settings under the new names. The old
    provider's model, endpoint and credential name are dropped (the new judge's own apply)."""
    data = dict(data)
    judgment = data.get("judgment")
    if isinstance(judgment, Mapping) and (_OLD in judgment or judgment.get("backend") == _OLD):
        judgment = dict(judgment)
        old = judgment.pop(_OLD, None)
        if judgment.get("backend") == _OLD:
            judgment["backend"] = "judge"
        if isinstance(old, Mapping) and "judge" not in judgment:
            kept = {k: v for k, v in old.items() if k not in _DROPPED
                    and "typesafe" not in str(v).lower()}
            judgment["judge"] = kept
        data["judgment"] = judgment
    approve = data.get("auto_approve")
    if isinstance(approve, Mapping) and approve.get("backend") == _OLD:
        data["auto_approve"] = {**approve, "backend": "judge"}
    understand = data.get("understand")
    if isinstance(understand, Mapping) and f"repin_{_OLD}_threshold" in understand:
        understand = dict(understand)
        understand.setdefault("repin_judge_threshold", understand.pop(f"repin_{_OLD}_threshold"))
        data["understand"] = understand
    return data


def read_old_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    """A log entry's payload written under the old judge's names, read under the new ones."""
    old_by = payload.get("by") == f"auto-{_OLD}"
    old_backend = str(payload.get("backend") or "").startswith(f"{_OLD}:")
    old_keys = [k for k in payload if isinstance(k, str) and k.startswith(f"{_OLD}_")]
    auto = payload.get("auto")
    old_auto = isinstance(auto, Mapping) and auto.get("judge") == _OLD
    if not (old_by or old_backend or old_keys or old_auto):
        return payload
    out = {(f"decider_{k[4:]}" if k in old_keys else k): v for k, v in payload.items()}
    if old_by:
        out["by"] = "auto-judge"
    if old_backend:
        out["backend"] = "judge:" + str(payload["backend"]).split(":", 1)[1]
    if old_auto:
        out["auto"] = {**auto, "judge": "judge"}
    return out
