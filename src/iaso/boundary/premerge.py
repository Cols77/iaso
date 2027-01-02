"""The merge-time safety net: git's ``pre-merge-commit``, ``prepare-commit-msg`` and
``post-merge`` hooks (sp6 10, R17; SR-077).

R17 (owner, 2026-10-07): a CHEAP merge-time check, WITHOUT running the test suite; the
single full suite runs at push (the pre-push hook). Never run the suite twice.

What holds (SR-260, DEC-252, DEC-255 to DEC-257), first of 1, 5, 4: integrity (exit 1:
unstaged or unreadable record files, a settled-once conflict, colliding ids, new stale links,
new links to untested files, validate errors, a broken log); what the report's
``verification_holds`` holds on, read from the recorded evidence (SR-254: a failing or
regressed acceptance test, one with no passing run on the current code, a full run pending,
unreadable evidence), so both forms exit alike (EX-10), and for a merge into the default branch a
delivered requirement (an incoming SR trailer) whose proof is not shown working or not
confirmed by the owner (exit 5); an open intent conflict, a contradiction the judge is sure
of, or a question waiting for the owner on a required record (exit 4). Records waiting on a
judge, paths no trailer declares and a claims policy the check cannot read are listed, never
held.

The guarantee: no commit that records another line's work is made (or, for a fast-forward
of the default branch, stays) while what it records carries one of those. Its entry points,
all through ``check``:

- ``git merge`` (and ``git pull``) committing on its own: the ``pre-merge-commit`` hook.
- ``git commit`` or ``git merge --continue`` finishing a merge (after a text conflict or
  ``--no-commit``), and every commit of a rebase, cherry-pick or revert: the
  ``prepare-commit-msg`` hook, the one hook git runs for each of them (a rebase runs neither
  pre-commit nor commit-msg). Its shell lines exit at once outside such an operation, so
  ordinary commits pay no Python start; under ``git merge`` they leave the check to the
  pre-merge-commit hook when that one is iaso's.
- Under a rebase, a cherry-pick or a revert the record merge driver exits 1 on an intent
  conflict, so git stops on the record (``driver.main``); the commit that continues it is
  checked here.
- A merge into the default branch that git would FAST-FORWARD (no merge commit, so no
  pre-merge-commit hook): ``ff_hold`` (the one choke point, installed with the hooks) sets
  ``branch.<default>.mergeoptions`` to ``--no-ff``, so a plain ``git merge`` or ``git pull``
  into the default branch records a merge commit and meets the check above; and the
  ``post-merge`` hook, the one hook git runs after a fast-forward (``--ff-only``,
  ``pull.ff=only``), runs the same check over what came in and, when it holds, puts the
  default branch back where it was (``git reset --keep ORIG_HEAD``): nothing held stays
  recorded (``run_post_merge``).

The check judges what git will record: it reads the work tree, so it first holds when a
file under ``.iaso/`` differs from the index being committed (``git status``, which reads
the ``GIT_INDEX_FILE`` git points at that index inside the hook), and when a record file
cannot be read (a text merge left in it). A merge is checked in full (``HEAD`` against the
incoming commits); a rebase, cherry-pick or revert step only for open intent conflicts (its
own requirements are its branch's business until that branch merges).

No test run (a failing test is read from the recorded evidence), no judgment backend call
(cards show a judgment only when one is already logged: ``conflict_rows(hook=True)``), no
log-integrity diff: a few git calls and the record index. Its one write: an intent conflict
the owner already answered before work began is settled with that answer (R17, ``check``).
A non-zero exit refuses the commit; the operation stays in progress until it is settled, then the
owner says
"finish the merge" (or "continue the rebase").

``iaso hooks install`` and ``iaso init`` install both hooks by default (R17); ``iaso
merge-check --install-pre-merge-commit`` and ``--uninstall-pre-merge-commit`` install and
remove both, like the pre-push hook: the shared hooks directory, a marker line, a foreign
hook left untouched (its ``hook_line`` in ``--json``). ``git merge --no-verify`` bypasses the
pre-merge-commit hook; git has no such switch for prepare-commit-msg, so ``git -c
iaso.mergeHold=false commit`` (or ``... rebase --continue``) bypasses that one.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from iaso import launcher
from iaso.boundary.prepush import ForeignHookError
from iaso.paths import state_dir
from iaso.present import owner_text

HOOK = "pre-merge-commit"
HOOK_MARKER = "# iaso pre-merge-commit hook"
COMMIT_HOOK = "prepare-commit-msg"
COMMIT_HOOK_MARKER = "# iaso prepare-commit-msg hook"
POST_HOOK = "post-merge"
POST_HOOK_MARKER = "# iaso post-merge hook"
LAND_HOOK = "post-commit"          # a merge finished by `git commit` fires no post-merge (SR-296)
LAND_HOOK_MARKER = "# iaso post-commit hook"
PRE_COMMIT = "pre-commit"          # SR-539: every commit, no switch
PRE_COMMIT_MARKER = "# iaso pre-commit hook"
MARKERS = {HOOK: HOOK_MARKER, COMMIT_HOOK: COMMIT_HOOK_MARKER, POST_HOOK: POST_HOOK_MARKER,
           LAND_HOOK: LAND_HOOK_MARKER, PRE_COMMIT: PRE_COMMIT_MARKER}
HOLD_KEY = "iaso.mergeHold"
NL = "\n"
NO_FF = "--no-ff"
NO_FF_KEY = "iaso.noFastForward"   # set when iaso added --no-ff (so uninstall removes it)
JUDGE_S = 60  # the longest all rewording judgments of one check may take
HELD_MOVE = "iaso held"   # the reflog name of the reset that undoes a held fast-forward
SURE = 0.9    # below this the judge's "unchanged" does not drop a proof
CAP = 10


def _git(root: Path, *args: str, check: bool = False,
         env: Mapping[str, str] | None = None) -> str | None:
    from iaso import gitrun, timebox

    try:
        # under a hook's time limit (``timebox.until``) no git call outlasts the time left
        out = gitrun.run(["git", *args], cwd=root, capture_output=True, text=True, env=env,
                         encoding="utf-8", errors="replace", timeout=timebox.cap(60))
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        if check:
            raise subprocess.CalledProcessError(out.returncode, ["git", *args], out.stdout,
                                                out.stderr)
        return None
    return out.stdout


def hook_path(root: Path, hook: str = HOOK) -> Path:
    out = (_git(Path(root), "rev-parse", "--git-path", f"hooks/{hook}", check=True,
                env=launcher.repo_hooks_env()) or "")
    path = Path(out.strip())
    return path if path.is_absolute() else Path(root) / path


def commit_hook_path(root: Path) -> Path:
    return hook_path(root, COMMIT_HOOK)


def hook_line(interpreter: str, hook: str = HOOK) -> str:
    """The line an owner's own hook runs to call iaso (``--json``'s ``hook_line``)."""
    return f'{launcher.prefix(interpreter)} merge-check --hook {hook} || exit $?'


# report-cfaa991c: in iaso's own repository a work copy's merge is checked by the iaso of the tree
# being merged, not by the checkout that installed the hook. shortcut: only the two hooks that
# check a merge; the others keep the installed iaso, whose newer checks an older tree may lack.
_TREE_CODE = ('t=$(git rev-parse --show-toplevel 2>/dev/null)/src\n'
              '[ -f "$t/iaso/boundary/premerge.py" ] && '
              'export PYTHONPATH="$t${PYTHONPATH:+:$PYTHONPATH}"\n')
# the folder git reads as the work tree must be the checkout itself or a work copy that the
# checkout's own git folder (``$c``) lists: any folder's ``.git`` file can point there
_LISTED = ('o=$c/..\n'
           'd=$(git rev-parse --absolute-git-dir)\n'
           'if [ "$d" != "$c" ]; then\n'
           'o=$c/worktrees/${d##*/}\n'
           'g=\n'
           '{ read -r g < "$o/gitdir"; } 2>/dev/null\n'
           'case $g in /* | ?:*) o=$g ;; *) o=$o/$g ;; esac\n'
           'o=${o%/.git}\n'
           'fi\n'
           'o=$(cd "$o" && pwd -P) && '
           '[ "$o" = "$(cd "$(git rev-parse --show-toplevel)" && pwd -P)" ] && {\n')


def _tree_code() -> str:
    """``_TREE_CODE`` for the repository this iaso itself runs from, "" when it is installed: a
    project that merely holds such a file must not have its own code run by a hook."""
    import shlex

    from iaso.awareness.gitfiles import common_dir

    source = Path(__file__).resolve().parents[2]
    common = common_dir(source.parent) if source.name == "src" else None
    if common is None:
        return ""
    return _guarded(shlex.quote(common.as_posix()))


def _guarded(common: str) -> str:
    return (f"c={common}\n"
            '[ "$(git rev-parse --path-format=absolute --git-common-dir)" = "$c" ] && {\n'
            f"{_LISTED}{_TREE_CODE}}}\n}}\n")


def hook_text(interpreter: str) -> str:
    return (f"#!/bin/sh\n{HOOK_MARKER} (written by iaso; a quick check, no test run)\n"
            + _tree_code()
            + launcher.git_hook_line(interpreter, HOOK, f"merge-check --hook {HOOK}"))


def commit_hook_text(interpreter: str) -> str:
    """prepare-commit-msg: exits at once unless a merge, rebase, cherry-pick or revert is in
    progress, or when ``iaso.mergeHold`` is false; under ``git merge`` with iaso's
    pre-merge-commit hook, that hook already checked."""
    return (f"#!/bin/sh\n{COMMIT_HOOK_MARKER} (written by iaso; holds a commit that finishes "
            "a merge, rebase, cherry-pick or revert; a quick check, no test run)\n"
            'd=$(git rev-parse --absolute-git-dir 2>/dev/null) || exit 0\n'
            '[ -f "$d/MERGE_HEAD" ] || [ -f "$d/CHERRY_PICK_HEAD" ] || [ -f "$d/REVERT_HEAD" ] '
            '|| [ -d "$d/rebase-merge" ] || [ -d "$d/rebase-apply" ] || exit 0\n'
            "if env | grep -q '^GITHEAD_' && grep -qs '" + HOOK_MARKER + "' "
            f'"$(git rev-parse --git-path hooks/{HOOK})"; then exit 0; fi\n'
            + _tree_code()
            + launcher.git_hook_line(interpreter, COMMIT_HOOK,
                                     f"merge-check --hook {COMMIT_HOOK}"))


def post_hook_text(interpreter: str) -> str:
    """post-merge: git runs it after a merge it recorded, a fast-forward included. Its shell
    line exits at once for a squash; every other merge starts Python, which withdraws the
    merged branch's cards (SR-132) whatever ``iaso.mergeHold`` says."""
    return (f"#!/bin/sh{NL}{POST_HOOK_MARKER} (written by iaso; puts the default branch back "
            f"when a fast-forward brings in what the quick merge check holds; no test run){NL}"
            f'[ "$1" = 1 ] && exit 0{NL}'
            + launcher.git_hook_line(interpreter, POST_HOOK,
                                     f"merge-check --hook {POST_HOOK}"))


def land_hook_text(interpreter: str) -> str:
    """post-commit: its shell line exits at once unless the commit has two parents."""
    return (f"#!/bin/sh{NL}{LAND_HOOK_MARKER} (written by iaso; starts the landing job when a "
            f"merge finished by hand lands on the default branch){NL}"
            f'git rev-parse -q --verify HEAD^2 >/dev/null 2>&1 || exit 0{NL}'
            + launcher.git_hook_line(interpreter, LAND_HOOK, f"merge-check --hook {LAND_HOOK}"))


# Exits at once unless the commit touches a log entry that may be in the owner's name: one with a
# word of ``_OWNER_WORD``, or an escaped letter that could hide it. A changed entry starts the check
# whatever it says: iaso never changes one, and ``-G`` sees changed lines only. Git failing (no
# commit yet) starts it too. ``-a`` and ``--no-renames``: neither a "binary" attribute nor a rename
# hides an entry.
_OWNER_WORDS = ("owner", "owner-answer", "owner-words", "agent-relayed", "revocation")
# only a merge and a push look for these: the judge's approvals, and what settles a proof
_JUDGE_WORDS = ("auto-judge", "auto-model")
_OWNER_WORD = f'"({"|".join(_OWNER_WORDS)})"|' + r"\\u00[2-7]"
_DIFF = ("GIT_NO_REPLACE_OBJECTS=1 git diff-index --cached --quiet -a --no-renames --no-ext-diff "
         "--no-textconv --diff-filter=")
_NO_OWNER_ENTRY = (_DIFF + "MT HEAD -- .iaso/log 2>/dev/null && "
                   + _DIFF + f"AD -G'{_OWNER_WORD}' HEAD -- .iaso/log "
                   "2>/dev/null && exit 0")


def pre_commit_hook_text(interpreter: str) -> str:
    return (f"#!/bin/sh{NL}{PRE_COMMIT_MARKER} (written by iaso; holds a commit that adds an "
            f"owner entry the owner store lacks){NL}{_NO_OWNER_ENTRY}{NL}"
            + launcher.git_hook_line(interpreter, PRE_COMMIT, f"merge-check --hook {PRE_COMMIT}"))


_OLD_TREE_CODE = re.compile(      # as written until 2027-01-02, with its first guard or none
    r'(\[ "\$\(git rev-parse --path-format=absolute --git-common-dir\)" = (.*) \] && \{\n)?'
    + re.escape(_TREE_CODE) + r"(?(1)\}\n)")


