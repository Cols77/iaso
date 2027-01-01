"""Reuse local landing checks when pushing the default branch (report-ba903806).

The landing job records the checked range and names its tidy commit. Other commits and
working-tree changes stay in the push check. Old markers cover only their own commit.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

from iaso import levels
from iaso.paths import state_dir


@dataclass(frozen=True)
class Coverage:
    """``covered``: the first-parent commits of ``base..tip`` a landing's check covered;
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
    """This checkout's landing markers, by the landed head; for a landing whose job never
    ended, the note its merge left (``landing.checked_note``)."""
    out: dict[str, dict] = {}
    folder = state_dir(root) / "cache" / "landed"
    for path in (*folder.glob("*.checked"), *folder.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (isinstance(data, dict)
                and str(data.get("line", "")).startswith(f"iaso: landing {path.stem[:12]}:")
                and data.get("head", path.stem) == path.stem):
            out[path.stem] = data
    return out


def _records_only(root: Path, sha: str, subject: str) -> bool:
    """A commit ``log.commit_written`` made: its subject, and nothing outside iaso's folder."""
    from iaso.log import RECORDS_SUBJECT

    if subject != RECORDS_SUBJECT:
        return False
    paths = _paths(_git(root, "diff", "--relative", "--name-only", "--no-renames", "-z",
                        f"{sha}^1", sha))
    prefix = f"{state_dir(root).name}/"
    return bool(paths) and all(p.startswith(prefix) for p in paths)


def only_records_since(root: Path, tip: str) -> bool:
    """HEAD is ``tip``, or ``tip`` and iaso's own small commits: it saves its records at any
    moment, during a push too."""
    if _git(root, "merge-base", "--is-ancestor", tip, "HEAD") is None:
        return False
    rows = [line.split("\x1f") for line in
            (_git(root, "log", "--format=%H%x1f%P%x1f%s", f"{tip}..HEAD") or "").splitlines()]
    return all(len(parents.split()) == 1 and _records_only(root, sha, subject)
               for sha, parents, subject in rows)


def _let_through(root: Path, mark: dict) -> bool:
    """Whether the landing's own check still speaks for it: a marker from before ``checked`` was
    recorded says nothing about it and counts; a landing some checks could not hold (they only
    warned, or were off) counts until one of them holds here."""
    unheld = mark.get("unheld") or ()
    return bool(mark.get("checked", True) or unheld) and not any(
        c not in levels.CHECKS or levels.level(c, root) == levels.BLOCK for c in unheld)


def landed(root: Path, base: str, tip: str = "HEAD") -> Coverage:
    """The coverage of ``base..tip`` by the landings this checkout recorded."""
    from iaso.boundary.landing import tidy_subject

    root = Path(root)
    rows: list[tuple[str, list[str]]] = []   # the first-parent line, newest first
    for line in (_git(root, "rev-list", "--first-parent", "--parents", f"{base}..{tip}")
                 or "").splitlines():
        sha, *parents = line.split()
        rows.append((sha, parents))
    resolved_base = (_git(root, "rev-parse", "--verify", f"{base}^{{commit}}") or "").strip()
    # the line starts at the base, or before it when the base was merged in (commits made on
    # GitHub, taken in by a merge)
    start = rows[-1][1][0] if rows and rows[-1][1] else ""
    if not start or _git(root, "merge-base", "--is-ancestor", start, resolved_base) is None:
        return Coverage(base=base)
    subjects: dict[str, str] = {}
    for line in (_git(root, "log", "--first-parent", "--format=%H%x1f%s", f"{base}..{tip}")
                 or "").splitlines():
        sha, _sep, subject = line.partition("\x1f")
        subjects[sha] = subject
    marks = markers(root)
    positions = {sha: i for i, (sha, _) in enumerate(rows)}
    positions[start] = len(rows)
    covered: set[str] = set()
    tidy_head = ""
    for i in reversed(range(len(rows))):
        sha, parents = rows[i]
        mark = marks.get(sha)
        # a landing its check did not let through is judged here
        if mark is not None and _let_through(root, mark):
            before = mark.get("before")
            if before is None:
                until = i + 1
            elif isinstance(before, str):
                # ORIG_HEAD can be stale: a merge's own check covers it against its first parent
                until = positions.get(before, i + 1)
            else:
                until = -1
            if until > i:
                covered.update(row[0] for row in rows[i:until])
                tidy_head = sha
                continue
        if len(parents) == 1 and _records_only(root, sha, subjects.get(sha, "")):
            covered.add(sha)   # iaso's own small commit: nothing a push has to judge
        elif tidy_head and len(parents) == 1 and subjects.get(sha) == tidy_subject(tidy_head):
            covered.add(sha)
        else:
            tidy_head = ""
    judged: set[str] = set()
    for sha, parents in rows:
        if sha in covered:
            continue
        if len(parents) > 1:   # an unchecked merge: itself and what it brought
            brought = _git(root, "rev-list", f"{parents[0]}..{sha}")
            if brought is None:
                return Coverage(base=base)
            judged.update(brought.split())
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
    from iaso.merge import GitError

    def git(*args: str) -> str:
        result = _git(root, *args)
        if result is None:
            raise GitError(f"git {' '.join(args)} failed")
        return result

    paths: set[str] = set()
    for sha in coverage.unchecked:
        paths |= _paths(git("diff", "--relative", "--name-only", "-z", f"{sha}^1", sha))
    paths |= _paths(git("diff", "--relative", "--name-only", "-z", "HEAD"))
    paths |= _paths(git("ls-files", "--others", "--exclude-standard", "-z"))
    messages: list[tuple[str, str]] = []
    for chunk in git("log", "--format=%H%x1f%B%x00", f"{coverage.base}..HEAD").split("\0"):
        sha, _sep, message = chunk.strip("\n").partition("\x1f")
        if sha in coverage.judged and message.strip():
            messages.append((sha, message))
    return sorted(paths), messages
