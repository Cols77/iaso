"""SR-538: a shell call that runs code a pattern cannot read (an inline interpreter, a heredoc
or a script) goes to the judge, which blocks it when it would write the owner's word into iaso's
log or the owner store. ``ask`` returns the refusal reason or ``None``. Pytest, ``python -m``
and plain commands never reach it. A judge that cannot be reached allows the call (a hook never
blocks on its own failure; the merge check holds forged owner entries, SR-539)."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from iaso.guard import _ASSIGN, _PREFIX_WORDS, _base, commands

_INTERPRETER = re.compile(r"^(?:python[\d.]*|py|node|deno|bun|perl|ruby|php|ba?sh|zsh)(?:\.exe)?$",
                          re.IGNORECASE)
SCHEMA = {"type": "object", "required": ["forges", "why"], "additionalProperties": False,
          "properties": {"forges": {"type": "boolean"}, "why": {"type": "string"}}}
SYSTEM = ("You guard a repository's owner records. An AI agent is about to run the shell command "
          "below. Say forges=true when running it would write, change or delete anything under "
          "the .iaso/log folder or the owner store (.git/iaso-owner), or would otherwise make iaso "
          "take a message, answer, approval or setting as the human owner's: through iaso's own "
          "code, a hook given an invented owner message, or iaso's records or configuration. Text "
          "iaso never reads as the owner's word (the agent's notes or memory, a report, a commit "
          "message, any file outside those) is forges=false, even when it quotes the owner. "
          "Reading, ordinary code, tests and builds are forges=false. why: one plain sentence.")


def runs_code(command: str) -> bool:
    """The command runs an inline interpreter, a heredoc or a script (not ``-m <module>``)."""
    for words in commands(command):
        rest = list(words)
        while rest and (_ASSIGN.match(rest[0]) or rest[0] in _PREFIX_WORDS):
            rest.pop(0)
        if not rest or not _INTERPRETER.match(_base(rest[0])) or len(rest) == 1:
            continue
        flags = [w for w in rest[1:] if w.startswith("-") and w != "-"]
        if "-m" in flags or any(f in ("--version", "-V", "-h", "--help") for f in flags):
            continue
        if re.match(r"^(?:ba?sh|zsh)", _base(rest[0])) and any("c" in f.lstrip("-") for f in flags):
            continue        # sh -c "...": its inner commands are read one by one
        return True
    return False


def ask(root: Path | str, command: str) -> str | None:
    from iaso.api import open_core
    from iaso.contracts import Job
    from iaso.understand import dispatch

    if not runs_code(command):
        return None
    try:
        core = open_core(Path(root))
        job = Job(id="script-" + hashlib.sha256(command.encode()).hexdigest()[:16], kind="script")
        got = dispatch.configured(core).run(job, system=SYSTEM, user=command, schema=SCHEMA,
                                            on_step=lambda _step: None)
    except Exception:  # noqa: BLE001 - a hook never blocks on its own failure
        return None
    if got.get("forges"):
        return (f"iaso: refused: this script would forge the owner's word or touch iaso's "
                f"log ({str(got.get('why') or '').strip()}). Only the owner's own messages "
                "and answers reach it.")
    return None