def refresh_hook_code(root: Path) -> None:
    """Hooks written before 2027-01-02 take iaso's code, or a module of Python's, from the
    project they run in: they stop doing so."""
    folder = hook_path(root).parent
    for path in (folder / name for name in (*MARKERS, "pre-push", "commit-msg")):
        text = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
        if not text.startswith("#!/bin/sh\n# iaso "):
            continue
        new = text if _LISTED + _TREE_CODE in text else _OLD_TREE_CODE.sub(
            lambda old: _guarded(old[2]) if old[1] else _tree_code(), text)
        new = new.replace('" -m iaso ', '" -P -m iaso ')
        if new != text:
            path.write_bytes(new.encode("utf-8"))


def refresh_pre_commit_hook(root: Path) -> None:
    """A repository adopted before the commit check was always on (SR-539) gets its hook, or a
    new one in place of one that checks less. A foreign hook is left."""
    import sys

    path = hook_path(root, PRE_COMMIT)
    text = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
    adopted = (HOOK, COMMIT_HOOK, POST_HOOK, LAND_HOOK)
    if (PRE_COMMIT_MARKER in text and _NO_OWNER_ENTRY not in text) or (
            not path.exists() and any(hook_state(root, h) == "iaso" for h in adopted)):
        install_pre_commit_hook(root, sys.executable)


def run_pre_commit(core: Any) -> int:
    """``--hook pre-commit``: the owner entries the commit adds. One that another side of a
    merge finished by hand already has is that merge's to check, not added here."""
    import os

    root = Path(core.root)
    tree = (_git(root, "write-tree") or "").strip()
    if not tree:
        return 0
    first = "HEAD" if _git(root, "rev-parse", "-q", "--verify", "HEAD") else (
        _git(root, "hash-object", "-t", "tree", os.devnull) or "").strip()   # no commit yet
    from iaso import levels

    held = {} if levels.off("merge.owner-words", root) else owner_entries(
        root, first, tree, pending=False)
    for sha, _ in incoming_heads(root) if held else ():
        added = owner_entries(root, sha, tree, pending=False)
        held = {path: line for path, line in held.items() if path in added}
    said = NL.join(held.values())
    if not levels.stop("merge.owner-words", said, root, about="commit"):
        print(NL.join(levels.hints(root)), end="")
        return 0
    print(owner_text.COMMIT_HELD)
    print(said)
    return 1


def refresh_post_hook(root: Path) -> None:
    """An older post-merge hook exits before Python for a merge commit and with mergeHold
    false; drop those lines so every merge reaches the withdrawal (SR-132)."""
    path = post_hook_path(root)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return
    lines = text.split("\n")
    kept = [ln for ln in lines if "HEAD^2" not in ln and HOLD_KEY not in ln
            and not ln.startswith("o=$(git rev-parse")]
    if POST_HOOK_MARKER in text and len(kept) != len(lines):
        path.write_bytes("\n".join(kept).encode("utf-8"))


def _is_iaso(path: Path, hook: str = HOOK) -> bool:
    try:
        return MARKERS[hook] in path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise ForeignHookError(f"cannot read the existing hook {path}: {exc}") from exc


def _install(root: Path, interpreter: str, hook: str) -> Path:
    path = hook_path(Path(root), hook)
    if path.exists() and not _is_iaso(path, hook):
        raise ForeignHookError(owner_text.FOREIGN_HOOK if hook == HOOK
                               else owner_text.FOREIGN_COMMIT_HOOK)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = {HOOK: hook_text, COMMIT_HOOK: commit_hook_text,
            POST_HOOK: post_hook_text, LAND_HOOK: land_hook_text,
            PRE_COMMIT: pre_commit_hook_text}[hook](interpreter)
    path.write_bytes(text.encode("utf-8"))
    try:
        path.chmod(0o755)
    except OSError:
        pass
    return path


def install_hook(root: Path, interpreter: str) -> Path:
    """Write iaso's pre-merge-commit hook (idempotent); a foreign hook raises
    ``ForeignHookError`` and is left untouched."""
    return _install(root, interpreter, HOOK)


def install_commit_hook(root: Path, interpreter: str) -> Path:
    """Write iaso's prepare-commit-msg hook (idempotent); a foreign hook raises
    ``ForeignHookError`` and is left untouched."""
    return _install(root, interpreter, COMMIT_HOOK)


def install_post_hook(root: Path, interpreter: str) -> Path:
    """Write iaso's post-merge hook (idempotent) and make merges into the default branch
    record a merge commit (``ff_hold``); a foreign hook raises ``ForeignHookError`` and is
    left untouched (the merge option is still set)."""
    ff_hold(root)
    return _install(root, interpreter, POST_HOOK)


def install_land_hook(root: Path, interpreter: str) -> Path:
    """Write iaso's post-commit hook (idempotent); a foreign hook raises ``ForeignHookError``."""
    return _install(root, interpreter, LAND_HOOK)


def install_pre_commit_hook(root: Path, interpreter: str) -> Path:
    return _install(root, interpreter, PRE_COMMIT)


def land_hook_path(root: Path) -> Path:
    return hook_path(root, LAND_HOOK)


def post_hook_path(root: Path) -> Path:
    return hook_path(root, POST_HOOK)


def default_branch_of(root: Path) -> str:
    """``merge.default_base`` (``main``) read from ``.iaso/config.yaml`` without a core."""
    from types import SimpleNamespace

    from iaso.boundary.cli import merge_settings

    try:
        return str(merge_settings(SimpleNamespace(root=Path(root), config=None))
                   ["default_base"])
    except Exception:  # noqa: BLE001 - a broken config keeps the default
        return "main"


def _ff_key(root: Path) -> str:
    return f"branch.{default_branch_of(root)}.mergeoptions"


def ff_hold(root: Path, *, dry_run: bool = False) -> bool:
    """The choke point that keeps every merge into the default branch checkable (R17): a
    fast-forward records no merge commit, so git runs no pre-merge-commit hook for it.
    ``branch.<default>.mergeoptions`` gains ``--no-ff`` (``git merge`` and ``git pull`` into
    the default branch then record a merge commit, which the quick check holds), unless the
    owner set a fast-forward option there themselves (``--ff``, ``--ff-only``): the
    post-merge hook still checks those. Idempotent; returns whether it changed the config."""
    root = Path(root)
    key = _ff_key(root)
    current = (_git(root, "config", "--get", key) or "").strip()
    words = current.split()
    if NO_FF in words or "--ff" in words or "--ff-only" in words:
        return False
    if dry_run:
        return True
    _git(root, "config", key, " ".join([*words, NO_FF]), check=True)
    _git(root, "config", "--bool", NO_FF_KEY, "true", check=True)
    return True


def ff_hold_state(root: Path) -> bool:
    words = (_git(Path(root), "config", "--get", _ff_key(Path(root))) or "").split()
    return NO_FF in words


def _no_ff_marks(root: Path) -> list[str]:
    """The config keys saying iaso added ``--no-ff``: ``NO_FF_KEY``, and the same key under the
    name iaso had when an older install wrote it (``ff_hold`` never writes it again)."""
    found = _git(root, "config", "--bool", "--get-regexp", r"^[a-z]+\.nofastforward$") or ""
    return [line.split()[0] for line in found.splitlines() if line.endswith(" true")]


def ff_release(root: Path, *, dry_run: bool = False) -> bool:
    """Remove the ``--no-ff`` iaso added (``_no_ff_marks``); an owner's own option
    stays. Returns whether it changed the config."""
    root = Path(root)
    marks = _no_ff_marks(root)
    if not marks:
        return False
    key = _ff_key(root)
    words = [w for w in (_git(root, "config", "--get", key) or "").split() if w != NO_FF]
    if dry_run:
        return True
    if words:
        _git(root, "config", key, " ".join(words))
    else:
        _git(root, "config", "--unset", key)
    for mark in marks:
        _git(root, "config", "--unset", mark)
    return True


def uninstall_hook(root: Path, hook: str = HOOK) -> bool:
    """Remove iaso's hook; False (and left) when it is foreign or absent."""
    path = hook_path(Path(root), hook)
    if not path.exists() or not _is_iaso(path, hook):
        return False
    path.unlink()
    return True


def hook_state(root: Path, hook: str = HOOK) -> str:
    """``iaso`` | ``non-iaso`` | ``not installed``."""
    try:
        path = hook_path(Path(root), hook)
    except (OSError, subprocess.CalledProcessError):
        return "not installed"
    if not path.exists():
        return "not installed"
    try:
        return "iaso" if _is_iaso(path, hook) else "non-iaso"
    except ForeignHookError:
        return "non-iaso"


def disabled_hooks(root: Path) -> list[str]:
    """report-8d97b508: the merge check's hooks that were installed here and that git no longer
    runs: deleted, renamed, not executable, or left behind by a changed ``core.hooksPath``. The
    ``--no-ff`` mark or any merge hook of iaso's still there tells they were installed: an
    install brings them together and every uninstall takes them all away (not so pre-commit and
    pre-push, which are no sign). A hook of the owner's own is not named.
    shortcut: a hook edited in place is not seen; the push still judges what it let through."""
    root = Path(root)
    if not _no_ff_marks(root) and not any(
            hook_state(root, hook) == "iaso" for hook in (HOOK, COMMIT_HOOK, POST_HOOK, LAND_HOOK)):
        return []
    return [hook for hook in (HOOK, COMMIT_HOOK) if not os.access(hook_path(root, hook), os.X_OK)]


def disabled_line(root: Path) -> list[str]:
    """The line status, the push and the landing say about ``disabled_hooks``."""
    gone = disabled_hooks(root)
    return [owner_text.MERGE_HOOKS_GONE.format(hooks=", ".join(gone))] if gone else []


# --------------------------------------------------------------------------- the check


@dataclass(frozen=True)
class PremergeReport:
    """The quick merge check (R17): what holds the merge, no test run."""

    merging: str = ""
    into: str = ""
    touched: tuple[str, ...] = ()
    unconfirmed: tuple[Mapping[str, Any], ...] = ()      # {id, title, state}: listed only
    undeclared: tuple[Mapping[str, Any], ...] = ()       # {commit, path, claims}: listed only
    claims_errors: tuple[str, ...] = ()  # the claims check could not read a range: listed
    questions: tuple[Mapping[str, Any], ...] = ()  # SR-260 EX-30 {key, records, titles} (4)
    failing_tests: tuple[Mapping[str, Any], ...] = ()  # {id, title, test, state} (exit 5)
    verify_lines: tuple[str, ...] = ()  # SR-254: pending, unavailable, regressions (exit 5)
    proofs: tuple[Mapping[str, Any], ...] = ()  # DEC-256 {id, title, why}, into default (5)
    unapproved_sets: tuple[Mapping[str, Any], ...] = ()  # SR-516 {set, title, waiting} (4)
    intent_conflicts: tuple[Mapping[str, Any], ...] = ()  # {ic, record, title, card}
    collisions: tuple[Mapping[str, Any], ...] = ()       # {id, line}
    unstaged: tuple[str, ...] = ()       # .iaso/ paths that differ from the index committed
    now_staged: bool = False             # iaso staged them: the next commit takes them in
    outside: tuple[str, ...] = ()        # .iaso/ edits the merge does not touch
    unreadable: tuple[Mapping[str, Any], ...] = ()       # {path, line}
    settled: tuple[str, ...] = ()        # R17: conflicts the owner's earlier answer settled
    stale_links: tuple[str, ...] = ()    # SR-166: links the merge leaves stale
    untested_links: tuple[str, ...] = ()  # SR-166: links the merge adds to files no test covers
    validate_errors: tuple[str, ...] = ()  # SR-306: every validate error of the result
    untraced: tuple[str, ...] = ()       # SR-200 EX-13: source no requirement owns (holds, 1)
    owner_holds: tuple[str, ...] = ()    # SR-539: not the owner's word (holds)
    let_through: tuple[str, ...] = ()    # what the checks that only warn here let pass: listed
    soft: tuple[str, ...] = ()           # ... and those checks: it passes, but is not green
    unheld: tuple[str, ...] = ()  # those checks, and the ones switched off: none could hold it
    contradictions: tuple[str, ...] = ()  # SR-165: new requirements against live ones
    contradiction_notes: tuple[str, ...] = ()  # unsure verdicts: shown, never held on
    judge_note: str = ""                 # set when the contradiction check could not judge
    into_default: bool = True    # DEC-271: tests, questions and proofs hold only into it
    operation: str = "merge"     # merge | fast-forward | rebase | cherry-pick | revert
    moved: str = ""              # the branch merged, when it has commits this merge began before
    skipped: str | None = None
    exit: int = 0
    lines: tuple[str, ...] = field(default_factory=tuple)


def _collisions(core: Any) -> list[dict[str, Any]]:
    try:
        from iaso import ids

        found = ids.collisions(core, None)
        return [{"id": c.id, "paths": list(c.paths)} for c in found]
    except Exception:  # noqa: BLE001 - this build has no allocator: the store's duplicates
        pass
    rows = []
    for problem in core.store.problems() if hasattr(core, "store") else ():
        if problem.startswith("duplicate id "):
            rows.append({"id": problem.split()[2].rstrip(":"), "paths": []})
    return rows


def incoming_heads(root: Path) -> list[tuple[str, str]]:
    """``[(sha, name)]`` of the commits being merged. Inside the hook git has not written
    ``MERGE_HEAD`` yet: it names each incoming head in a ``GITHEAD_<sha>`` variable. Run by
    hand in the middle of a merge, ``MERGE_HEAD`` holds them."""
    import os
    import re

    heads = [(key[len("GITHEAD_"):].lower(), value) for key, value in os.environ.items()
             if re.fullmatch(r"GITHEAD_[0-9a-fA-F]{40,64}", key)]
    if heads:
        return sorted(heads)
    from iaso.mergedriver.driver import labels_of

    path = (_git(Path(root), "rev-parse", "--git-path", "MERGE_HEAD") or "").strip()
    if not path:
        return []
    target = Path(path) if Path(path).is_absolute() else Path(root) / path
    try:
        shas = target.read_text(encoding="utf-8").split()
    except OSError:
        return []
    theirs = labels_of(Path(root), [])[1]
    return [(sha, theirs if i == 0 else sha[:12]) for i, sha in enumerate(shas)]


