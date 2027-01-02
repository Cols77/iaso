"""The git ``pre-push`` hook (sp3 8, SR-051; installed by default since R17).

``iaso merge-check --install-pre-push`` writes ``pre-push`` in the shared hooks directory
(``git rev-parse --git-path hooks/pre-push``, which honours ``core.hooksPath`` and is shared by
every worktree), running ``<interpreter> -P -m iaso merge-check --hook pre-push``. A hook iaso
did not write is left untouched and reported. ``iaso init`` and ``iaso hooks install`` install
it by default with the quick merge check (R17: the merge hook runs no tests because the single
full suite runs here, at push); ``iaso hooks uninstall`` removes it. ``git push --no-verify``
bypasses it, like any git hook: tamper-evident, not tamper-proof. The hook judges the pushed
range less what the landings in it already checked (``landed``, report-ba903806).
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterable
from pathlib import Path

HOOK_MARKER = "# iaso pre-push hook"
ZERO = "0" * 40     # 64 of them in a SHA-256 repository


class ForeignHookError(RuntimeError):
    """A ``pre-push`` hook iaso did not write exists; it is left untouched."""


def hook_path(root: Path) -> Path:
    from iaso.launcher import repo_hooks_env

    out = subprocess.run(["git", "rev-parse", "--git-path", "hooks/pre-push"], cwd=root,
                         env=repo_hooks_env(), capture_output=True, text=True, check=True,
                         encoding="utf-8")
    path = Path(out.stdout.strip())
    return path if path.is_absolute() else Path(root) / path


TO_URL = ' --push-url "$2"'       # git gives the hook the remote's name and its address
NO_URL = (f"  end the iaso line of your pre-push hook with{TO_URL}: without it iaso cannot ask the "
          "remote whether it already holds what is named here")


def hook_text(interpreter: str) -> str:
    from iaso import launcher

    return (f"#!/bin/sh\n{HOOK_MARKER} (written by `iaso merge-check --install-pre-push`)\n"
            + launcher.git_hook_line(interpreter, "pre-push",
                                     "merge-check --hook pre-push" + TO_URL))


def _is_iaso(path: Path) -> bool:
    try:
        return HOOK_MARKER in path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise ForeignHookError(f"cannot read the existing hook {path}: {exc}") from exc


def install_pre_push_hook(root: Path, interpreter: str) -> Path:
    """Write iaso's pre-push hook (idempotent); a foreign hook raises ``ForeignHookError``."""
    path = hook_path(Path(root))
    if path.exists() and not _is_iaso(path):
        raise ForeignHookError(f"a foreign pre-push hook exists at {path}; left untouched "
                               f"(call `iaso merge-check --hook pre-push{TO_URL}` from it)")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(hook_text(interpreter).encode("utf-8"))
    try:
        path.chmod(0o755)
    except OSError:
        pass
    return path


def refresh_pre_push_hook(root: Path) -> None:
    """An older hook of iaso's does not say which remote the push goes to: it learns to."""
    path = hook_path(Path(root))
    text = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
    if HOOK_MARKER in text and TO_URL not in text:
        path.write_bytes(text.replace("--hook pre-push\n", f"--hook pre-push{TO_URL}\n")
                         .encode("utf-8"))


def uninstall_pre_push_hook(root: Path) -> bool:
    """Remove iaso's pre-push hook; returns False (and leaves it) when it is foreign or
    absent."""
    path = hook_path(Path(root))
    if not path.exists() or not _is_iaso(path):
        return False
    path.unlink()
    return True


def hook_state(root: Path) -> str:
    """``iaso`` | ``non-iaso`` | ``not installed``."""
    try:
        path = hook_path(Path(root))
    except (OSError, subprocess.CalledProcessError):
        return "not installed"
    if not path.exists():
        return "not installed"
    try:
        return "iaso" if _is_iaso(path) else "non-iaso"
    except ForeignHookError:
        return "non-iaso"


def _git(root: Path, *args: str) -> str | None:
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
    return result.stdout.strip() if result.returncode == 0 else None


def hook_bases(root: Path, lines: Iterable[str], default_base: str) -> list[tuple[str, str]]:
    """``[(local ref, base)]`` for every pushed ref (SR-539), HEAD or not.

    git gives ``<local ref> <local sha> <remote ref> <remote sha>`` per line. The base is the
    remote sha; for a new branch, the merge base of the pushed sha with ``default_base``; and
    "" when the remote holds a commit this repository lacks: nothing can be compared, so the
    caller refuses the push (it once compared main with itself). A deleted ref is skipped."""
    out: list[tuple[str, str]] = []
    for line in lines:
        parts = line.rsplit(" ", 3)     # the local ref may hold spaces: ``HEAD^{/a b}``
        if len(parts) < 4:
            continue
        local_ref, local_sha, _remote_ref, remote_sha = parts[:4]
        if not local_sha.strip("0"):
            continue
        base = None
        if remote_sha.strip("0"):
            known = _git(root, "cat-file", "-e", f"{remote_sha}^{{commit}}") is not None
            out.append((local_ref, remote_sha if known else ""))
            continue
        if _git(root, "rev-parse", "--verify", "--quiet", default_base) is not None:
            base = _git(root, "merge-base", default_base, local_sha)
        if base:
            out.append((local_ref, base))
    return out


