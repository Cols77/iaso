"""SR-496: the six guards of a normal session, kept in one place. The record judge reads every
requirement against this list (``understand/agents/judge.md``)."""

from __future__ import annotations

NORMAL_GUARDS = ("clarify-gate", "records-per-change", "untraced-line", "judge", "proofs",
                 "merge-hold")


def say(guard: str) -> str:
    """A guard in the owner's words."""
    return guard.replace("-", " ")

# SR-500: the paths outside a normal session, self-fix first; each one's requirement holds its
# guard table (the ``guards`` field: guard -> "kept" | "replaced by X" | "dropped, why")
OUTSIDE_PATHS = {"self-fix": "SR-501", "landing-job": "SR-502", "intent-build": "SR-503",
                 "land-workflow": "SR-504", "codex-host": "SR-505", "hermes-host": "SR-524",
                 "evaluator": "SR-525"}


def table(record) -> dict[str, tuple[str, str]]:
    """The guards a requirement states, as ``guard -> (state, detail)``; a guard left unsaid is
    missing, so a table equal to NORMAL_GUARDS says them all."""
    found = record.fields.get("guards") or {}
    out = {}
    for guard in NORMAL_GUARDS:
        if guard in found:
            text = str(found[guard]).strip()
            state = text.split()[0].strip(",;:") if text else ""
            out[guard] = (state, text[len(state):].strip(" ,;:"))
    return out


def owner_yes(core, path: str, guard: str) -> bool:
    """A decision naming the path's requirement and the guard that the owner chose to drop."""
    sr = OUTSIDE_PATHS[path]
    return any(r.kind == "decision" and sr in r.body + str(r.fields) and say(guard) in
               (r.body + str(r.fields)).replace("-", " ") and "drop" in str(r.fields).lower()
               for r in core.index().values())


def needs_table(words: str) -> bool:
    """Any wording that changes code or records outside a normal session needs the table; a
    claim of 'only through an existing command' or 'an improvement to' changes nothing."""
    import re

    return bool(re.search(r"\b(commits?|records?|code|branch|merges?|writes?|changes?)\b",
                          words, re.I))