def _moved_on(root: Path, heads: Sequence[tuple[str, str]]) -> str:
    """The branch being merged, when it has newer commits than the open merge took in; "" when
    it has none, or when git does not say for sure which branch that is."""
    import re

    path = root / (_git(root, "rev-parse", "--git-path", "MERGE_MSG") or "").strip()
    text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    said = re.match(r"Merge (?:remote-tracking )?branch '([^']+)'", text)
    for sha, _ in heads:
        rows = (_git(root, "for-each-ref", "--contains", sha,
                     "--format=%(refname:short) %(objectname)", "refs/heads") or "").splitlines()
        tips = dict(row.split(" ") for row in rows)
        name = said[1] if said else next(iter(tips)) if len(tips) == 1 else ""
        if tips.get(name, sha) != sha:
            return name
    return ""


def held_work(root: Path) -> tuple[list[str], list[tuple[str, str]]]:
    """``(paths, (commit, message))`` of the work the quick check holds on this branch: the
    merge in progress, else the fast-forward ``run_post_merge`` just undid (git's last move
    of HEAD, records commits aside, carries ``HELD_MOVE``; the owner's own reset does not).
    Empty when nothing is held (DEC-519)."""
    shas = [sha for sha, _ in incoming_heads(root)]
    if not shas:
        undone = (_git(root, "rev-parse", "-q", "--verify", "ORIG_HEAD") or "").strip()
        # DEC-634: iaso commits its records on top of any command, the undo included
        from iaso.log import RECORDS_SUBJECT

        moves = (_git(root, "log", "-g", "-20", "--format=%H %gs", "HEAD") or "").splitlines()
        at, _sep, moved = next((m for m in moves if not m.endswith(f"commit: {RECORDS_SUBJECT}")),
                               "").partition(" ")
        if undone and moved.startswith(f"{HELD_MOVE}:") \
                and _git(root, "merge-base", "--is-ancestor", at, undone) is not None:
            shas = [undone]
    paths: list[str] = []
    messages: list[tuple[str, str]] = []
    for sha in shas:
        paths += (_git(root, "diff", "--name-only", "-z", f"HEAD...{sha}") or "").split("\0")
        for entry in (_git(root, "log", "--format=%H%x1f%B%x00", f"HEAD..{sha}") or "").split("\0"):
            commit, _sep, message = entry.strip("\n").partition("\x1f")
            if message.strip():
                messages.append((commit, message))
    return sorted({p for p in paths if p}), messages


def unstaged_iaso(root: Path) -> list[str]:
    """The ``.iaso/`` paths whose work-tree content is not what git will record: changed
    or untracked against the index (inside a commit hook, ``GIT_INDEX_FILE`` names the index
    being committed, which ``git status`` reads). Ignored files (cache, session) are not
    listed. One git call, taking no lock."""
    out = _git(Path(root), "--no-optional-locks", "status", "--porcelain=v1", "-z",
               "--untracked-files=all", "--", state_dir(Path(root)).name) or ""
    items = out.split("\0")
    found: list[str] = []
    i = 0
    while i < len(items):
        item = items[i]
        i += 1
        if len(item) < 4:
            continue
        x, y, path = item[0], item[1], item[3:]
        if x in "RC":
            i += 1  # a rename or copy names its source next
        # an untracked log entry is the landing job's to commit, never a hold (SR-329): the
        # check's own judge calls write some while it runs
        if y != " " and not (x == "?" and path.startswith(".iaso/log/")):
            found.append(path)
    return sorted(set(found))


def _unreadable(core: Any) -> list[dict[str, Any]]:
    """Record files the index cannot read (a text merge left in them): the check cannot
    judge what they carry, so they hold."""
    from iaso.validate import _text_merged

    rows = []
    for problem in core.store.problems() if hasattr(core, "store") else ():
        if problem.startswith("duplicate id "):
            continue
        path = problem.split(":", 1)[0]
        rows.append({"path": path, "line": "  " + (_text_merged(core, path) or problem)})
    return rows


def check(core: Any, operation: str | None = None, *, hook: str | None = None,
          fast_forward: tuple[str, str, str] | None = None) -> PremergeReport:
    """The quick check of the merge, rebase, cherry-pick or revert in progress
    (``GITHEAD_*`` in the pre-merge-commit hook, else ``MERGE_HEAD`` and git's state
    files).

    R17: an intent conflict the owner already answered before work began (a confirmed
    early decision between exactly these two versions) is settled by that answer first
    (``answer.apply_settled``: the chosen version, its log entry, both staged), never
    asked again. git wrote the commit's tree before its hook ran, so the commit is held
    once; the owner's "finish the merge" records the settled version (no new question).
    ``hook`` names the git hook running the check (for the report only).

    ``fast_forward`` ``(before, after, name)``: git already moved the default branch from
    ``before`` to ``after`` (``name``'s work) without a merge commit (the post-merge hook):
    the same check of ``before..after``, nothing settled or staged (``run_post_merge``
    undoes the move when it holds)."""
    from dataclasses import replace

    from iaso.let_through import soften
    from iaso.mergedriver.conflicts import conflict_rows
    from iaso.mergedriver.driver import git_operation, labels_of

    root = Path(core.root)
    if fast_forward is not None:
        before, after, name = fast_forward
        return _merge_check(core, before, [(after, name)], operation="fast-forward")
    operation = operation or git_operation(root)
    if operation is None:
        return PremergeReport(skipped="no merge in progress")
    settled = tuple(_apply_settled(core))
    unstaged = tuple(unstaged_iaso(root))
    unreadable = tuple(_unreadable(core))
    if operation != "merge":
        conflicts = conflict_rows(core, hook=True)
        # git wrote this commit's tree before its hook ran: hold it once, so the commit
        # that finishes it records the settled version
        report = soften(PremergeReport(
            into=labels_of(root, [])[0], operation=operation,
            intent_conflicts=tuple(conflicts), unstaged=unstaged, unreadable=unreadable,
            settled=settled), root, {"intent_conflicts": conflicts},
            (_git(root, "rev-parse", "HEAD") or "").strip() if hook else "")
        code = 1 if (unstaged or unreadable or settled) else 4 if report.intent_conflicts else 0
        return _with_lines(replace(report, exit=code))
    heads = incoming_heads(root)
    if not heads:
        return PremergeReport(skipped="no merge in progress")
    return _merge_check(core, "HEAD", heads, unstaged=unstaged, unreadable=unreadable,
                        settled=settled, hook=hook)


def _record_file(path: str) -> bool:
    """True for a record's own file, in the folders the merge driver treats as records."""
    from iaso.mergedriver.driver import RECORD_DIRS

    return path.endswith(".md") and path.startswith(tuple(f".iaso/{d}/" for d in RECORD_DIRS))


def _merge_check(core: Any, base: str, heads: Sequence[tuple[str, str]],
                 **how: Any) -> PremergeReport:
    """``_checked``, with the levels the owner picked for the loops of the branch merged."""
    from iaso import levels

    with levels.merging(", ".join(name for _, name in heads)):
        return _checked(core, base, heads, **how)


def _checked(core: Any, base: str, heads: Sequence[tuple[str, str]], *,
             operation: str = "merge", unstaged: tuple[str, ...] = (),
             unreadable: tuple[Mapping[str, Any], ...] | None = None,
             settled: tuple[str, ...] = (), hook: str | None = None) -> PremergeReport:
    """The check of ``heads`` merging into ``base``: ``HEAD`` and the staged result while a
    merge is in progress; for a fast-forward, the commit it left against the one before."""
    from dataclasses import replace

    from iaso import levels
    from iaso.claims import claims_check, load_policy
    from iaso.let_through import HOLDS, other_lines, soften
    from iaso.merge import required_records, touched_requirements
    from iaso.mergedriver.conflicts import conflict_rows
    from iaso.mergedriver.driver import labels_of

    root = Path(core.root)
    if unreadable is None:
        unreadable = tuple(_unreadable(core))
    ours = labels_of(root, [])[0]
    theirs = ", ".join(name for _, name in heads)
    if operation == "fast-forward":
        changed = _git(root, "diff", "--name-only", "-z", base, heads[0][0]) or ""
    else:
        changed = _git(root, "diff", "--cached", "--name-only", "-z", base) or ""
    paths = sorted({p for p in changed.split("\0") if p})
    # edits in the checkout that are no part of the merge: in the default branch a record file
    # among them holds, each writer committing its own since DEC-634's first step (3e3b2a928).
    # Log entries, proofs, studies and config never hold (SR-260). What holds nothing is listed
    # in the full report only (SR-374 EX-6)
    outside = tuple(p for p in unstaged if p not in paths)
    unstaged = tuple(p for p in unstaged if p in paths)
    # git wrote this commit's tree before its hook ran, so staging them still holds it once
    now_staged = bool(hook and unstaged and not unreadable
                      and levels.level("merge.uncommitted", root) != levels.BLOCK
                      and _git(root, "add", "--sparse", "--", *unstaged) is not None)
    # (commit, message) pairs: an incoming commit's trailers are read through any renumber
    messages: list[tuple[str, str]] = []
    for sha, _ in heads:
        log = _git(root, "log", "--format=%H%x1f%B%x00", f"{base}..{sha}") or ""
        for entry in log.split("\0"):
            commit, _sep, message = entry.strip("\n").partition("\x1f")
            if message.strip():
                messages.append((commit, message))

    touched = touched_requirements(core, paths, messages)
    required = required_records(core, touched)
    statuses = core.status(required)
    index = core.index()
    from iaso.awareness.answer import waiting_on_conflict

    # an early decision whose record carries an open conflict is asked once, by that
    # conflict's card (its answer answers the decision too)
    unconfirmed = [{"id": i, "title": index[i].title, "state": statuses[i].confirmation}
                   for i in required if statuses[i].confirmation != "confirmed"
                   and not waiting_on_conflict(index, i)]

    undeclared: list[dict[str, Any]] = []
    claims_errors: list[str] = []
    for sha, _ in heads:
        try:
            result = claims_check(root, f"{base}..{sha}")
            for item in result.get("undeclared") or []:
                undeclared.append({"commit": str(item.get("commit")), "path": item.get("path"),
                                   "claims": list(item.get("claims") or [])})
            if load_policy(root).require_trailer:
                for unclaimed in result.get("unclaimed_commits") or []:
                    undeclared.append({"commit": str(unclaimed), "path": None, "claims": []})
            claims_errors += [f"  claims.yaml: {p}" for p in result.get("problems") or ()
                              if f"  claims.yaml: {p}" not in claims_errors]
        except Exception as exc:  # noqa: BLE001 - listed like the report's (gates.claims_gate)
            claims_errors.append(f"  the claims check could not read {base}..{sha}: {exc}")

    conflicts = conflict_rows(core, hook=True)
    collisions = _collisions(core)
    main = ours == default_branch_of(root)   # DEC-271: tests, questions, proofs hold main only
    stale_links, untested_links = _link_problems(core, base, paths, index)
    from iaso import unread
    from iaso.validate import validate

    findings = validate(core)   # one pass, shared by both checks (it re-reads the log chain)
    validate_errors = _errors(core, base, findings) + [
        f"  {line}" for line in unread.added(core, base, paths)]
    contradictions, contradiction_notes, judge_note = _contradictions(core, base, paths, index,
                                                                      findings)
    questions = open_questions_on(core, required)
    from iaso.boundary.report import verification_holds
    from iaso.merge import _verification

    # the report's own reading of the evidence, so both forms hold alike (EX-10); no test run
    # what git records at this hook is the index, whatever else the checkout holds
    verification = _verification(core, touched, paths, base, index_is_change=True)
    failing_tests = failing_tests_of(core, verification)
    untraced = _untraced(core, base, paths, [sha for sha, _ in heads], main) \
        if operation in ("merge", "fast-forward") else []
    proofs = delivered_proofs(core, messages, base=base, paths=paths) if main else []
    from iaso.boundary.report import _unapproved_sets

    sets = _unapproved_sets(core, base, paths) if main else []   # SR-516
    # report-4901add3: a hidden-regression flag is never a question; it holds as a failing
    # test (``failing_tests_of``) with the work the judge cascade left
    # a settled conflict holds once: git wrote this commit's tree before its hook ran, so
    # the commit that finishes it ("finish the merge") records the settled version
    tip = heads[0][0] if operation == "fast-forward" else (_git(root, "write-tree") or "").strip()
    owner = owner_holds(root, base, tip) if tip else []
    verify_lines = tuple(verification_lines(verification, theirs))
    report = PremergeReport(merging=theirs, into=ours, touched=tuple(touched),
                            unconfirmed=tuple(unconfirmed), undeclared=tuple(undeclared),
                            claims_errors=tuple(claims_errors), questions=tuple(questions),
                            failing_tests=tuple(failing_tests), proofs=tuple(proofs),
                            unapproved_sets=tuple(sets),
                            verify_lines=verify_lines,
                            intent_conflicts=tuple(conflicts), collisions=tuple(collisions),
                            unstaged=unstaged, now_staged=now_staged, outside=outside,
                            unreadable=unreadable,
                            settled=settled, stale_links=tuple(stale_links),
                            untested_links=tuple(untested_links),
                            validate_errors=tuple(validate_errors), untraced=tuple(untraced),
                            owner_holds=tuple(owner),
                            let_through=(*host_lines(root, base, tip or "HEAD"),
                                         *other_lines(core, paths),
                                         *_unapproved_lines(core, base, paths, index)),
                            contradictions=tuple(contradictions),
                            contradiction_notes=tuple(contradiction_notes),
                            judge_note=judge_note, into_default=main,
                            operation=operation)
    untested = verification_holds(verification) and [
        *failing_tests, *verify_lines, *([] if failing_tests or verify_lines else [
            "no evidence of a full run"])]
    left = [p for p in outside if _record_file(p)]
    report = soften(report, root, {
        "owner_holds": owner, "stale_links": stale_links, "untested_links": untested_links,
        "validate_errors": validate_errors, "untraced": untraced,
        "intent_conflicts": conflicts, "contradictions": contradictions,
        # DEC-271: these hold only a merge into the default branch
        **({"outside": left, "failing_tests": untested, "verify_lines": untested and [""],
            "proofs": proofs, "questions": questions, "unapproved_sets": sets} if main else {})},
        " ".join(sha for sha, _ in heads) if hook or operation == "fast-forward" else "")
    if not report.validate_errors:      # SR-706 EX-9: a damaged log holds at every level
        report = replace(report, validate_errors=tuple(
            row for row in validate_errors if row.startswith("  [log]")))
    held = bool(collisions or unstaged or unreadable or settled or report.owner_holds
                or report.stale_links or report.untested_links or report.validate_errors
                or report.untraced or (main and any(map(_record_file, report.outside))))
    untested = untested and "merge.tests" not in report.soft
    code = 1 if held else 5 if main and (untested or report.proofs) else \
        4 if (report.intent_conflicts or report.contradictions
              or (main and (report.questions or report.unapproved_sets))) else 0
    unheld = {*report.soft, *(c for c in HOLDS.values() if levels.off(c, root))}
    moved = _moved_on(root, heads) if code and operation == "merge" else ""
    return _with_lines(replace(report, exit=code, unheld=tuple(sorted(unheld)), moved=moved))


