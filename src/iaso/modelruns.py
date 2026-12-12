"""Which model ran each job (ENGINE; INT-143, SR-467).

Every model run IASO makes (a job, the proof evaluator, a self-fix stage) adds one line to
``.iaso/cache/model-runs.jsonl`` with its provider and model; a run that waited because its
provider could not serve says ``waiting`` and the cause. ``iaso models [--json]`` shows them."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from iaso.cliutil import add_common, emit, resolve_root
from iaso.paths import state_dir


def _path(root: Any) -> Path:
    return state_dir(Path(root)) / "cache" / "model-runs.jsonl"


def record(root: Any, job: str, kind: str, provider: str, model: str | None,
           status: str = "ran", cause: str = "") -> None:
    """Add one run. ``status``: ran, waiting (the provider could not serve) or failed. Never
    raises: a log that cannot be written must not fail the run."""
    if root is None:    # a dispatcher outside any repository has no log to add to
        return
    row = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "job": job, "kind": kind,
           "provider": provider, "model": model or "", "status": status,
           "cause": " ".join(str(cause).split())[:160]}
    try:
        path = _path(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as out:
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def failed(root: Any, job: str, kind: str, provider: str, model: str | None,
           exc: BaseException) -> None:
    """Record a run that raised: waiting when its provider could not serve, else failed."""
    from iaso.contracts import DispatchError, host_unavailable

    cause = exc.message if isinstance(exc, DispatchError) else str(exc)
    record(root, job, kind, provider, model,
           "waiting" if host_unavailable(exc) else "failed", cause)


def read(root: Any) -> list[dict[str, Any]]:
    try:
        lines = _path(root).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def lines(rows: list[dict[str, Any]]) -> list[str]:
    if not rows:
        return ["iaso models: no model has run yet"]
    out = ["iaso models: the model runs, oldest first"]
    for r in rows:
        text = (f"  {r.get('at', '')}  {r.get('job', '')}  {r.get('provider', '')}  "
                f"{r.get('model') or 'its own model'}  {r.get('status', '')}")
        if r.get("cause"):
            text += f": {r['cause']}"
        out.append(text)
    return out


def run(command: str, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="iaso models",
        description="Show the provider and model of every model run, and the jobs waiting.")
    parser.add_argument("action", nargs="*", help="menu, or set <part> <provider>:<model> "
                        "(SR-481: the owner's pick, saved in their own settings)")
    add_common(parser)
    args = parser.parse_args(argv)
    if args.action:
        return _menu(resolve_root(args.root), args.action, args.as_json)
    rows = read(resolve_root(args.root))
    emit(rows if args.as_json else lines(rows), args.as_json)
    return 0


def _menu(root: Path, action: list[str], as_json: bool) -> int:
    from iaso.understand import modelmenu

    if action == ["menu"]:
        rows = modelmenu.menu(root)
        emit(rows if as_json else [f"{r['part']}: {r['current']['provider']}:"
                                   f"{r['current']['model']}" for r in rows], as_json)
        return 0
    if action[0] == "set" and len(action) == 3:
        refused = modelmenu.save(action[1], action[2], root)
        if refused:
            sys.stderr.write(f"iaso models: {refused}\n")
            return 3
        emit([f"iaso models: {action[1]} now runs {action[2]}"], False)
        return 0
    sys.stderr.write("iaso models: use `menu` or `set <part> <provider>:<model>`\n")
    return 2
