"""Score an arm's round on its committed main (SR-488), beside the working-tree score.

From a round folder's snapshots (``app-before.tar``, ``app-after.tar``, both with ``.git``):
refs/heads/main at the start and the end; ``main.tar``, a clean checkout of the final committed
main (``git archive``: tracked files only, no working-tree edits, no half-done merge); and the
same external verifier run on it (``verifier-main/``). The working-tree (candidate) score is
the one already in ``verifier/`` and is kept as it is. No model is called.

    python -m bench.hermes.score ROUND_DIR --round N --verifier 'bash VERIFY {round} {tar} {out}'
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import tarfile
import tempfile
from pathlib import Path
from typing import Any

from bench.hermes.policy import CATCH_ALL


def _git_dir(app_tar: Path, into: Path) -> Path:
    """Only the repository's own .git/ folder; a .git file pointing elsewhere (gitdir:) is
    refused, never followed."""
    with tarfile.open(app_tar) as tar:
        members = [m for m in tar.getmembers()
                   if m.name.removeprefix("./").startswith(".git/")]
        tar.extractall(into, members=members, filter="data")
    return into


def _git(root: Path, *args: str, **kw: Any) -> subprocess.CompletedProcess:
    """git on the agent's snapshot: none of the agent's config, hooks or environment applies."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
                           "-C", str(root), *args], env=env, check=False, **kw)


def main_ref(app_tar: Path) -> str | None:
    with tempfile.TemporaryDirectory() as tmp:
        root = _git_dir(app_tar, Path(tmp))
        got = _git(root, "rev-parse", "--verify", "-q", "refs/heads/main",
                   capture_output=True, text=True)
        return got.stdout.strip() or None


def main_tar(app_tar: Path, out: Path) -> str | None:
    """Write the clean checkout of refs/heads/main as a tar; its commit, or None."""
    with tempfile.TemporaryDirectory() as tmp:
        root = _git_dir(app_tar, Path(tmp))
        sha = main_ref(app_tar)
        if sha is None:
            return None
        with out.open("wb") as fh:
            if _git(root, "archive", "--format=tar", sha, stdout=fh).returncode:
                return None
        return sha


def _reward(folder: Path) -> float | None:
    try:
        return float((folder / "reward.txt").read_text().strip())
    except (OSError, ValueError):
        return None


def _cases(folder: Path) -> dict[str, int]:
    """The verifier's case counts (CASE_SUMMARY_BY_TYPE lines), when it printed them."""
    total = ok = 0
    try:
        lines = (folder / "stdout.log").read_text().splitlines()
    except OSError:
        return {}
    for line in lines:
        if line.startswith("CASE_SUMMARY_BY_TYPE"):
            f = dict(p.split("=", 1) for p in line.split()[1:] if "=" in p)
            total += int(f.get("total_cases", 0))
            ok += int(f.get("success_count", 0))
    return {"passed": ok, "total": total} if total else {}


def _catch_alls(folder: Path) -> list[str] | None:
    """The questions the scripted owner answered with the policy's catch-all (SR-526), so a
    report shows them beside the round's score; None when the attempt record cannot be read."""
    try:
        asked = json.loads((folder / "attempt.json").read_text()).get("questions", [])
        return [str(q.get("question", "")) for q in asked if q.get("rule") == CATCH_ALL]
    except (OSError, ValueError, AttributeError):
        return None


def _quote(path: Path) -> str:
    """One path as a shell word: cmd.exe knows no single quotes."""
    return subprocess.list2cmdline([str(path)]) if os.name == "nt" else shlex.quote(str(path))


def score(round_dir: Path, round_n: int, verifier: str | None) -> dict[str, Any]:
    round_dir = Path(round_dir)
    after = round_dir / "app-after.tar"
    start, end = main_ref(round_dir / "app-before.tar"), main_ref(after)
    clean = round_dir / "main.tar"
    committed = main_tar(after, clean)
    out = {"main_start": start, "main_end": end, "main_moved": bool(end) and end != start,
           "candidate": {"reward": _reward(round_dir / "verifier"),
                         **_cases(round_dir / "verifier")},
           "committed": {"commit": committed}}
    if verifier and committed:
        target = round_dir / "verifier-main"
        cmd = verifier.format(round=round_n, tar=_quote(clean), out=_quote(target))
        done = subprocess.run(cmd, shell=True, capture_output=True, text=True, check=False)
        out["committed"].update(reward=_reward(target), **_cases(target),
                                verifier_exit=done.returncode)
    out["catch_all_answers"] = _catch_alls(round_dir)
    (round_dir / "score.json").write_text(json.dumps(out, indent=2) + "\n")
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="score a round on its committed main")
    p.add_argument("round_dir", type=Path)
    p.add_argument("--round", type=int, required=True)
    p.add_argument("--verifier", help="command with {round} {tar} {out}; none: refs only")
    a = p.parse_args(argv)
    print(json.dumps(score(a.round_dir, a.round, a.verifier)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
