"""SR-602: plain checks of a design presentation before it is published."""

from __future__ import annotations

import re
from pathlib import Path

# The fixed order (DEC-892: an empty section may be absent, so only REQUIRED must be there;
# SR-511 EX-1: cost, status and evidence always show).
# "Changed part: <name>" repeats once per changed part.
SECTIONS = ("Which loop", "Change at a glance", "Where it sits", "Changed part",
            "Cost and limits", "Status")
REQUIRED = ("Which loop", "Change at a glance", "Cost and limits", "Status")
_KINDS = {"flowchart", "graph", "sequenceDiagram", "classDiagram", "stateDiagram",
          "stateDiagram-v2", "erDiagram", "journey", "gantt", "timeline", "gitGraph",
          "mindmap", "block-beta", "quadrantChart", "xychart-beta", "pie"}
_FENCE = re.compile(r"```(\w*)[^\n]*\n(.*?)```", re.S)
_LINK = re.compile(r"\]\(concept:([^)\s]+)\)")
_RECORD = re.compile(r"\b(?:INT|SR|DEC|FEAT|NC)-\d+\b")
_UNFINISHED_EDGE = re.compile(r"(?:-+>|-\.+->|={2,}>|-{3,}|~{3,})(?:\s*\|[^|\n]*\|?)?\s*;?$")
# A label in square brackets with a bare parenthesis in it: mermaid draws nothing (quoted, it does).
_BARE_PAREN = re.compile(r"""\[(?!["'\[(/\\])[^\]"\n]*[()][^\]"\n]*\]""")


def _parses(code: str) -> bool:
    lines = [line for line in map(str.strip, code.splitlines())
             if line and not line.startswith("%%")]
    if not lines:
        return False
    head = lines[0].split()
    if head[0] not in _KINDS:
        return False
    if head[0] in ("flowchart", "graph"):
        if len(head) > 1 and head[1] not in ("TB", "TD", "BT", "RL", "LR"):
            return False
        # Mermaid allows an edge's destination on the next line.
        if _UNFINISHED_EDGE.search(lines[-1]) or any(map(_BARE_PAREN.search, lines)):
            return False
    diagram = "\n".join(lines)
    return all(diagram.count(a) == diagram.count(b) for a, b in ("[]", "()", "{}"))


def problems(root: Path, body: str) -> list[str]:
    found: list[str] = []
    titles = [m.group(1).strip() for m in re.finditer(r"^## (.+?)\s*$", body, re.M)]
    rank = []
    for title in titles:
        name = "Changed part" if title.startswith("Changed part") else title
        if name in SECTIONS:
            rank.append(SECTIONS.index(name))
    found += [f"the section '{s}' is missing" for s in REQUIRED
              if SECTIONS.index(s) not in rank]
    if rank != sorted(rank):
        found.append("the sections are out of order; the order is " + ", ".join(SECTIONS))
    diagrams = [code for lang, code in _FENCE.findall(body) if lang == "mermaid"]
    if not diagrams:
        found.append("no mermaid diagram: the presentation needs at least one")
    found += [f"diagram {n} does not parse as mermaid" for n, code in enumerate(diagrams, 1)
              if not _parses(code)]
    prose = re.sub(r"`[^`\n]*`", "", _FENCE.sub("", body))
    if "..." in prose or "…" in prose:
        found.append("text is cut with an ellipsis: write a complete sentence or title")
    for slug in dict.fromkeys(_LINK.findall(body)):
        if not (root / ".iaso" / "concepts" / f"{slug}.md").is_file():
            found.append(f"the concept link '{slug}' has no note: write it first")
    return found


def check(root: Path, body: str, what: str = "design presentation") -> None:
    from iaso import levels

    # shortcut: a presentation with none of the fixed headings is not read as one and is not
    # checked (older plain previews); upgrade when the guide's shape is mandatory.
    if what != "sketch" and not re.search(r"^## (?:" + "|".join(SECTIONS) + ")", body, re.M):
        return
    named = dict.fromkeys(_RECORD.findall(body)) if what == "sketch" else ()
    faults = [*problems(root, body), *(
        f"it names {r}: say what that is in the owner's words" for r in named)]     # SR-635
    found = "; ".join(faults)
    if found and levels.stop("gate.form", f"the {what} is refused: {found}", root, points=faults,
                             hint=f"the {what} is published as it is, but:"):
        raise ValueError(f"the {what} is refused: {found}")
