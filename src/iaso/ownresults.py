"""In a work copy iaso itself commits what it concluded (the owner, 2026-12-28): the judge's
approvals and rejections, its readings of a test change, and the evaluator's verdicts. In main's
checkout ``log.commit_written`` commits what a step wrote; here an agent works on the branch, so
what goes in rests on proof instead: the receipt ``log.append`` or ``record_verdict`` left in the
owner store when iaso wrote the entry. Nobody hands a name or a file in, and a file that is not
word for word what has a receipt stays where it is. A script made on purpose could still write a
false entry with its receipt: no check reads what a script does (SR-537)."""

from __future__ import annotations

import os
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

# Never an entry in the owner's name, nor an undo. A rejection "by" an answer is the judge
# taking back its own reading after one; "by" the owner's words it is their own no.
KINDS = ("approval", "rejection", "test-change-verdict", "proof-verified", "proof-not-verified",
         "proof-unchecked")
JUDGES = {"approval": ("auto-model", "auto-judge"), "rejection": ("owner-answer",)}
TRIES = 20          # another git command holds the index, or the branch moved meanwhile
# a git command iaso was started from may have set these for its own checkout
_GIT_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_PREFIX")


def is_own(kind: str, payload: Mapping[str, Any]) -> bool:
    return kind in KINDS and (kind not in JUDGES or payload.get("by") in JUDGES[kind])


def by_worker(root: Path | str, kind: str, payload: Mapping[str, Any]) -> bool:
    """iaso's own conclusion, written by its worker (which holds the session's token)."""
    from iaso.log import worker_token_problem

    return is_own(kind, payload) and not kind.startswith("proof-") \
        and worker_token_problem(root, None, "auto-model") is None


def _git(root: Path, *args: str, data: bytes | None = None, index: Path | None = None) -> str:
    from iaso import gitrun  # not at the top: a hook that has nothing to save stays fast

    env = {k: v for k, v in os.environ.items() if k not in _GIT_ENV}
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    done = gitrun.run(["git", *args], cwd=root, env=env, input=data, capture_output=True,
                      timeout=60)
    if done.returncode:
        raise RuntimeError(f"git {args[0]}: {done.stderr.decode('utf-8', 'replace').strip()[:200]}")
    return done.stdout.decode("utf-8", "replace")


def _work_copy(root: Path) -> Path | None:
    """The git folder of the work copy at ``root``; None for a main checkout."""
    try:
        said = (root / ".git").read_text(encoding="utf-8")
    except OSError:
        return None
    folder = root / said.partition("gitdir:")[2].strip()
    return folder if folder.parent.name == "worktrees" and folder.is_dir() else None


def _unsaved(root: Path) -> dict[str, bytes]:
    """The entry files here that HEAD lacks and that are, word for word, what iaso wrote."""
    from iaso import log, ownerstore
    from iaso.normalize import canonical_json
    from iaso.paths import IasoPaths

    paths = IasoPaths(root)
    here: set[str] = set()      # names only: every step's end reads them, nearly all are in HEAD
    for kind in KINDS:
        folder = paths.log_kind_dir(kind)
        if folder.is_dir():
            under = folder.relative_to(root).as_posix() + "/"
            here.update(under + name for name in os.listdir(folder))
    if not here:
        return {}
    folders = sorted({p.rpartition("/")[0] + "/" for p in here})
    held = set(_git(root, "ls-tree", "-z", "--name-only", "HEAD", "--", *folders).split("\0"))
    out = {}
    for name in sorted(here - held):
        path = root / name
        if not log.parse_name(path.name) or path.is_symlink() or not path.is_file():
            continue
        data = path.read_bytes()
        raw = log._parse_entry(data)
        if raw and raw.get("kind") == name.split("/")[-2] and isinstance(raw.get("payload"), dict) \
                and is_own(raw["kind"], raw["payload"]) and ownerstore.recorded(root, raw) \
                and data == canonical_json(raw) + b"\n":
            out[name] = data
            from iaso import signing

            if name + signing.SUFFIX in here - held and (said := signing.beside(
                    root, "/".join(name.split("/")[-2:]))):
                out[name + signing.SUFFIX] = said
    return out


def only_added(root: Path | str, commit: str) -> bool:
    """HEAD is ``commit``, or it with nothing but entries of these kinds added on top."""
    root = Path(root)
    from iaso.paths import IasoPaths

    folders = {IasoPaths(root).log_kind_dir(kind).relative_to(root).as_posix() for kind in KINDS}
    try:
        _git(root, "merge-base", "--is-ancestor", commit, "HEAD")
        rows = _git(root, "diff", "--name-status", "--no-renames", "-z", commit, "HEAD")
    except RuntimeError:
        return False
    parts = rows.split("\0")[:-1]
    return all(state == "A" and path.rpartition("/")[0] in folders
               for state, path in zip(parts[::2], parts[1::2], strict=True))


def save(root: Path | str) -> str:
    """Commit them on the work copy's branch; a line when something stays unsaved. The commit is
    made beside git's index, so what the agent staged is neither taken nor lost, and only onto
    the commit it was made from. During a merge, a rebase or another git command, and on no
    branch, nothing is done: the next step's end finds them again."""
    root = Path(root)
    folder = _work_copy(root)
    if folder is None:
        return ""
    from iaso.log import _IN_PROGRESS

    problem: Exception | None = None
    for attempt in range(TRIES):
        if attempt:
            time.sleep(0.05 * attempt)
        if any((folder / name).exists() for name in _IN_PROGRESS if name != "index.lock") \
                or not (folder / "HEAD").read_text(encoding="utf-8").startswith("ref: "):
            return ""
        try:
            found = _unsaved(root)
            if found:
                _commit(root, folder, found)
            return ""
        except (OSError, RuntimeError) as exc:
            problem = exc
    return f"iaso: its own results in {root} stay unsaved for now: {problem}"


def _commit(root: Path, folder: Path, found: Mapping[str, bytes]) -> None:
    import tempfile

    from iaso.log import RECORDS_SUBJECT

    branch = _git(root, "symbolic-ref", "HEAD").strip()
    head = _git(root, "rev-parse", "HEAD").strip()
    # git's own copy of the bytes just checked: a file changed since changes nothing
    rows = [f"{'100755' if (root / name).stat().st_mode & 0o100 else '100644'},"
            f"{_git(root, 'hash-object', '-w', '--stdin', data=data).strip()},{name}"
            for name, data in found.items()]
    add = ["update-index", "--add", *(part for row in rows for part in ("--cacheinfo", row))]
    with tempfile.TemporaryDirectory(prefix="iaso-", dir=folder) as scratch:
        index = Path(scratch) / "index"
        _git(root, "read-tree", head, index=index)
        _git(root, *add, index=index)
        tree = _git(root, "write-tree", index=index).strip()
        commit = _git(root, "commit-tree", tree, "-p", head, "-m", RECORDS_SUBJECT).strip()
    # first the index: with the entries only in HEAD, the agent's next commit would remove them
    _git(root, *add)
    _git(root, "update-ref", "-m", f"commit: {RECORDS_SUBJECT}", branch, commit, head)