OWNER_AGAIN = {"config": "makes the setting again in their own terminal",
               "waiver": "waives it again in their own terminal"}
PUT_BACK = "run `iaso merge-check{base} --put-back` on that branch"
OWNER_NEXT = (PUT_BACK + ": iaso sets it back to what the branch started from and keeps a copy "
              "aside; if it was the owner's, the owner {again}; another developer's counts once "
              "it is on the default branch of the shared remote: at a push the one pushed to, at "
              "a commit or a merge origin as last fetched (a fork left behind: update the fork "
              "first)")


JUDGE_NEXT = ("  approval entry {path} says iaso's judge gave it on the owner's answers, and "
              "nothing here shows it did; other machines would count it once it is on the shared "
              "default branch: take it out with `git restore --source={base} --staged --worktree "
              "--ignore-skip-worktree-bits -- {path}` on that branch and commit; the judge gives "
              "it again if it was its own")


NO_ORIGIN = "has no proof of origin"
PROOF_NEXT = ("  the {what} on {record} (entry {path}) " + NO_ORIGIN + ": this machine has no "
              "receipt of it and the shared default branch does not hold it. It may be real, from "
              "another machine, or from before iaso kept receipts. Take it out with `git restore "
              "--source={base} --staged --worktree --ignore-skip-worktree-bits -- {path}` on that "
              "branch and commit; then {again}")
SIGNED_BY = (". A computer with the key {signer} signed it, and that key is not on this "
             "machine's list or does not fit the entry. Only where `iaso computers`, run on the "
             "owner's other computer, shows that same key: they can register it here in their "
             "own terminal")
_ASK = "the owner is asked once more: iaso proof {record} --ask"
PROOF_WHAT = {
    "proof-verified": ("evaluator's yes",
                       "the evaluator checks it again: iaso evaluate proof {record}"),
    "proof-confirmed": ("owner's yes to the proof", _ASK),
    "proof-sandbox-allowed": ("owner's yes to landing it unseen", _ASK + "-sandbox")}


NOT_SAID = ("  {kind} entry {path} says it is the owner's, and {host}'s own record of that "
            "conversation does not hold the answer or message it rests on, so a program may have "
            "made it up; " + PUT_BACK + ", then ask the owner again")


NOT_YET = ("  {kind} entry {path} says it is the owner's, and rests on an answer or message of "
           "less than a minute ago that the coding agent's own record of the conversation does "
           "not show yet; nothing has to be changed: run this again in a minute")


BY_PROGRAM = ("  {kind} entry {path} says it is the owner's, and {host}'s own record of that "
              "conversation says a program sent the answer or message it rests on, such as a "
              "prompt an agent scheduled or a session started with no window; " + PUT_BACK
              + ", then ask the owner")


IN_NO_RECORD = ("  {kind} entry {path} says it is the owner's, and no coding agent on this machine "
                "has a record of the conversation it names ({host}), so a program may have made it "
                "up; iaso looked in Claude Code's folder ~/.claude and in Codex's ~/.codex. If "
                "that conversation was real and is kept in another folder, set CLAUDE_CONFIG_DIR "
                "or CODEX_HOME to that folder and merge again; otherwise " + PUT_BACK
                + ", then ask the owner again")


OWNER_GONE = ("is the owner's, and this takes it away, so an earlier word of theirs could count "
              "again; " + PUT_BACK + ", and iaso puts it back; the owner changes their mind by "
              "saying so again, not by removing it")


def _against(base: str) -> str:
    """The base ``--put-back`` is told: none for HEAD, which on the held branch is itself."""
    return "" if base == "HEAD" else f" {base[:12]}"


# an entry file this Python cannot read: another one may (how deep it reads differs by version)
_UNREAD: dict[str, Any] = {"unreadable": True}


UNCOMPARED = ("  git could not compare {base} with {tip}, so nothing shows that no entry of the "
              "owner's was forged or taken away; try again")


def _entries_at(root: Path, places: Sequence[tuple[str, str]], every: bool = False
                ) -> dict[tuple[str, str], Any]:
    """``(rev, path)`` -> the log entry there that may be the owner's (``_OWNER_WORDS``; with
    ``every``, any), {} for none, ``_UNREAD`` for one that cannot be read: one git process for
    them all."""
    import json

    from iaso import ownerstore

    names = (*_OWNER_WORDS, *_JUDGE_WORDS, *ownerstore.PROVES)
    words = [b"\\u00", *(f'"{w}"'.encode() for w in names)]      # a pattern is 10x slower
    asked = [p for p in places if "\n" not in p[1]]     # iaso names no file so: read as no entry
    done = subprocess.run(["git", "cat-file", "--batch"], cwd=root, capture_output=True,
                          check=True, input="".join(f"{r}:{p}\n" for r, p in asked).encode())
    out: dict[tuple[str, str], Any] = {}
    data, at = done.stdout, 0
    for place in asked:
        end = data.index(b"\n", at)
        head, at = data[at:end].split(b" "), end + 1
        if head[-1] == b"missing" or len(head) != 3:
            continue
        said, at = data[at:at + int(head[2])], at + int(head[2]) + 1
        try:
            entry = json.loads(said.decode("utf-8")) \
                if every or any(w in said for w in words) else None
        except (ValueError, RecursionError):
            entry = _UNREAD
        out[place] = entry if isinstance(entry, dict) else {}
    return out


def _changed_entries(root: Path, base: str, tip: str, changes: str
                     ) -> list[tuple[str, str, dict[str, Any], dict[str, Any]]]:
    """``(path, git's status, the entry at base, the entry at tip)`` of the log entry files
    changed so (git's letters); one row with no path when git could not compare them."""
    listed = _git(root, "diff-tree", "-r", "--name-status", "-z", "--no-renames",
                  f"--diff-filter={changes}", base, tip, "--", ".iaso/log")
    if listed is None:
        return [("", "", {}, _UNREAD)]      # no answer is not "no entry"
    fields = listed.split("\0")
    rows = sorted((p, s) for p, s in zip(fields[1::2], fields[::2], strict=False)
                  if p.endswith(".json"))
    found = _entries_at(root, [(rev, p) for p, s in rows for rev, none in ((base, "A"), (tip, "D"))
                               if s != none]) if rows else {}
    return [(p, s, found.get((base, p)) or {}, found.get((tip, p)) or {}) for p, s in rows]


def owner_entries(root: Path, base: str, tip: str = "HEAD", starts: Sequence[str] | None = None,
                  landed: Sequence[str] = (), copy: bool = True, pending: bool = True
                  ) -> dict[str, str]:
    """SR-539: the log entries ``base..tip`` adds or changes that claim to be the owner's word
    (``ownerstore.claims_owner``) and that neither the owner store nor the remote's default
    branch holds, and those of the owner's it takes away, whose earlier word would count again
    elsewhere: path -> the line that says so and what to do next. ``tip`` is a commit or a
    tree. ``starts``, at a push: the remote's own commits it builds on (``owner_bases``), where
    every entry counts for others already; else ``base``, where one of the owner's has proof.
    ``landed``: those whose entries need no other proof. ``copy``: this clone's copy of the
    remote's default branch vouches too; not at a push, which asks the remote. An old one with
    no proof is no exception here: ``ownerstore.archive_old`` takes it out of the default branch
    at the landing, or at the first push, so it holds none (EX-4). An approval of the judge's
    needs its receipt too (SR-710): a script can log the answer it cites as well. So does what
    settles a proof (``ownerstore.proves``, SR-721): the evaluator's yes and the owner's.
    ``pending``: one the host's record does not show yet is held too, at a merge and a push; a
    commit, which iaso makes right after a click, goes on (SR-746)."""
    from iaso import hostrecord, ownerstore, signing

    root = Path(root)
    out: dict[str, str] = {}

    def proven(entry: dict[str, Any], path: str) -> bool:
        name = path.removeprefix(".iaso/log/")
        return ownerstore.recorded(root, entry) or copy and ownerstore.on_remote(
            root, name, entry) or signing.vouched(root, name, entry, tip)

    for path, status, _, entry in _changed_entries(root, base, tip, "AMT"):
        if not path:
            out[path] = UNCOMPARED.format(base=base[:12], tip=tip[:12])
        elif entry is _UNREAD:
            out[path] = (f"  entry {path} names the owner and cannot be read here, though another "
                         "Python might; iaso writes none so: "
                         + PUT_BACK.format(base=_against(base)))
        elif entry and ownerstore.claims_owner(entry) and not proven(entry, path) \
                and entry not in _entries_at(root, [(s, path) for s in landed]).values():
            kind = str(entry.get("kind"))
            after = "" if status == "A" else ", and it was changed after it was saved"
            following = OWNER_NEXT.format(base=_against(base), again=OWNER_AGAIN.get(
                kind, "answers when iaso asks again"))
            out[path] = (f"  {kind} entry {path} says it is the owner's; the owner store does "
                         f"not hold it{after}; {following}")
        elif entry and ownerstore.judges(entry) and not proven(entry, path) \
                and entry not in _entries_at(root, [(s, path) for s in landed]).values():
            out[path] = JUDGE_NEXT.format(base=base[:12], path=path)
        elif entry and ownerstore.proves(entry) and not proven(entry, path) \
                and entry not in _entries_at(root, [(s, path) for s in landed]).values():
            what, again = PROOF_WHAT[str(entry["kind"])]
            record = str((entry.get("payload") or {}).get("record"))
            out[path] = PROOF_NEXT.format(what=what, record=record, path=path, base=base[:12],
                                          again=again.format(record=record))
            if signer := signing.signer(signing.beside(root, path.removeprefix(".iaso/log/"), tip)):
                out[path] += SIGNED_BY.format(signer=signer)
        elif entry and _host_doubts(root, entry) and (       # SR-745
                pending or hostrecord.doubt(root, entry)[0] != hostrecord.PENDING):
            state, host = hostrecord.doubt(root, entry)
            said = {hostrecord.PROGRAM: BY_PROGRAM, hostrecord.UNKNOWN: IN_NO_RECORD,
                    hostrecord.PENDING: NOT_YET}
            out[path] = said.get(state, NOT_SAID).format(
                kind=entry.get("kind"), path=path, host=host, base=_against(base))
    for start in (base,) if starts is None else starts:
        for path, _, before, entry in _changed_entries(root, start, tip, "MTD"):
            if not path:
                out[path] = UNCOMPARED.format(base=start[:12], tip=tip[:12])
            elif path not in out and before and before != entry and _owners_word(before) \
                    and (starts is not None or before.get("kind") == "revocation"
                         or proven(before, path)) and not _all_replaced(root, tip, before) \
                    and not _undone_together(root, tip, before):
                out[path] = f"  {before['kind']} entry {path} " + OWNER_GONE.format(
                    base=_against(start))
    return out


def _encodings(root: Path, rev: str) -> set[str]:
    """The lines at ``rev`` that make git write some file in another encoding, one of iaso's
    entries maybe, which no other clone could then read. One for files of another kind
    (``*.rc``), or a comment, is none. shortcut: only the lines that name the encoding, so one
    that gives entries a macro the project had already is not seen; ask ``git check-attr
    --source`` for the entries once iaso needs git 2.40."""
    import re

    found = _git(root, "grep", "-a", "-z", "--no-line-number", "--no-column", "--no-color",
                 "-e", "working-tree-encoding", rev, "--", ":(glob)**/.gitattributes") or ""
    other = re.compile(r"#|[^\s\"\[]*\.(?!jsonl?[ \t])[a-z0-9]+[ \t]", re.IGNORECASE)
    return {line.removeprefix(f"{rev}:").replace("\0", ": ") for line in found.split("\n")
            if line and not other.match(line.partition("\0")[2])}


def _owners_word(entry: Mapping[str, Any]) -> bool:
    """An entry nobody else takes away: the owner's, and any revocation (their typed undo names
    no proof), without which the approval it took back counts again."""
    from iaso import ownerstore

    return ownerstore.claims_owner(entry) or entry.get("kind") == "revocation"


