"""SR-604: the concept base, one note per concept in ``.iaso/concepts/<slug>.md``.

The frontmatter holds ``title``, ``summary`` (the term's one agreed meaning) and ``explains``
({record id: hash when written}); SR-636: ``names`` (what else the project calls it) and
``relations`` ({how: [notes]}, ``RELATIONS``), both absent when there is none.
Every view is read-only for the owner's intent: a stale note is flagged, no turn is held."""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

_LINK = re.compile(r"\]\(concept:([a-z0-9][a-z0-9-]{0,79})\)")
_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,79}")
RELATIONS = ("is part of", "uses", "replaces")


def folder(root: Path) -> Path:
    return Path(root) / ".iaso" / "concepts"


def _hashes(root: Path, ids: list[str]) -> dict[str, str]:
    from iaso.api import open_core

    index = open_core(Path(root)).index()
    return {i: index[i].hash for i in ids if i in index}


def write_note(root: Path, slug: str, title: str, summary: str, body: str,
               explains: list[str] | None = None, names: list[str] | None = None,
               relations: dict[str, list[str]] | None = None) -> Path:
    if not _SLUG.fullmatch(slug):
        raise ValueError(f"'{slug}' is not a note name: use lower-case words joined by dashes")
    head = {"title": title, "summary": " ".join(summary.split()),
            "explains": _hashes(root, list(explains or [])),
            **({"names": list(names)} if names else {}),
            **({"relations": relations} if relations else {})}
    path = folder(root) / f"{slug}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("---\n" + "".join(f"{k}: {json.dumps(v, ensure_ascii=False)}\n"
                                      for k, v in head.items()) + "---\n" + body.lstrip("\n"),
                    encoding="utf-8", newline="\n")
    return path


def read(root: Path, slug: str) -> dict:
    text = (folder(root) / f"{slug}.md").read_text(encoding="utf-8")
    match = re.fullmatch(r"---\n(.*?)\n---\n(.*)", text, re.S)
    head = yaml.safe_load(match.group(1)) if match else {}
    head = head if isinstance(head, dict) else {}
    explains = head.get("explains") or {}
    return {"slug": slug, "title": head.get("title") or slug, "summary": head.get("summary") or "",
            "explains": explains if isinstance(explains, dict) else dict.fromkeys(explains, ""),
            "names": _texts(head.get("names")), "relations": _relations(head.get("relations")),
            "body": match.group(2) if match else text}


def _texts(value: object) -> list[str]:
    return [str(v) for v in value] if isinstance(value, list) else [value] if isinstance(
        value, str) else []


def _relations(value: object) -> dict[str, list[str]]:
    return {str(how): _texts(to) for how, to in value.items()} if isinstance(value, dict) else {}


def _key(name: str) -> str:
    words = " ".join(name.casefold().replace("-", " ").split())
    return words.removeprefix("the ")


def called(note: dict) -> set[str]:
    """Every name that leads to ``note``: its link name, its title and its other names."""
    return {_key(str(n)) for n in (note["slug"], note["title"], *note["names"])}


def find(root: Path, name: str) -> str | None:
    """The note a term is explained in, by any of its names (SR-636 EX-1)."""
    return next((s for s in slugs(root) if _key(name) in called(read(root, s))), None)


def slugs(root: Path) -> list[str]:
    return sorted(p.stem for p in folder(root).glob("*.md"))


def index(root: Path) -> list[str]:
    """One line per note: its link name, title and summary."""
    out = []
    for slug in slugs(root):
        note = read(root, slug)
        out.append(f"{slug}: {note['title']} - {note['summary']}")
    return out


def check(root: Path) -> list[str]:
    """Problems: links and relations to a note that does not exist, a relation of an unknown
    kind, a name two notes share, notes nothing links to."""
    have = set(slugs(root))
    linked: set[str] = set()
    problems: list[str] = []
    owner: dict[str, str] = {}
    for slug in sorted(have):
        note = read(root, slug)
        for name in sorted(called(note)):
            if owner.setdefault(name, slug) != slug:
                problems.append(f"notes '{owner[name]}' and '{slug}' are both called '{name}'")
        for how, targets in note["relations"].items():
            if how not in RELATIONS:
                problems.append(f"note '{slug}' has the relation '{how}'; the relations are "
                                + ", ".join(RELATIONS))
            problems += [f"note '{slug}' {how} '{t}', which has no note"
                         for t in targets if t not in have]
            linked.update(t for t in targets if t != slug)
        for target in dict.fromkeys(_LINK.findall(note["body"])):
            if target not in have:
                problems.append(f"note '{slug}' links to '{target}', which has no note")
            elif target != slug:
                linked.add(target)
    studies = Path(root) / ".iaso" / "studies"
    for path in studies.glob("*.md") if studies.is_dir() else ():
        linked.update(_LINK.findall(path.read_text(encoding="utf-8")))
    problems += [f"note '{s}' is not linked from any note or presentation"
                 for s in sorted(have - linked)]
    return problems


def stale(root: Path) -> list[str]:
    """Notes whose explained records changed since the note was written (DEC-889: no hold)."""
    out = []
    for slug in slugs(root):
        explains = read(root, slug)["explains"]
        if explains and _hashes(root, list(explains)) != explains:
            out.append(slug)
    return out
