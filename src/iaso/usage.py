"""One local record per model call: when, which job, which model, the tokens it used and whether
it worked. Never any prompt or answer text. The file is in the git common directory (this machine
only, never committed, kept when a work copy goes). Writing it never fails a job."""

from __future__ import annotations

import contextlib
import json
import time
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

FILE = "iaso-model-usage.jsonl"
# the record's count -> the names the hosts send it under (claude, then OpenAI-style)
TOKENS = {"input": ("input_tokens", "prompt_tokens"),
          "cache_write": ("cache_creation_input_tokens",),
          "cache_read": ("cache_read_input_tokens",),
          "output": ("output_tokens", "completion_tokens")}


def _path(root: Any) -> Path:
    from iaso.heavy import common_dir

    return common_dir(Path(root)) / FILE


def _used(raw: Any) -> dict[str, Any]:
    """The counts in a host's JSON reply (its text, or already read); None: not said."""
    data = json.loads(raw) if isinstance(raw, (str, bytes)) and raw else raw
    data = data if isinstance(data, Mapping) else {}
    usage = data.get("usage") if isinstance(data.get("usage"), Mapping) else {}
    out: dict[str, Any] = {key: next((usage[n] for n in names if n in usage), None)
                           for key, names in TOKENS.items()}
    cost = data.get("total_cost_usd", usage.get("cost"))
    if cost is not None:
        out["cost_usd"] = cost
    if isinstance(data.get("modelUsage"), Mapping):
        out["models_used"] = sorted(data["modelUsage"])
    return out


def record(root: Any, *, host: str, kind: str, model: str, seconds: float, raw: Any = None,
           result: str = "ok", case: str = "") -> None:
    """Append one call; ``root`` None (no repository known) records nothing."""
    if root is None:
        return
    with contextlib.suppress(Exception):   # a record is never worth a failed job
        try:
            used = _used(raw)
        except ValueError:
            used = _used(None)
        row = {"time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "host": host,
               "kind": kind, "case": case, "model": model, "duration_ms": round(seconds * 1000),
               "result": result, **used}
        with _path(root).open("a", encoding="utf-8") as out:
            out.write(json.dumps(row) + "\n")


@contextlib.contextmanager
def call(root: Any, host: str, kind: str, model: str, case: str = "") -> Iterator[dict[str, Any]]:
    """Around one model call: put the host's reply in ``["raw"]``; a raise is recorded too."""
    seen: dict[str, Any] = {}
    start, result = time.monotonic(), "ok"
    try:
        yield seen
    except BaseException as exc:
        result = str(getattr(exc, "step", "") or type(exc).__name__)
        raise
    finally:
        record(root, host=host, kind=kind, model=model, seconds=time.monotonic() - start,
               raw=seen.get("raw"), result=result, case=case)


def usd(raw: Any) -> float:
    """What a host's JSON reply says it cost; 0 when it says nothing."""
    try:
        return float(_used(raw).get("cost_usd") or 0)
    except (ValueError, TypeError):
        return 0.0


def spent(root: Any, but: tuple[str, ...] = ()) -> float:
    """What the calls recorded in ``root`` cost, save those of the kinds in ``but``."""
    total = 0.0
    with contextlib.suppress(Exception):    # no record: nothing known to be spent
        for line in _path(root).read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            total += 0 if row.get("kind") in but else row.get("cost_usd") or 0
    return total


def totals(root: Any) -> list[str]:
    """The recorded calls summed per job kind and model, then all of them."""
    import subprocess

    sums: dict[tuple[str, str], dict[str, float]] = {}
    try:
        lines = _path(root).read_text(encoding="utf-8").splitlines()
    except (OSError, subprocess.CalledProcessError):
        lines = []
    for line in lines:
        try:
            row = json.loads(line)
            keys = [(row["kind"], row["model"] or "default"), ("all", "")]
        except (ValueError, KeyError, TypeError):
            continue
        for key in keys:
            into = sums.setdefault(key, dict.fromkeys(
                ("calls", "failed", "unknown", *TOKENS, "cost_usd"), 0))
            into["calls"] += 1
            into["failed"] += row.get("result") != "ok"
            into["unknown"] += row.get("input") is None and row.get("output") is None
            for name in (*TOKENS, "cost_usd"):
                into[name] += row.get(name) or 0
    return [f"{' '.join(filter(None, key))}: {s['calls']} calls ({s['failed']} failed, "
            f"{s['unknown']} of unknown use), input {s['input']}, cache write {s['cache_write']}, "
            f"cache read {s['cache_read']}, output {s['output']}, ${s['cost_usd']:.2f}"
            for key, s in sorted(sums.items(), key=lambda kv: (kv[0] == ("all", ""), kv[0]))]