def _all_replaced(root: Path, tip: str, entry: Mapping[str, Any]) -> bool:
    """Every record an approval or a waiver names is superseded or gone at ``tip``: a landing
    then archives it (SR-287). Never a revocation, nor a setting: it names none."""
    from iaso.boundary.landing import NEVER, named_records

    named = named_records(entry.get("payload") or {})
    if entry.get("kind") in NEVER or not named:
        return False
    folders = [f".iaso/{name}" for name in ("intents", "requirements", "decisions", "features",
                                         "ncs")]
    links = _git(root, "grep", "-h", "-A1", "-e", "^- kind: supersedes$", tip, "--", *folders) or ""
    old = {line.split()[-1] for line in links.splitlines() if line.startswith("  to: ")}
    files = _git(root, "ls-tree", "-r", "--name-only", tip, "--", *folders) or ""
    return not (named & {Path(f).stem for f in files.splitlines()}) - old


def _undone_together(root: Path, tip: str, entry: Mapping[str, Any]) -> bool:
    """DEC-1196: at ``tip`` the archive holds this undo with an approval of every version it took
    back and no entry file still approves one, or this approval with the undo of all it names:
    what a landing does. Neither word is lost, and none counts again."""
    from iaso import log, ownerstore

    def archived(kind: str, words: Iterable[str]) -> list[dict[str, Any]]:
        asked = [part for word in sorted(words) for part in ("-e", word)]
        found = _git(root, "grep", "-a", "-h", "--no-line-number", "--no-column", "--no-color",
                     "-F", *asked, tip, "--", f":(glob).iaso/log/{kind}/archive*.jsonl") or ""
        rows = (log._parse_entry(line.encode()) for line in found.splitlines())
        return [r for r in rows if r and r.get("kind") == kind and log._genuine(r)]

    kind, named = str(entry.get("kind")), ownerstore.versions(entry)
    if kind not in ("approval", "revocation") or not named \
            or entry not in archived(kind, [str(entry.get("digest"))]):
        return False
    hashes = {h for _, h in named}
    if kind == "approval":
        return ownerstore.taken_back(root, entry, archived("revocation", hashes))
    given = [ownerstore.versions(a) for a in archived("approval", hashes)]
    if named - set().union(*given):
        return False
    # a file that writes the hash another way (``\\u0073ha256``) reads the same, so it is asked too
    asked = [part for word in (*sorted(hashes), "\\u00") for part in ("-e", word)]
    files = _git(root, "grep", "-a", "-l", "-z", "--no-color", "-F", *asked, tip, "--",
                 ":(glob).iaso/log/**/*.json") or ""
    places = [(tip, name.removeprefix(f"{tip}:")) for name in files.split("\0") if name]
    return not any(e is _UNREAD or e.get("kind") == "approval" and named & ownerstore.versions(e)
                   and str(e.get("at")) <= str(entry.get("at"))
                   for e in _entries_at(root, places, every=True).values())


def owner_holds(root: Path, base: str, tip: str = "HEAD", starts: Sequence[str] | None = None,
                landed: Sequence[str] = (), copy: bool = True) -> list[str]:
    """SR-539: ``owner_entries``, each new ``freeze`` path, and each new line that could make an
    entry unreadable elsewhere, one line each. From nothing (the
    first push of a project) every path would be new: they count from the local default branch."""
    import yaml

    root = Path(root)
    out = list(owner_entries(root, base, tip, starts, landed, copy).values())
    if _git(root, "cat-file", "-e", f"{base}^{{commit}}") is None:
        base = (_git(root, "merge-base", default_branch_of(root), tip) or tip).strip()

    def frozen(rev: str) -> set[str]:
        try:
            data = yaml.safe_load(_git(root, "show", f"{rev}:.iaso/config.yaml") or "") or {}
        except yaml.YAMLError:
            return set()
        return {str(g) for g in data.get("freeze") or ()} if isinstance(data, dict) else set()

    out += [f"  new freeze path {g}: the owner's word does not cover it"
            for g in sorted(frozen(tip).difference(*(frozen(rev) for rev in (base, *landed))))]
    out += [f"  {line}: other clones may no longer read iaso's log; name the files by their "
            "ending instead (*.rc), and not json" for line in sorted(
                _encodings(root, tip).difference(
                    *(_encodings(root, rev) for rev in (base, *landed))))]
    return out


def _host_doubts(root: Path, entry: Mapping[str, Any]) -> bool:
    """The host's own record lacks the answer or message this entry rests on, where that holds."""
    from iaso import hostrecord

    return hostrecord.held(*hostrecord.doubt(root, entry))


def host_lines(root: Path, base: str, tip: str) -> list[str]:
    """SR-745: the new entries of the owner's that count and that no host's record confirms: there
    is none to look in, or it is one whose real clicks nobody has seen in it yet."""
    from iaso import hostrecord

    out = []
    for path, _, _, entry in _changed_entries(root, base, tip, "AMT"):
        if path and entry and entry is not _UNREAD and not _host_doubts(root, entry):
            state, host = hostrecord.doubt(root, entry)
            if state:
                out.append(f"  {entry.get('kind')} entry {path} counts as the owner's: " + (
                    f"{host}'s own record of the conversation does not show it, which is only a "
                    "hint there" if state == hostrecord.MISSING else
                    f"{host}'s own record of the conversation does not say in a way iaso knows "
                    "whether the owner typed it" if state == hostrecord.UNMARKED else
                    "no record of that conversation was there to confirm it"))
    return out


def put_back(root: Path, base: str = "") -> int:
    """SR-539 EX-25 to EX-27: ``merge-check --put-back``. Every entry ``owner_entries`` holds on
    this work branch is set back to what the branch started from (its merge base with ``base``,
    else the default branch) in a commit of those files alone, a copy of each kept aside. All or
    nothing: it stops at one it cannot tell from a real one, and in main, off a branch or during
    a merge."""
    import os
    import time

    from iaso import ownerstore
    from iaso.workcopy import _git as git
    from iaso.workcopy import _in_progress, _ledger_file

    root, main = Path(root).resolve(), default_branch_of(root)
    root = Path(git(root, "rev-parse", "--show-toplevel").strip())
    branch = git(root, "branch", "--show-current").strip()
    fork = (_git(root, "merge-base", base or main, "HEAD") or "").strip()
    stop = (f"iaso changes nothing in {main} itself: make a work branch from it (what is staged "
            "comes along) and run this there" if branch == main else
            "this checkout is on no branch: go to the branch that is held" if not branch else
            f"a {why} is in progress: finish or undo it first" if (why := _in_progress(root)) else
            f"this branch has no commit in common with {base or main}" if not fork else "")
    if stop:
        print(f"iaso: nothing was changed: {stop}")
        return 1
    tree = git(root, "write-tree").strip()
    held = list(owner_entries(root, fork, tree, pending=False))
    if "" in held:
        print("iaso: nothing was changed: git could not compare this branch; try again")
        return 1
    if not held:
        print(f"iaso: no entry is held on this branch against {base or main}; when a push was "
              "refused, fetch first, so that iaso sees what the remote has")
        return 0
    there = _entries_at(root, [(tree, p) for p in held])
    started = {line.split()[2] for line in git(
        root, "ls-tree", "-r", fork, "--", f"{state_dir(root).name}/log").splitlines()}
    me = git(root, "var", "GIT_AUTHOR_IDENT").partition("<")[2].partition(">")[0]
    stops = []
    for path in held:
        entry = there.get((tree, path)) or {}
        blob = (_git(root, "rev-parse", "-q", "--verify", f"{tree}:{path}") or "").strip()
        if blob and blob not in started and _owners_word(entry) \
                and ownerstore.recorded(root, entry) and not _host_doubts(root, entry):
            stops.append(f"  {path} is really the owner's, and is only on this branch")
        elif set(git(root, "log", "--full-history", "--format=%ae", f"{fork}..HEAD", "--",
                     path).split()) - {me}:
            stops.append(f"  {path} was brought by someone else, whose proof is on their machine")
    if stops:
        print("iaso: nothing was changed, as an entry that may be real would be lost:",
              *stops, sep="\n")
        return 1
    aside = _ledger_file(root).with_name("iaso-removed") / (
        f"{branch.replace('/', '-')}-{time.strftime('%Y%m%dT%H%M%S', time.gmtime())}")
    for path in held:
        for source in (f":{path}", f"HEAD:{path}"):     # as staged, else as saved
            done = subprocess.run(["git", "cat-file", "blob", source], cwd=root,
                                  capture_output=True)
            if done.returncode == 0:
                (aside / path).parent.mkdir(parents=True, exist_ok=True)
                (aside / path).write_bytes(done.stdout)
                break
    # the commit is made in an index of its own: what else is staged stays staged
    index = Path(git(root, "rev-parse", "--path-format=absolute", "--git-path",
                     "iaso-put-back.index").strip())
    env = {**os.environ, "GIT_LITERAL_PATHSPECS": "1"}
    own = {**env, "GIT_INDEX_FILE": str(index)}

    def run(*args: str, env: dict[str, str], said: str = "") -> str:
        return subprocess.run(["git", *args], cwd=root, env=env, input=said, check=True,
                              capture_output=True, text=True, encoding="utf-8").stdout

    try:
        run("read-tree", "HEAD", env=own)
        run("update-index", "-z", "--index-info", env=own, said="".join(
            run("ls-tree", "-z", fork, "--", p, env=env) or f"0 {'0' * len(fork)}\t{p}\0"
            for p in held))
        clean = run("write-tree", env=own).strip()
    finally:
        index.unlink(missing_ok=True)
    run("restore", f"--source={fork}", "--staged", "--worktree", "--ignore-skip-worktree-bits",
        "--pathspec-from-file=-", "--pathspec-file-nul", env=env, said="\0".join(held))
    if clean != git(root, "rev-parse", "HEAD^{tree}").strip():
        head = git(root, "rev-parse", "HEAD").strip()
        saved = git(root, "commit-tree", clean, "-p", head, "-m",
                    "iaso: entries held at the merge set back").strip()
        git(root, "update-ref", "-m", "iaso merge-check --put-back", "HEAD", saved, head)
    print(f"iaso: {len(held)} held entries set back to what this branch started from:",
          *(f"  {p}" for p in held), "iaso cannot tell an entry the owner gave on another computer "
          "from a forged one: if one of these is theirs, it counts again once that computer has "
          f"pushed it. A copy of each is kept in {aside}", sep="\n")
    return 0


def _untraced(core: Any, base: str, paths: Sequence[str], tips: Sequence[str],
              main: bool) -> list[str]:
    """SR-200 EX-13, DEC-756: the source paths that hold this merge into the default branch
    (no requirement owns them, no intent loop closed the branch)."""
    from iaso.boundary.report import _not_copies_of_owned, _untraced_holds
    from iaso.merge import base_config
    from iaso.trace import untraced_paths

    if not main:
        return []
    before = base_config(core, base)
    found = _not_copies_of_owned(core, untraced_paths(
        core, paths, configs=[core.config, before]))
    return found if _untraced_holds(core, base, found, tips=tips) else []


def _main_as_landed(core: Any, main: Any) -> tuple[Any, Any]:
    """``main``, the main checkout's core, and its ``QuestionRead``, as the commit that lands the
    branch of the work copy ``core`` will read them: main's questions and log, main's records
    with those the branch reworded, added or removed, and the branch's own approvals."""
    from iaso.merge import changed_paths
    from iaso.model import parse_record
    from iaso.understand import judge

    tip, root = "main-worktree/HEAD", Path(core.root)
    changed = set(changed_paths(core, tip)[0])
    fork = (_git(root, "merge-base", tip, "HEAD") or "").strip()
    theirs, ours = main.index(), core.index()

    def reworded(record: Any) -> bool:   # a refreshed link leaves main's own words standing
        before = _git(root, "show", f"{fork}:./{record.path}")
        return before is None or parse_record(before, record.path).hash != record.hash

    # shortcut: a record reworded on both sides reads as the branch has it, until main is merged in
    main.store._index = {
        **{i: r for i, r in theirs.items() if r.path not in changed or i in ours},
        **{i: r for i, r in ours.items() if r.path in changed and (
            i not in theirs or theirs[i].hash == r.hash or reworded(r))}}
    read = judge.QuestionRead(main)
    # a work copy lacks most of the log: only what it reads as approved counts, and only for the
    # wording that lands (main may have reworded the record since)
    lands = main.index()
    read.statuses = {**main.status(), **{
        i: s for i, s in core.status().items()
        if s.confirmation == "confirmed" and i in lands and lands[i].hash == ours[i].hash}}
    return main, read


