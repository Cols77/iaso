"""SR-496: the six guards of a normal session, kept in one place. The record judge reads every
requirement against this list (``understand/agents/judge.md``)."""

from __future__ import annotations

NORMAL_GUARDS = ("clarify-gate", "records-per-change", "untraced-line", "judge", "proofs",
                 "merge-hold")


def say(guard: str) -> str:
    """A guard in the owner's words."""
    return guard.replace("-", " ")