def owner_bases(root: Path, lines: Iterable[str], default_base: str, tip: str | None
                ) -> list[tuple[str, str, str, tuple[str, ...], tuple[str, ...]]]:
    """``[(local ref, base, pushed sha, starts, landed)]`` to look for owner entries from
    (SR-539): what the remote has, up to what git pushes, whatever the ref names by now. A new
    ref starts where it left the remote's default branch, or from nothing: the local default
    branch proves no entry, iaso saves its log there itself. ``starts``: the commits of that
    default branch the push builds on, whose entries it may not take away; the project's file
    names that branch, so git's own and the usual names count too, at every remote.
    ``landed``: those that may vouch for an entry the push adds. ``tip``: the commit that branch
    holds (``remote_main``), "" for none; None when the hook does not say which remote it is: this
    clone's picture of ``origin`` then vouches, but at a push to the default branch, where git's
    report of it is known (SR-710). A push ``hook_bases`` refuses is left out. shortcut: a
    default branch of another name is known here only from ``origin/HEAD`` or the project's file;
    read that file at the remote's commit if a project has neither."""
    out: list[tuple[str, str, str, tuple[str, ...], tuple[str, ...]]] = []
    remotes = [f"refs/remotes/{r}/" for r in (_git(root, "remote") or "").split("\n") if r]
    named = [(_git(root, "symbolic-ref", "-q", f"{r}HEAD") or "").removeprefix(r) for r in remotes]
    defaults = [d for d in dict.fromkeys((default_base, *named, "main", "master")) if d]
    for line in lines:
        parts = line.rsplit(" ", 3)
        if len(parts) < 4 or not parts[1].strip("0"):
            continue
        local_ref, local_sha, remote_ref, remote_sha = parts[:4]
        left = {r: [sha for d in defaults for sha in _merge_bases(root, r + d, local_sha)]
                for r in remotes}
        to_default = remote_ref.removeprefix("refs/heads/") in defaults
        if tip is None:
            landed = () if to_default else tuple(left.get("refs/remotes/origin/", ()))
        else:
            landed = _merge_bases(root, tip, local_sha)
        starts = tuple(dict.fromkeys((*landed, *(sha for shas in left.values() for sha in shas))))
        if not remote_sha.strip("0"):
            remote_sha = next(iter(landed), tip) or _git(
                root, "hash-object", "-t", "tree", os.devnull) or ""
        elif _git(root, "cat-file", "-e", f"{remote_sha}^{{commit}}") is None:
            continue
        elif to_default:
            starts = tuple(dict.fromkeys((remote_sha, *starts)))    # any branch may be called so
        out.append((local_ref, remote_sha, local_sha, starts, landed))
    return out


def _merge_bases(root: Path, one: str, other: str) -> tuple[str, ...]:
    return tuple((one and _git(root, "merge-base", "--all", one, other) or "").split())


def remote_main(root: Path, url: str, default_base: str) -> tuple[str, str]:
    """``(commit, "")``: what the default branch of the remote at ``url`` holds now, asked of the
    remote, since any program here can move this clone's copy; "" when it has none yet.
    ``("", why)`` when that cannot be known. Its commit is brought here, moving no branch.
    shortcut: the program git connects with (``core.sshCommand``, a proxy) could answer for the
    remote; ask it another way if that is ever used."""
    if _git(root, "ls-remote", "--get-url", url) != url or f"remote.{url}." in (
            _git(root, "config", "--name-only", "--get-regexp", "^remote[.]") or ""):
        return "", ("a git setting here (url.*.insteadOf, or a remote named by its address) could "
                    "answer for the remote: remove it")
    names = ["HEAD", *(f"refs/heads/{b}" for b in dict.fromkeys((default_base, "main", "master")))]
    said = _git(root, "ls-remote", url, *names)
    if said is None:
        return "", ("the remote could not be asked what its default branch holds: push again "
                    "once it can")
    holds = {ref: sha for sha, _, ref in (line.partition("\t") for line in said.split("\n"))}
    tip = next((holds[n] for n in names if n in holds), "")     # HEAD may point nowhere
    here = ("cat-file", "-e", f"{tip}^{{commit}}")
    if tip and _git(root, *here) is None:
        _git(root, "fetch", "-q", "--no-tags", "--no-write-fetch-head", "--refmap=", url, tip)
        if _git(root, *here) is None:
            return "", ("the remote's default branch has commits this clone lacks: `git fetch`, "
                        "then push again")
    return tip, ""
