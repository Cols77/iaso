"""Text normalization and hashing primitives (spec 5.4, 12.4).

Extracted and simplified from pi-agent-factory's ``substrate/freshness/fingerprint.py``
(``sha256_bytes``). Standard library only, so hooks can import it cheaply.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import unicodedata
from pathlib import Path
from typing import Any

_DERIVED_RE = re.compile(r"<!-- derived -->.*?<!-- end derived -->[ \t]*\n?", re.DOTALL)


def normalize_text(s: str) -> str:
    """CRLF and lone CR to LF, NFC, derived blocks removed, trailing whitespace and blank
    lines dropped (spec 5.4 body rules)."""
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = unicodedata.normalize("NFC", s)
    s = _DERIVED_RE.sub("", s)
    lines = [line.rstrip() for line in s.split("\n")]
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)


def canonical_json(obj: Any) -> bytes:
    """Sorted keys, compact separators, UTF-8. Non-JSON values (dates) become strings."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      default=str).encode("utf-8")


def sha256_bytes(b: bytes) -> str:
    return "sha256:" + hashlib.sha256(b).hexdigest()


def sha256_text(s: str) -> str:
    """Hash of the normalized text."""
    return sha256_bytes(normalize_text(s).encode("utf-8"))


def file_digest(path: Path) -> str:
    """Normalized-text hash of a file, or the raw-bytes hash when it is not UTF-8 text."""
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return sha256_bytes(raw)
    if "\x00" in text:
        return sha256_bytes(raw)
    return sha256_text(text)


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# Owner rule 2026-12-22: no home or temp path in a new tracked record or log entry.
_BEFORE = r"(?<![\w.~-])"
# One pass, the temp folder first: Windows keeps it in the home folder.
_MACHINE = re.compile(
    r"(?P<tmp>" + _BEFORE + r"(?:/tmp|/var/folders|/run/user)(?=/|$)"
    r"|[A-Za-z]:[/\\]Users[/\\][^/\\]+[/\\]AppData[/\\]Local[/\\]Temp)"
    r"|" + _BEFORE + r"(?:[A-Za-z]:)?[/\\](?:home|Users)[/\\][^/\\\s\"'`)]+"
    r"(?=[/\\]|$|[\s\"'`)])")


def scrub_paths(value: Any, root: Path | str | None = None) -> Any:
    """``value`` (a string, or the strings inside a list or dict) with a path in the
    repository made relative to it, another home folder written ``~`` and a temp folder
    ``<tmp>``: what a new record or log entry may hold (never an absolute machine path)."""
    if isinstance(value, dict):
        return {k: scrub_paths(v, root) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub_paths(v, root) for v in value]
    if not isinstance(value, str):
        return value
    if root is not None:
        for base in (Path(root), Path(root).resolve()):     # Windows writes it with \ or /
            value = value.replace(f"{base.as_posix()}/", "")
            for sep in "/\\":
                value = value.replace(f"{base}{sep}", "")
    return _MACHINE.sub(lambda m: "<tmp>" if m["tmp"] else "~", value)