def open_questions_on(core: Any, required: Sequence[str], *,
                      landing: bool = False) -> list[dict[str, Any]]:
    """SR-260 EX-30: the judge's questions still waiting for the owner, in every session
    of this checkout and, from a work copy, of the main one, whose questions hold the landing
    too (``judge.open_questions``), that ask about a record of ``required``: ``{key, question,
    records, titles, in_main}``, judged against this checkout's records. Another work copy's
    questions hold nothing here. Unreadable questions name nothing (the status line's rule).
    ``landing`` (a branch's check against the default branch) reads the main checkout's
    (``in_main``) as the commit that lands the branch will (``_main_as_landed``)."""
    want = set(required)
    if not want:
        return []
    from iaso.api import open_core
    from iaso.understand import judge
    from iaso.workcopy import _git as git_out
    from iaso.workcopy import main_root

    index = core.index()
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    here = Path(core.root).resolve()
    reads = {here: (core, judge.QuestionRead(core))}
    try:
        prefix = git_out(here, "rev-parse", "--show-prefix").strip()   # iaso in a subfolder
        roots = list(dict.fromkeys((here, (main_root(here) / prefix).resolve())))
    except (OSError, RuntimeError):     # not a git checkout
        roots = [here]
    main_checkout = roots[-1]
    if landing:     # a question filed in both holds the landing: main's is the one listed
        roots.reverse()
    filed = [(root, path) for root in roots
             for path in sorted((state_dir(root) / "session").glob("*/judge_questions.json"))]
    for root, path in filed:
        try:
            if root != here and root not in reads:
                # a work copy lacks most of the log: main says which of its questions are open
                main = open_core(root)
                reads[root] = _main_as_landed(core, main) if landing else (
                    main, judge.QuestionRead(main))
            asked = judge.open_questions(reads[root][0], path.parent.name, read=reads[root][1])
            if root != here and not landing:
                # one about a wording this branch replaced holds nothing here
                asked = [q for q in asked if str(q.get("job") or "").startswith(judge.OWN_LIFE)
                         or any(str(r.get("id")) in index
                                and index[str(r.get("id"))].hash == r.get("hash")
                                for r in q.get("records") or () if isinstance(r, Mapping))]
        except Exception:  # noqa: BLE001
            continue
        for question in asked:
            ids = [str(r.get("id")) for r in question.get("records") or ()
                   if isinstance(r, Mapping) and str(r.get("id")) in want]
            key = str(question.get("key") or question.get("question") or "")
            if ids and key not in seen:
                seen.add(key)
                # report-683650f8: the question itself travels with the row, so the session
                # that lands asks it (its own hooks ask only about its own work, INT-119)
                rows.append({"key": key, "question": question.get("question"), "records": ids,
                             "titles": [index[i].title for i in ids if i in index],
                             "header": question.get("header"),
                             "options": list(question.get("options") or ()),
                             "session": path.parent.name, "at": question.get("at"),
                             "in_main": root == main_checkout})
    return rows


def flag_work(item: Mapping[str, Any]) -> str:
    """report-4901add3: the work a hidden-regression flag on this failing test asks for, when
    the judge cascade read the change and did not clear it; '' while it is still reading."""
    for hidden in item.get("hidden_nodes") or ():
        judge = hidden.get("judge") if isinstance(hidden, Mapping) else None
        if isinstance(judge, Mapping) and judge.get("work"):
            return str(judge["work"])
    return ""


def failing_tests_of(core: Any, verification: Mapping[str, Any]) -> list[dict[str, Any]]:
    """SR-260 (c), SR-254: the acceptance tests ``merge._verification`` holds on, read from
    the evidence with no test run (the report's ``failing`` and ``unverified``):
    ``{id, title, test, state}``, ``state`` failing, regression, never run or stale."""
    index = core.index()
    rows: list[dict[str, Any]] = []
    for key in ("failing", "unverified"):
        for record_id, items in (verification.get(key) or {}).items():
            for item in items:
                if key == "failing":
                    state = "regression" if item.get("regression") else "failing"
                    work = flag_work(item)
                    if work:    # report-4901add3: the workflow's work; the owner is not asked
                        state += f", its test was changed just to pass: {work}"
                else:
                    state = "never run" if item.get("state") == "none" else \
                        "stale since its last pass"
                rows.append({"id": record_id, "test": item.get("test"), "state": state,
                             "title": getattr(index.get(record_id), "title", record_id)})
    return rows


def verification_lines(verification: Mapping[str, Any], merging: str = "") -> list[str]:
    """The rest of what ``report.verification_holds`` holds on, in the owner's words: a
    verification that could not be read, a full run pending (with why no recorded run counted
    and the commands that end the hold from a terminal: report-bfc940e8), a regression."""
    from iaso.launcher import cli

    if not verification.get("available"):
        return [owner_text.PREMERGE_VERIFY_UNAVAILABLE.format(
            error=verification.get("error") or "no verification lane")]
    out = []
    if verification.get("full_pending") and not verification.get("full_waived"):
        out.append(owner_text.PREMERGE_FULL_PENDING.format(
            reasons=owner_text.capped_join(verification.get("full_pending_reasons"))))
        if verification.get("full_run_not_counted"):
            out.append(owner_text.PREMERGE_FULL_WHY.format(
                why=verification["full_run_not_counted"]))
        out.append(owner_text.PREMERGE_FULL_COMMANDS.format(
            cli=cli(), merging=merging or "<branch>"))
    out += [owner_text.PREMERGE_REGRESSION.format(test=t)
            for t in verification.get("regressions") or ()]
    return out


def delivered_paths(root: Path, base: str) -> set[str] | None:
    """report-f610d3e3, DEC-256: the paths the commits on HEAD's first-parent line since
    ``base`` changed (a merge against its first parent, its resolution too; a fast-forwarded
    commit like any other), and what a merge in progress brings. iaso's own records commit
    (``landed._records_only``: a loop's records written in the default branch before their
    code) and what only the working tree holds are none of them. None when git could not say
    (the caller then counts every path)."""
    from iaso.boundary.landed import _records_only

    root = Path(root)
    listed = _git(root, "log", "--first-parent", "--format=%H%x09%P%x09%s", f"{base}..HEAD")
    if listed is None:
        return None
    ranges: list[tuple[str, str]] = []
    for line in listed.splitlines():
        sha, parents, subject = line.split("\t", 2)
        before = parents.split()
        # the subject alone is not enough: a hand-made commit of that name may carry code
        if before and not (len(before) == 1 and _records_only(root, sha, subject)):
            ranges.append((before[0], sha))
    ranges += [(f"HEAD...{sha}", "") for sha, _ in incoming_heads(root)]
    paths: set[str] = set()
    for first, sha in ranges:
        out = _git(root, "diff", "--relative", "--name-only", "--no-renames", "-z",
                   *filter(None, (first, sha)))
        if out is None:
            return None
        paths.update(p for p in out.split("\0") if p)
    return paths


def delivered_proofs(core: Any, messages: Sequence[tuple[str, str]], *, base: str = "",
                     paths: Sequence[str] = (),
                     brought_only: bool = False) -> list[dict[str, Any]]:
    """SR-260 (d), DEC-256, EX-28: the requirements a merge into the default branch delivers
    whose proof is not shown working or not confirmed by the owner
    (``proof.unconfirmed_proofs``). With ``base`` and ``paths`` (what the merge changes
    against ``base``), only a requirement that is new or reworded there owes a proof: that
    is a changed intent, which the proof exercises. A requirement whose linked code or tests
    changed while its words stand owes none: its tests verify it and the judges keep it
    coherent with them (owner 2026-11-24, report-251bc353; before that, linked code or a
    commit naming it also counted, owner 2026-11-08). DEC-628: a reworded one the judge reads
    as no change of behaviour owes none either. Without ``base`` (no way to compare),
    the requirements the incoming commits' SR trailers name. ``brought_only`` (a range
    already in the branch, report-f610d3e3): of ``paths``, only what the delivered commits
    changed (``delivered_paths``); a requirement committed straight on the default branch
    is listed only once a delivered commit names it or changes its record file, and its
    words differ from ``base``."""
    from iaso import levels
    from iaso.capture.proof import unconfirmed_proofs
    from iaso.claims import claimed_ids, trailer_aliases

    if not messages or levels.off("merge.proof", core.root):    # a model may read each rewording
        return []
    if not base:
        aliases = trailer_aliases(core)
        return unconfirmed_proofs(core, [i for sha, message in messages
                                         for i in claimed_ids(aliases, sha, message)])
    index = core.index()
    if brought_only:
        brought = delivered_paths(Path(core.root), base)
        if brought is not None:
            # a landing that leaves a record file alone still delivers what its commits name
            aliases = trailer_aliases(core)
            named = {Path(index[i].path).as_posix() for sha, message in messages
                     for i in claimed_ids(aliases, sha, message) if i in index}
            paths = [p for p in paths if p in brought or p in named]
    rows = unconfirmed_proofs(core, _reworded(core, base, paths, index))
    # one time budget for every reword: this runs inside a git hook
    deadline = time.monotonic() + JUDGE_S
    return [r for r in rows if _behaviour_changed(core, base, r["id"], index, deadline)]


def _title_alone(before: str, record: Any) -> bool:
    """Whether only the title changed (owner 2026-12-23): it asks for nothing, so no judge is
    needed. 77 rewritten titles could not all be judged in one check's ``JUDGE_S``."""
    from iaso.model import UNHASHED, parse_record

    def rest(r: Any) -> tuple[Any, str]:
        return {k: v for k, v in r.fields.items() if k not in (*UNHASHED, "title")}, r.body.strip()

    try:
        return rest(parse_record(before, record.path)) == rest(record)
    except Exception:  # noqa: BLE001 - unreadable at base: judge it
        return False


def _behaviour_changed(core: Any, base: str, rid: str, index: Mapping[str, Any],
                       deadline: float) -> bool:
    """DEC-628: whether the reworded requirement ``rid`` owes an evaluator run. Only one the
    judge surely reads as no change of behaviour (said in other words, or just aligned with
    the decisions that ``decides`` it, if any) owes none. A new one and any failure to
    judge it owe one."""
    from iaso.understand.repin import open_judge

    record = index[rid]
    before = _git(Path(core.root), "show", f"{base}:{record.path}")
    if before is not None and _title_alone(before, record):
        return False
    decided = [f"{d.id}: {d.fields.get('question') or ''} Chosen: {d.fields.get('chosen') or ''}"
               for d in index.values()
               if d.kind == "decision" and any(
                   link.kind == "decides" and link.target.record == rid for link in d.links)]
    left = deadline - time.monotonic()
    if left <= 0:
        return True
    try:
        judge = None if before is None else open_judge(core)
        if judge is None:
            return True
        judge.time_limit(left)
        after = (Path(core.root) / record.path).read_text(encoding="utf-8", errors="replace")
        verdict = judge.same_behaviour(record=rid, decisions=decided, path=record.path,
                                       before=before.split("\nlinks:")[0],
                                       after=after.split("\nlinks:")[0])
    except Exception as exc:  # noqa: BLE001 - toward the proof, never a crashed merge
        print(f"iaso: {rid} owes its proof: its rewording could not be judged ({exc})",
              file=sys.stderr)
        return True
    return not (verdict.unchanged is True and verdict.confidence >= SURE)


def merged_messages(root: Path, base: str, *, own_too: bool = False,
                    only: Collection[str] | None = None) -> list[tuple[str, str]]:
    """``(commit, message)`` of the commits a merge brings in: those of ``base..HEAD`` not
    on HEAD's first-parent line (what earlier merges brought), and those of a merge in
    progress (``incoming_heads``). A commit made on the branch itself is no delivery
    (DEC-256: a proof holds a merge into the default branch, not a direct commit), unless
    ``own_too``: a branch previewing its landing into the default branch delivers them all
    (report-683650f8). ``only`` (the pre-push hook, report-ba903806): of ``base..HEAD``, just
    these commits; the rest were brought by landings whose own check already asked for their
    proofs."""
    root = Path(root)
    own = set() if own_too else set(
        (_git(root, "rev-list", "--first-parent", f"{base}..HEAD") or "").split())
    ranges = [f"{base}..HEAD", *(f"HEAD..{sha}" for sha, _ in incoming_heads(root))]
    out: list[tuple[str, str]] = []
    for n, rng in enumerate(ranges):
        for entry in (_git(root, "log", "--format=%H%x1f%B%x00", rng) or "").split("\0"):
            commit, _sep, message = entry.strip("\n").partition("\x1f")
            if commit and message.strip() and commit not in own and (
                    n != 0 or only is None or commit in only):
                out.append((commit, message))
    return out


def new_stale(core: Any, base: str, paths: Collection[str], index: Mapping[str, Any]) -> list[Any]:
    """The stale links of the changed files' records that were not stale at ``base`` yet: those
    are old debt."""
    from iaso import stale

    try:
        return stale.new_rows(Path(core.root), base, _near(core, paths, index))
    except Exception:  # noqa: BLE001 - an unreadable link state is not this check's hold
        return []


def _near(core: Any, paths: Collection[str], index: Mapping[str, Any]) -> list[Any]:
    from iaso import stale

    return [r for r in stale.stale_rows(core)
            if r.what in paths or getattr(index.get(r.record), "path", "") in paths]


# the agent's way from a refused merge to the merge (main's checkout refuses the renewal itself);
# never shown at the owner's own terminal, whose texts name no command
STALE_STEP = ("  one command renews them all: in the work copy of the branch, "
              "`iaso repin --branch` (it runs the tests and the model check itself and renews only "
              "what passes both: no trial run first), then commit there")
UNDO_STEP = ("; a merge this holds is undone with `git merge --abort`, then made again. A link the "
             "command does not find is stale only together with main's newer commits: merge main "
             "into the branch first, then run it again")


def branch_stale(core: Any) -> list[Any]:
    """The stale links this branch's own change made so, as its merge into the default branch
    names them. Raises ``LinkError`` when that cannot be told, where the merge check would
    name every one: a link stale for another reason is not this branch's to renew."""
    from iaso import stale
    from iaso.links import LinkError
    from iaso.merge import changed_paths

    root = Path(core.root)
    base = default_branch_of(root)
    fork = (_git(root, "merge-base", base, "HEAD") or "").strip()
    if not fork:
        raise LinkError(f"cannot find where this branch left {base}")
    rows = _near(core, set(changed_paths(core, base)[0]), core.index())
    old = stale.stale_at(root, fork, rows)
    if old is None:
        raise LinkError(f"cannot read the records as they were on {base}")
    return [r for r in rows if r.link not in old]


def branch_stale_lines(core: Any) -> list[str]:
    """What a green full run on a branch ends with: the links its merge would be refused for."""
    from iaso import levels

    root = Path(core.root)
    here = (_git(root, "symbolic-ref", "--short", "-q", "HEAD") or "").strip()
    if here == default_branch_of(root) or levels.off("merge.links", root):
        return []
    try:
        rows = branch_stale(core)
    except Exception:  # noqa: BLE001 - a hint only: the merge check still names them
        return []
    return ["iaso: links this branch leaves stale, which its merge check will name:",
            *_capped([f"  {r.link} -> {r.what}" for r in rows]), STALE_STEP] if rows else []


