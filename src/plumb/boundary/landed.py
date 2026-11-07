"""What a landing's own merge check already covered, left out of the push (report-ba903806).

The pre-push hook judges a push as one merge of ``base..HEAD`` (SR-260). Each landing into the
default branch inside that range already passed the quick check that let git record it: the
pre-merge-commit (or prepare-commit-msg) hook for a merge commit, the post-merge hook for a
fast-forward, which it undoes when the check holds. The landing job (SR-296) then writes
``.plumb/cache/landed/<head>.json`` (``landing.land``: ``before`` and ``head``) and commits
its tidy, whose subject names the head (``landing.tidy_subject``). ``landed`` reads this
checkout's markers: on the first-parent line of ``base..HEAD``, the commits of each landing's
``before..head`` and the landing job's own tidy commit right after it are covered. The push
judges the rest (``Coverage.unchecked``: the other first-parent commits, with what an unchecked
merge brought) and the working tree (``changes``), not the covered landings' proofs, questions
or log changes again. A landing recorded with ``--no-verify`` has a marker too: the owner's
call, like a push with it. A push from a checkout that landed nothing has no markers and judges
the whole range, as before."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"   # git's empty tree: a root's parent


@dataclass(frozen=True)
class Coverage:
    """``covered``: the first-parent commits of ``base..HEAD`` a landing's check covered;
    ``unchecked``: the other first-parent commits, newest first; ``judged``: every commit of
    the range the push still judges (the unchecked ones and what an unchecked merge brought)."""

    base: str
    covered: tuple[str, ...] = ()
    unchecked: tuple[str, ...] = ()
    judged: frozenset[str] = frozenset()


def _git(root: Path, *args: str) -> str | None:
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
    return result.stdout if result.returncode == 0 else None


def markers(root: Path) -> dict[str, dict]:
    """This checkout's landing markers, by the landed head."""
    out: dict[str, dict] = {}
    for path in sorted((Path(root) / ".plumb" / "cache" / "landed").glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out[path.stem] = data if isinstance(data, dict) else {}
    return out


def landed(root: Path, base: str) -> Coverage:
    """The coverage of ``base..HEAD`` by the landings this checkout recorded."""
    from plumb.boundary.landing import tidy_subject

    root = Path(root)
    rows: list[tuple[str, list[str]]] = []   # the first-parent line, newest first
    for line in (_git(root, "rev-list", "--first-parent", "--parents", f"{base}..HEAD")
                 or "").splitlines():
        sha, *parents = line.split()
        rows.append((sha, parents))
    if not rows:
        return Coverage(base=base)
    subjects: dict[str, str] = {}
    for line in (_git(root, "log", "--first-parent", "--format=%H%x1f%s", f"{base}..HEAD")
                 or "").splitlines():
        sha, _sep, subject = line.partition("\x1f")
        subjects[sha] = subject
    marks = markers(root)
    covered: set[str] = set()
    for i, (sha, parents) in enumerate(rows):
        mark = marks.get(sha)
        if mark is not None:   # a landed head: its before..head on the first-parent line
            before = str(mark.get("before") or (parents[0] if parents else ""))
            j = i
            while j < len(rows) and rows[j][0] != before:
                covered.add(rows[j][0])
                j += 1
        elif parents and parents[0] in marks and subjects.get(sha) == tidy_subject(parents[0]):
            covered.add(sha)   # the landing job's own tidy commit (SR-296)
    judged: set[str] = set()
    for sha, parents in rows:
        if sha in covered:
            continue
        if len(parents) > 1:   # an unchecked merge: itself and what it brought
            judged.update((_git(root, "rev-list", f"{parents[0]}..{sha}") or "").split())
        else:
            judged.add(sha)
    return Coverage(base=base, covered=tuple(s for s, _ in rows if s in covered),
                    unchecked=tuple(s for s, _ in rows if s not in covered),
                    judged=frozenset(judged))


def _paths(out: str | None) -> set[str]:
    return {p for p in (out or "").split("\0") if p}


def changes(root: Path, coverage: Coverage) -> tuple[list[str], list[tuple[str, str]]]:
    """What the push still judges, in ``merge.changed_paths``'s shape: the paths each unchecked
    first-parent commit changed (a merge: against its first parent), the working tree's own
    changes and its untracked files; ``(sha, message)`` of every judged commit."""
    root = Path(root)
    paths: set[str] = set()
    for sha in coverage.unchecked:
        out = _git(root, "diff", "--relative", "--name-only", "-z", f"{sha}^1", sha)
        if out is None:   # a root commit
            out = _git(root, "diff", "--relative", "--name-only", "-z", EMPTY_TREE, sha)
        paths |= _paths(out)
    paths |= _paths(_git(root, "diff", "--relative", "--name-only", "-z", "HEAD"))
    paths |= _paths(_git(root, "ls-files", "--others", "--exclude-standard", "-z"))
    messages: list[tuple[str, str]] = []
    for chunk in (_git(root, "log", "--format=%H%x1f%B%x00", f"{coverage.base}..HEAD")
                  or "").split("\0"):
        sha, _sep, message = chunk.strip("\n").partition("\x1f")
        if sha in coverage.judged and message.strip():
            messages.append((sha, message))
    return sorted(paths), messages
