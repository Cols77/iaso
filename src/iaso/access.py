"""SR-593: the one access table. Every kind of file in the project is a row: who owns it and the
loop stages at which the agent may write it. ``guard.py`` (the log, the owner's store, the owner's
commands) and ``main_guard.py`` (main's checkout) are rows here; a refusal names its row.

``stages`` is the tuple of loop stages where the agent may write the kind; ``()`` means never (a
row owned by iaso or the owner). A stage of ``None`` (no loop) refuses only the never rows.
Standard library only: the hook imports it on every guarded tool call."""

from __future__ import annotations

import re
from dataclasses import dataclass

STAGES = ("clarify", "plan", "build", "proven")


@dataclass(frozen=True)
class Row:
    name: str
    owner: str
    stages: tuple[str, ...]
    patterns: tuple[str, ...] = ()   # regexes on the posix path, anchored at a folder start
    why: str = ""
    sample: str = ""   # one path the row names (SR-592: a test finds a row that allows something)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    row: str | None = None
    message: str = ""
    next_step: str = ""   # SR-592: the one step that goes on


_ROOT_CONFIG = (r"pyproject\.toml", r"uv\.lock", r"\.gitattributes", r"\.gitignore",
                r"\.python-version")
_ROOT_DOCS = (r"README\.md", r"CHANGELOG\.md", r"CONTRIBUTING\.md", r"IDEA\.md", r"LICENSE",
              r"SECURITY\.md")

# first match wins: the specific rows come before the broad ones
ROWS: tuple[Row, ...] = (
    Row("log", "iaso", (), (r"\.iaso/log(?:/|$)",), "iaso's log is written by iaso alone"),
    # before "session": a work copy lives under .iaso/wt/
    Row("record_files", "capture", (),
        (r"\.iaso/(?:intents|requirements|decisions|features)/[^/]+\.md$",),
        "records are written only through iaso capture (DEC-876)"),
    Row("owner_store", "owner", (), (r"iaso-owner(?:/|$)",),
        "the owner's store is written by the owner's hooks alone"),
    Row("ideas", "iaso", (), (r"iaso-ideas\.json",),
        "the idea ledger is written by iaso alone: use iaso ideas (SR-646)"),
    Row("session", "agent", STAGES, (r"\.iaso/(?:session|wt)/",),
        "iaso's session scratch is never frozen (SR-592: every stage keeps one allowed action)",
        ".iaso/session/note.txt"),
    Row("loop", "loop", STAGES,
        (r"\.(?:brief|plan|review-plan)-[^/]+$", r"\.iaso/(?:studies|concepts)/"),
        "the loop's own working files (plan, brief, reviews, studies, concept notes) are never "
        "frozen: freezing them would stall the loop (SR-592)", ".plan-INT-170-r3.md"),
    Row("records", "intent", ("clarify", "plan"),
        (r"\.iaso/(?:decisions|requirements|intents|features|ncs|proofs|proofs-out|eval"
         r"|evidence)/", r"\.iaso/[^/]+\.(?:json|yaml)$"),
        "the intent's records are frozen from the build stage"),
    Row("plans", "intent", ("clarify", "plan"),
        (r"\.findings-INT-[\w.-]+$",),
        "the plan's findings are frozen from the build stage"),
    Row("tests", "agent", ("build",), (r"tests/",), "tests are frozen before the build stage"),
    Row("docs", "agent", ("clarify", "plan", "build"),
        (r"docs/", *_ROOT_DOCS), "documents are frozen at the proven stage"),
    Row("code", "agent", ("build",),
        (r"(?:src|plugin|scripts|ui|bench|examples|\.github|\.claude|\.claude-plugin|\.hermes)/",
         r"\.iaso/\.git(?:attributes|ignore)$", *(p + "$" for p in _ROOT_CONFIG)),
        "code is frozen before the build stage"),
    # the rows below name no path: their guards decide from the command or the checkout
    Row("commands", "owner", (), (), "the command is the owner's alone"),
    Row("main_checkout", "owner", (), (),
        "edits in main's checkout are refused (main_guard.refusal decides)"),
)
_COMPILED = tuple((r, tuple(re.compile(r"(?:^|/)" + p) for p in r.patterns)) for r in ROWS)


def _norm(path: str) -> str:
    return path.replace("\\", "/")


def row_for(path: str) -> Row | None:
    norm = _norm(path)
    return next((r for r, pats in _COMPILED if any(p.search(norm) for p in pats)), None)


def unowned(paths: list[str]) -> list[str]:
    """The paths no row names."""
    return [p for p in paths if row_for(p) is None]


def _next_step(row: Row, stage: str | None) -> str:
    if row.owner == "capture":
        return "iaso capture --file <doc.json> (an \"updates\" entry rewords a record)"
    if row.stages and stage is not None:
        back = next((s for s in STAGES[:STAGES.index(stage)] if s in row.stages), None)
        if back is None:   # the allowed stage is ahead: only the gate goes on
            return "iaso intent gate (passing the gate moves the loop to a stage that allows it)"
        return f"iaso intent reopen --to {back} --reason <why>"
    if row.owner == "iaso":   # nothing to ask: iaso's commands read what it holds
        return "leave it to iaso; iaso status, iaso show and iaso explain read what it holds"
    return "iaso status (this belongs to " + row.owner + "; ask the owner with iaso intent)"


def _refuse(row: Row, text: str, stage: str | None = None) -> Decision:
    step = _next_step(row, stage)
    return Decision(False, row.name,
                    f"{text} (access row: {row.name}, owner: {row.owner}). Next: {step}", step)


def decide(path: str, stage: str | None = None) -> Decision:
    """May the agent write ``path`` at ``stage``? A path no row names is allowed here (the
    unowned test is what keeps tracked files named)."""
    row = row_for(path)
    if row is None:
        return Decision(True)
    if row.name == "log":
        from iaso.guard import LOG_REASON

        return _refuse(row, LOG_REASON, stage)
    if row.name == "record_files":
        from iaso.guard import RECORD_REASON

        return _refuse(row, RECORD_REASON, stage)
    if not row.stages or (stage is not None and stage not in row.stages):
        return _refuse(row, f"iaso: refused: {row.why}"
                       + (f" (stage: {stage})" if stage else ""), stage)
    return Decision(True, row.name)


def decide_command(command: str, stage: str | None = None) -> Decision:
    """May the agent run the shell ``command``? Decided by guard.py's rules, each refusal
    mapped to its row."""
    from iaso.guard import denied_command

    reason = denied_command(command)
    if reason is None:
        return Decision(True)
    text = _norm(command)
    name = next((n for n, part in (("log", ".iaso/log"), ("owner_store", "iaso-owner"),
                                   ("ideas", "iaso-ideas.json")) if part in text), "commands")
    return _refuse(next(r for r in ROWS if r.name == name), reason)