def _link_problems(core: Any, base: str, paths: Sequence[str],
                   index: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """SR-166 EX-3: the stale links of the changed files' records, and the implemented_by
    links this merge adds (not in ``base``) to files no test covers."""
    from iaso import levels

    if levels.off("merge.links", core.root):
        return [], []
    changed = set(paths)
    rows = new_stale(core, base, changed, index)
    stale_links = [f"  {r.link} -> {r.what}" for r in rows]
    untested: list[str] = []
    tmap = None
    before_of: dict[str, str] = {}
    for record in index.values():
        for link in record.links:
            target = link.target.path
            if link.kind != "implemented_by" or not target or not (
                    record.path in changed or target in changed):
                continue
            if record.path not in before_of:   # one read per record, not per link
                before_of[record.path] = _git(Path(core.root), "show",
                                              f"{base}:{record.path}") or ""
            if target in before_of[record.path]:
                continue
            try:
                if tmap is None:
                    from iaso.verify import open_verify

                    tmap = open_verify(core).test_map()
                    if not tmap.test_files:   # a project with no tests: nothing is covered yet
                        return stale_links, []
                covered = tmap.covering(target) or tmap.verified_tests(target)
            except Exception:  # noqa: BLE001 - no test map: cannot tell, so not held
                return stale_links, []
            if not covered:
                untested.append(f"  {link.id} -> {target}")
    return stale_links, untested


def _errors(core: Any, base: str = "", findings: Sequence[Any] | None = None) -> list[str]:
    """SR-306: every validate error of the result, whether or not the base had it. With
    ``base``, SR-322: each committed log entry the result deletes from it that no archive
    segment of its kind keeps."""
    from iaso.validate import validate

    rows = [f"  [{f.code}] {f.subject}: {f.message}"
            for f in (validate(core) if findings is None else findings) if f.severity == "error"]
    return rows + (_deleted_entries(Path(core.root), base) if base else [])


def _deleted_entries(root: Path, base: str) -> list[str]:
    """SR-322: the ``.iaso/log/<kind>/*.json`` entries of a shared kind deleted from
    ``base`` in the checked-out result whose digest is in no archive segment of the result
    and whose path the result does not ignore.
    One git call; archives are read only when something was deleted."""
    from iaso import log

    out = _git(root, "diff", "--name-only", "-z", "--diff-filter=D", base, "--",
               f"{state_dir(root).name}/log") or ""
    gone = []
    for path in filter(None, out.split("\0")):
        parts = path.split("/")
        if len(parts) == 4 and parts[3].endswith(".json") and parts[2] in log.SHARED_KINDS:
            gone.append(path)
    untracked = log.ignored(root, gone)   # SR-322 EX-5, DEC-597: left git on purpose
    gone = [p for p in gone if p not in untracked]
    kept: dict[str, set[str]] = {}
    rows = []
    for path in gone:
        kind = path.split("/")[2]
        if kind not in kept:
            kept[kind] = log.kept_digests(root, kind)
        if _digest_of(_git(root, "show", f"{base}:{path}") or "") not in kept[kind]:
            rows.append(f"  [log] {path}: committed log entry deleted by this merge and "
                        "kept in no archive segment")
    return rows


def _digest_of(text: str | bytes) -> str | None:
    import json

    try:
        raw = json.loads(text)
    except ValueError:
        return None
    return str(raw.get("digest")) if isinstance(raw, dict) else None


def drift_problems(core: Any, base: str, paths: Sequence[str]) -> dict[str, Any]:
    """The stale, untested-link and contradiction sections of a merge into ``base`` (SR-165,
    SR-166), as ``PremergeReport`` fields, for ``merge-check``'s report too."""
    index = core.index()
    from iaso.let_through import other_lines

    stale_links, untested_links = _link_problems(core, base, paths, index)
    contradictions, notes, judge_note = _contradictions(core, base, paths, index)
    return dict(stale_links=tuple(stale_links), untested_links=tuple(untested_links),
                contradictions=tuple(contradictions), contradiction_notes=tuple(notes),
                judge_note=judge_note, let_through=tuple(other_lines(core, paths)))


def drift_lines(report: Any) -> list[str]:
    """The lines of ``drift_problems``' sections (a premerge or a merge-check report)."""
    from iaso.let_through import HEADER
    from iaso.stale import SESSION_ENV

    out: list[str] = []
    for rows, header in ((report.contradictions, owner_text.PREMERGE_CONTRADICTIONS_HEADER),
                         (report.contradiction_notes, owner_text.PREMERGE_CONTRADICTIONS_NOTE)):
        if rows:
            out += [header, *_capped(rows)]
    if report.judge_note:
        out.append(report.judge_note)
    for rows, header in ((getattr(report, "validate_errors", ()),
                          owner_text.PREMERGE_VALIDATE_HEADER),
                         (report.stale_links, owner_text.PREMERGE_STALE_HEADER),
                         (report.untested_links, owner_text.PREMERGE_UNTESTED_HEADER),
                         (getattr(report, "let_through", ()), HEADER)):
        if rows:
            out += [header, *_capped(rows)]
            # an older merge is made again first: its links may be renewed already
            if rows is report.stale_links and not getattr(report, "moved", "") and any(
                    map(os.environ.get, SESSION_ENV)):
                out.append(STALE_STEP + UNDO_STEP)
    return out


def _unapproved_lines(core: Any, base: str, paths: Sequence[str], index: Mapping[str, Any]
                      ) -> list[str]:
    """SR-706: where approval only warns, the new or reworded requirements still without one, in
    one line. Where it blocks, only what holds is printed (SR-374 EX-6)."""
    from iaso import levels

    if levels.level("merge.approval", core.root) != levels.WARN:
        return []
    ids = _reworded(core, base, paths, index)
    names = [index[i].title for i, s in core.status(ids).items() if s.confirmation != "confirmed"]
    if not names:
        return []
    more = f" and {len(names) - 3} more" if len(names) > 3 else ""
    said = "requirement isn't" if len(names) == 1 else "requirements aren't"
    return [f"  {len(names)} new or reworded {said} approved yet: {'; '.join(names[:3])}{more}"]


def _reworded(core: Any, base: str, paths: Sequence[str], index: Mapping[str, Any]
              ) -> list[str]:
    """The requirements in ``paths`` that are new at ``base`` or whose words changed there
    (the record hash leaves the links out, so a repin is not a rewording)."""
    from iaso.model import parse_record

    out = []
    for rid, record in index.items():
        if record.kind != "requirement" or record.path not in set(paths):
            continue
        before = _git(Path(core.root), "show", f"{base}:{record.path}")
        try:
            same = before is not None and parse_record(before, record.path).hash == record.hash
        except Exception:  # noqa: BLE001 - unreadable at base: judge it
            same = False
        if not same:
            out.append(rid)
    return out


def _contradictions(core: Any, base: str, paths: Sequence[str], index: Mapping[str, Any],
                    findings: Sequence[Any] | None = None) -> tuple[list[str], list[str], str]:
    """SR-165 EX-2: the new or reworded requirements that contradict a live one, held only
    on a confident verdict and otherwise only noted (at most 5 each), with validate's
    ``supersedes`` warnings; the note when the judge could not be reached."""
    from iaso import levels
    from iaso.awareness.early import check_live_rows
    from iaso.validate import validate

    ids = [] if levels.off("merge.contradiction", core.root) else \
        _reworded(core, base, paths, index)
    if not ids:
        return [], [], ""
    rows = check_live_rows(core, ids, keep=True)
    said = [(line, sure) for line, sure in rows if " contradicts " in line]
    out = [f"  {line}" for line, sure in said if sure][:5]
    notes = [f"  {line}" for line, sure in said if not sure][:5]
    unjudged = owner_text.PREMERGE_NOT_JUDGED if any(
        k in line for line, _ in rows
        for k in ("judging unavailable", "no judgment", "not checked")) else ""
    if unjudged and not said:
        return [], [], unjudged
    findings = validate(core) if findings is None else findings
    out += [f"  {f.subject}: {f.message}" for f in findings
            if f.code == "supersedes" and f.subject.split("#")[0] in ids]
    return out, notes, unjudged


def owner_lines(report: Any) -> list[str]:
    """SR-539: the ``owner_holds`` of a premerge or a merge-check report."""
    held = list(getattr(report, "owner_holds", ()))
    proofs = [line for line in held if NO_ORIGIN in line]
    words = [line for line in held if line not in proofs]
    return [*(words and ["not the owner's word, held until the owner's own entry covers it:",
                         *_capped(words)]),
            *(proofs and ["proofs with no proof of origin, held until they are checked again:",
                          *_capped(proofs)])]


MAIN_ONLY = ("failing_tests", "verify_lines", "failing", "unverified", "regressions", "proofs",
             "questions", "unapproved_sets")     # DEC-271: listed elsewhere, held in main only


def hold_lines(report: Any, into: str) -> list[str]:
    """The questions, failing tests and unproven deliveries that hold a merge (SR-260 EX-28,
    EX-30), by title (a premerge or a merge-check report); a question also in its own words,
    with its options, so the agent asks exactly it and the answer is matched to it."""
    out: list[str] = []
    held = getattr(report, "into_default", True)   # DEC-271: a work branch only lists them
    preview = getattr(report, "preview", False)
    hold = owner_text.PREMERGE_HELD if held else owner_text.PREMERGE_WILL_HOLD if preview else ""
    asked = getattr(report, "questions", ())
    # a work copy's own questions are not read at its landing in main
    own = [q for q in asked if preview and not q["in_main"]]
    for questions, hold_q in (([q for q in asked if q not in own], hold), (own, "")):
        if not questions:
            continue
        out.append(owner_text.PREMERGE_QUESTIONS_HEADER.format(
            held=f" ({hold_q})" if hold_q else ""))
        out.extend(_capped([owner_text.PREMERGE_QUESTION.format(
            title='", "'.join(q.get("titles") or q["records"]),
            question=" ".join(str(q.get("question") or q.get("key") or "").split()),
            options=" / ".join(str(o.get("label")) for o in q.get("options") or ()
                               if isinstance(o, Mapping)))
            for q in questions]))
    sets = getattr(report, "unapproved_sets", ())
    if sets:    # SR-516: what the landing changes in an escalated set waits for the judge
        out.append(owner_text.PREMERGE_SETS_HEADER.format(held=hold))
        out.extend(_capped([owner_text.PREMERGE_SET.format(
            title=r["title"], waiting=", ".join(r["waiting"])) for r in sets]))
        from iaso import levels
        from iaso.api import open_core
        from iaso.boundary import no_judge

        if levels.level("ask.judge", Path.cwd()) != levels.BLOCK \
                or no_judge.applies(open_core(Path.cwd())):    # SR-703 EX-19
            out.append("  iaso spec ask makes the one question that can approve them")
    failing = getattr(report, "failing_tests", ())
    if failing:
        out.append(owner_text.PREMERGE_FAILING_HEADER.format(
            held=f"{owner_text.PREMERGE_HELD}; " if held else ""))
        out.extend(_capped([owner_text.PREMERGE_FAILING.format(**r) for r in failing]))
    out.extend(getattr(report, "verify_lines", ()))
    proofs = getattr(report, "proofs", ())
    if proofs:   # not held: a branch's preview of what its landing will hold (report-683650f8)
        out.append((owner_text.PREMERGE_PROOFS_HEADER if held else
                    owner_text.PREMERGE_PROOFS_PREVIEW_HEADER).format(into=into))
        from iaso.let_through import proof_lists

        out.extend(proof_lists(proofs, lambda r: (
            owner_text.PREMERGE_PROOF_NOT_SHOWN if r["why"] == "not shown working"
            else owner_text.PREMERGE_PROOF_EVALUATOR if r.get("evaluate")
            else owner_text.PREMERGE_PROOF_NOT_CONFIRMED).format(**r)))
    loose = getattr(report, "landing_untraced", ())
    if loose:
        out.append(owner_text.PREMERGE_UNTRACED_PREVIEW_HEADER)
        out.extend(_capped([f"  {row}" for row in loose]))
    return out


def _with_lines(report: PremergeReport) -> PremergeReport:
    from dataclasses import replace

    return replace(report, lines=tuple(render(report)))


def _capped(rows: Sequence[str]) -> list[str]:
    out = list(rows[:CAP])
    if len(rows) > CAP:
        out.append(f"  +{len(rows) - CAP} more (/iaso merge-check)")
    return out


def holding_line(report: Any) -> list[str]:
    """What holds (a premerge or a merge-check report), in one line: each check with its first
    row. Above it stand what holds nothing and what each section asks for."""
    from iaso import levels
    from iaso.let_through import HOLDS, _said

    if not report.exit:
        return []
    main = report.into_default
    integrity = getattr(report, "integrity", None)      # a merge-check report: untraced is there
    rows: dict[str, list[str]] = {"": list(map(_said, integrity or ()))}
    for name, check in HOLDS.items():
        found = list(getattr(report, name, ()) or ())
        if name == "outside":
            found = [p for p in found if main and _record_file(p)]
        if name in MAIN_ONLY and not main or name == "untraced" and integrity is not None:
            found = []
        rows.setdefault(levels.CHECKS[check], []).extend(filter(None, map(_said, found)))
    for what, name in (("two records with one ID", "collisions"),
                        ("two records with one ID", "id_collisions"),
                        ("record files git left unmerged", "unmerged"),
                        ("records iaso cannot read", "unreadable"),
                        ("files left out of the commit", "unstaged"),
                        ("a conflict settled just now", "settled")):
        rows[what] = [*rows.get(what, ()), *map(_said, getattr(report, name, ()) or ())]
    said = [(f"{what}: " if what else "") + found[0]
            + (f" and {len(found) - 1} more" if len(found) > 1 else "")
            for what, found in rows.items() if found]
    return [f"iaso: what holds it: {'; '.join(said)}"] if said else []


def render(report: PremergeReport) -> list[str]:
    """The owner's lines: each holding section with its plain-word pointer, then
    ``MERGE_HELD`` when the merge is held."""
    if report.skipped:
        return [f"iaso: merge check skipped ({report.skipped})"]
    merge = report.operation in ("merge", "fast-forward")
    if report.operation == "fast-forward":
        out = [owner_text.FF_HEADER.format(merging=report.merging, into=report.into)]
        finish = "finish the merge"
    elif merge:
        out = [f"iaso: quick merge check (no test run): {report.merging} into {report.into}"]
        finish = "finish the merge"
    else:
        out = [f"iaso: quick check of this {report.operation} step (no test run): "
               f"{report.into}"]
        finish = f"continue the {report.operation}"
    if report.moved:        # no other step can end it: this merge never sees the newer commits
        out.append(owner_text.MERGE_OLD.format(branch=report.moved))
    out.extend(report.settled)
    if report.intent_conflicts:
        out.append(owner_text.CONFLICTS_HEADER)
        for conflict in report.intent_conflicts:
            out.extend(str(line) for line in conflict.get("card") or [])
    out.extend(hold_lines(report, report.into))
    out.extend(drift_lines(report))
    # SR-374 EX-6: only what holds the merge is printed; records waiting on a judge, undeclared
    # paths and unreadable claims never hold it and stay in the full report (iaso context merge)
    if report.untraced:
        from iaso.boundary.report import UNTRACED_HOLD

        out.append("untraced source holds the merge:")
        out.extend(_capped([f"  {UNTRACED_HOLD}{p}: no requirement owns it and no intent loop "
                            "closed this branch; record a requirement linked implemented_by "
                            "it"
                            for p in report.untraced]))
    out.extend(owner_lines(report))
    if report.collisions:
        out.append("two different records hold one ID:")
        out.extend(_capped([owner_text.PREMERGE_COLLISION.format(record=r["id"])
                            for r in report.collisions]))
    if report.unreadable:
        out.append(owner_text.PREMERGE_UNREADABLE_HEADER)
        out.extend(_capped([str(r["line"]) for r in report.unreadable]))
    if report.unstaged:
        out.append(owner_text.PREMERGE_UNSTAGED_HEADER)
        said = owner_text.PREMERGE_NOW_STAGED if report.now_staged else \
            owner_text.PREMERGE_UNSTAGED
        out.extend(_capped([said.format(path=path, finish=finish)
                            for path in report.unstaged]))
    # only what holds is printed (SR-374 EX-6): a record file outside the merge holds the
    # default branch only (SR-260)
    holding = [p for p in report.outside if report.into_default and _record_file(p)]
    if holding:
        out.append(owner_text.PREMERGE_OUTSIDE_HEADER)
        out.extend(_capped([owner_text.PREMERGE_OUTSIDE.format(path=path) for path in holding]))
    out.extend(holding_line(report))    # with the next one the end: who reads only that, has it
    if report.exit and report.operation == "fast-forward":
        out.append(owner_text.FF_UNDONE.format(merging=report.merging, into=report.into))
    elif report.exit:
        out.append(owner_text.MERGE_OLD_HELD.format(branch=report.moved) if report.moved else
                   owner_text.MERGE_HELD if merge else
                   owner_text.STEP_HELD.format(operation=report.operation))
    else:
        out.append(owner_text.PREMERGE_OK if merge else
                   owner_text.STEP_OK.format(operation=report.operation))
    return out


def commit_hook_skips(root: Path) -> bool:
    """The prepare-commit-msg hook's cheap first look (before the record index is opened):
    no merge, rebase, cherry-pick or revert in progress; ``iaso.mergeHold`` false; or
    ``git merge`` committing on its own with iaso's pre-merge-commit hook, which already
    checked. The hook's shell lines make the same choice; this covers an owner's own hook
    calling ``hook_line``."""
    from iaso.mergedriver.driver import git_operation, under_git_merge

    if git_operation(Path(root)) is None:
        return True
    if (_git(Path(root), "config", "--bool", HOLD_KEY) or "").strip() == "false":
        log_hold_bypass(Path(root))
        return True
    return under_git_merge() and hook_state(Path(root), HOOK) == "iaso"


def log_hold_bypass(root: Path) -> None:
    """The owner's ``-c iaso.mergeHold=false`` lets a held merge be recorded; the bypass is
    logged (an ``events`` entry ``merge-override``) so it is never silent. Advisory."""
    from iaso.mergedriver.driver import git_operation

    try:
        from iaso.api import open_core
        from iaso.log import commit_next_time

        head = (_git(root, "rev-parse", "-q", "--verify", "MERGE_HEAD") or "").strip()
        open_core(root).log_append("events", "merge-override", {
            "operation": git_operation(root), "merging": head,
            "into": (_git(root, "rev-parse", "HEAD") or "").strip(), "via": HOLD_KEY})
        commit_next_time(root)
    except Exception:  # noqa: BLE001 - the owner's bypass is never blocked by logging
        pass


def _apply_settled(core: Any) -> list[str]:
    try:
        from iaso.awareness.answer import apply_settled

        return apply_settled(core)
    except Exception:  # noqa: BLE001 - the conflict then holds, and its card asks
        return []


def fast_forward_of(root: Path) -> tuple[str, str, str] | None:
    """``(before, after, name)`` when the merge git just recorded moved the default branch
    to another line's commit without a merge commit of its own (a fast-forward); None for
    any other merge, another branch, a squash or an up-to-date merge. A few git calls."""
    root = Path(root)
    branch = (_git(root, "symbolic-ref", "--short", "-q", "HEAD") or "").strip()
    if not branch or branch != default_branch_of(root):
        return None
    before = (_git(root, "rev-parse", "-q", "--verify", "ORIG_HEAD") or "").strip()
    after = (_git(root, "rev-parse", "-q", "--verify", "HEAD") or "").strip()
    if not before or not after or before == after:
        return None
    parents = (_git(root, "rev-list", "--parents", "-n", "1", after) or "").split()[1:]
    if len(parents) > 1 and parents[0] == before:
        return None  # the merge commit this merge made: pre-merge-commit checked it
    if _git(root, "merge-base", "--is-ancestor", before, after) is None:
        return None
    name = (_git(root, "name-rev", "--name-only", f"--exclude=refs/heads/{branch}",
                 "--exclude=refs/tags/*", after) or "").strip()
    name = name.removeprefix("remotes/").split("~")[0].split("^")[0]
    if not name or name == "undefined":
        subject = (_git(root, "reflog", "-1", "--format=%gs") or "").strip()
        words = subject.split(":", 1)[0].split()
        name = words[-1] if len(words) > 1 and words[0] in ("merge", "pull") else after[:12]
    return before, after, name


def _withdraw_merged(root: Path) -> None:
    """SR-216 EX-10, EX-11: the questions of the branches just merged into the default branch (a
    merge or a pull moved it to include their tips) are withdrawn; syncing main into a feature
    branch withdraws nothing. A squash merge leaves no tip behind and is not seen here: its
    branch, once deleted, is gone for the question list (``judge._gone_branches``)."""
    from iaso.api import open_core
    from iaso.understand import judge

    here = (_git(root, "symbolic-ref", "--short", "-q", "HEAD") or "").strip()
    if here != default_branch_of(root):
        return
    merged = set((_git(root, "for-each-ref", "--merged=HEAD", "--no-merged=ORIG_HEAD",
                       "--format=%(refname:short)", "refs/heads") or "").split()) - {here}
    if merged:
        judge.drop_merged_branch_questions(open_core(root), merged)
        _close_landed_loops(root, merged)


def _close_landed_loops(root: Path, merged: set[str]) -> None:
    """SR-589 EX-5: the loop of each work copy whose branch just landed closes, lifting every
    lock in that copy."""
    from iaso import stages

    path = None
    for line in (_git(root, "worktree", "list", "--porcelain") or "").splitlines():
        if line.startswith("worktree "):
            path = line.removeprefix("worktree ")
        elif line.startswith("branch refs/heads/") and path \
                and line.removeprefix("branch refs/heads/") in merged:
            stages.close(path)


def run_post_merge(root: Path) -> int:
    """``iaso merge-check --hook post-merge``: when git fast-forwarded the default branch,
    run the quick check over what came in; when it holds, put the branch back where it was
    (``git reset --keep``: local changes stay) so nothing held stays recorded (R17). git
    ignores this hook's exit; the lines tell the owner what happened."""
    from iaso.api import open_core
    from iaso.mergedriver.driver import labels_of

    root = Path(root)
    try:  # advisory: never fails the hook
        _withdraw_merged(root)
    except Exception as exc:  # noqa: BLE001 - advisory, but said, not hidden
        print(f"iaso: post-merge question withdrawal skipped: {exc}", file=sys.stderr)
    if (_git(root, "config", "--bool", HOLD_KEY) or "").strip() == "false":
        return _start_landing(root)
    found = fast_forward_of(root)
    if found is None:
        return _start_landing(root)
    before, _after, name = found
    try:
        report = check(open_core(root), fast_forward=found)
    except Exception as exc:  # noqa: BLE001 - a check that cannot run holds (fail closed)
        into = labels_of(root, [])[0]
        report = _with_lines(PremergeReport(
            merging=name, into=into, operation="fast-forward", exit=1,
            unreadable=({"path": "", "line": f"  the check could not run: {exc}"},)))
    for line in report.lines:
        print(line)
    if not report.exit:
        return _start_landing(root, passed=_as_passed(report.unheld))
    action = os.environ.get("GIT_REFLOG_ACTION")     # git merge set it to its own name
    os.environ["GIT_REFLOG_ACTION"] = HELD_MOVE      # so ``held_work`` knows this reset
    try:
        _git(root, "reset", "-q", "--keep", before, check=True)
    except subprocess.CalledProcessError as exc:
        why = (exc.stderr or exc.stdout or "").strip().splitlines()
        print(owner_text.FF_NOT_UNDONE.format(into=report.into, merging=name,
                                              why=why[-1] if why else "git refused"))
    finally:
        if action is None:
            del os.environ["GIT_REFLOG_ACTION"]
        else:
            os.environ["GIT_REFLOG_ACTION"] = action
    return report.exit


def run_post_commit(root: Path) -> int:
    """``iaso merge-check --hook post-commit``: a merge commit made by ``git commit`` (a held
    merge the owner finished) starts the landing job as a ``git merge`` does. ORIG_HEAD is not
    the pre-merge head here, so the first parent is."""
    return _start_landing(Path(root), "HEAD^1")


def _passed_path(root: Path) -> Path:
    return state_dir(root) / "cache" / "merge_passed"


def _as_passed(unheld: Iterable[str]) -> dict[str, Any]:
    """What ``landing.spawn`` is told of a landing its check let through."""
    return {"checked": not unheld, "unheld": tuple(unheld)}


def _note_passed(root: Path, unheld: Iterable[str] = ()) -> None:
    """The tree the merge check just let through, then the checks that could not hold it
    (``PremergeReport.unheld``): only a landing of exactly that tree counts as
    checked at the next push (a switched-off hold or ``--no-verify`` leaves no note). It guards
    against a landing nobody checked, not against forgery: this file and the landing markers
    are plain files in ``.iaso/cache``."""
    tree = (_git(root, "write-tree") or "").strip()
    if tree:
        path = _passed_path(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join((tree, *unheld)), encoding="utf-8")


def _passed(root: Path) -> dict[str, Any]:
    """``_as_passed`` of HEAD, ``{}`` when no check let exactly its tree through."""
    tree = (_git(root, "rev-parse", "HEAD^{tree}") or "").strip()
    try:
        noted, *unheld = _passed_path(root).read_text(encoding="utf-8").split("\n")
    except OSError:
        return {}
    return _as_passed(unheld) if tree and noted == tree else {}


def _start_landing(root: Path, before_ref: str = "ORIG_HEAD",
                   passed: Mapping[str, Any] | None = None) -> int:
    """SR-296: work that landed on the default branch (a merge commit or a fast-forward)
    starts the landing job, detached, so the hook stays within its time limit. ``passed``: a
    fast-forward the check just passed; a merge commit is looked up (``_passed``). Every merge
    gets the whole job, one made with the check's hooks gone too (the owner's answers on SR-286
    and SR-296): that is said here, and the next push judges what no check covered."""
    try:
        here = (_git(root, "symbolic-ref", "--short", "-q", "HEAD") or "").strip()
        if here == default_branch_of(root):
            before = (_git(root, "rev-parse", "-q", "--verify", before_ref) or "").strip()
            head = (_git(root, "rev-parse", "HEAD") or "").strip()
            moved = before and head and before != head
            if moved and _git(root, "merge-base", "--is-ancestor", before, head) is not None:
                from iaso.boundary import landing

                landing.spawn(root, head, before, **(passed or _passed(root)))
                for line in disabled_line(root):
                    print(line)
    except Exception:  # noqa: BLE001 - advisory: never fails the hook
        pass
    return 0


def run_hook(core: Any, hook: str = HOOK) -> int:
    """``iaso merge-check --hook pre-merge-commit`` (or ``prepare-commit-msg``): print the
    report, return its exit."""
    report = check(core, hook=hook)
    for line in report.lines or render(report):
        print(line)
    # into another branch the check is lighter (DEC-271), and its tree can be the one that lands
    # the checks that could not hold it are noted too: a push looks again once one of them can
    if not (report.exit or report.skipped) and report.operation == "merge" \
            and report.into_default:
        try:
            _note_passed(Path(core.root), report.unheld)
        except OSError:   # the landing then counts as unchecked: the next push judges it
            pass
    return report.exit
