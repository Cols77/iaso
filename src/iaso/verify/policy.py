"""Failure policy (spec 7.5): the regression rule, exactly as ruling R3.

A failing node is a regression when an earlier ``test-run`` entry recorded the same node id
``passed`` or ``flaky``, whatever happened to its source since. A changed ``test_hash`` adds
the note ``test source changed since the pass`` and never clears the flag. Only a new test
that starts red (a node id with no recorded pass) is exempt: it is ``not yet passing``, never
a regression, and never interrupts.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

NOTE_CHANGED = "test source changed since the pass"


def is_regression(index: Mapping[str, Any], node_id: str) -> bool:
    entry = index.get("nodes", {}).get(node_id) or {}
    last = entry.get("last") or {}
    return last.get("outcome") == "failed" and entry.get("last_pass") is not None


def pass_run(index: Mapping[str, Any], node_id: str) -> str | None:
    entry = index.get("nodes", {}).get(node_id) or {}
    last_pass = entry.get("last_pass") or {}
    return last_pass.get("run_id")


def regression_instruction(node_id: str, run_id: str | None, test_changed: bool) -> str:
    """The trigger-3 instruction (spec 6.4), with the note when the test source changed."""
    note = f" ({NOTE_CHANGED})" if test_changed else ""
    return (f"iaso: regression: {node_id} passed in run {run_id or '?'} and now fails{note}. "
            "Tell the owner, with a read-back, and ask how to proceed.")


def same_tree(before: Mapping[str, Any], after: Mapping[str, Any], env_before: str,
              env_after: str) -> bool:
    """Whether a flaky rerun may run: tree identity and env key unchanged (spec 7.5)."""
    return (before.get("head_tree") == after.get("head_tree")
            and before.get("dirty") == after.get("dirty") and env_before == env_after)


# -- owner waiver (VS6) -------------------------------------------------------------------

DIGEST_RE = r"^sha256:[0-9a-f]{64}$"


class WaiverRefused(PermissionError):
    """A waiver attempted under the agent session marker (exit 3)."""


def current_diff_digest(root: Any) -> str:
    """sha256 of ``git diff HEAD`` (the working tree's change against the last commit)."""
    import subprocess

    from iaso import gitrun
    from iaso.normalize import sha256_bytes

    out = gitrun.run(["git", "diff", "HEAD", "--no-color", "--no-ext-diff",
                      "--no-textconv"], cwd=root, capture_output=True, timeout=30,
                     stdin=subprocess.DEVNULL)
    return sha256_bytes(out.stdout.replace(b"\r\n", b"\n"))


def range_digest(root: Any, fork: str) -> str:
    """sha256 of ``git diff <fork>`` plus the untracked files, outside ``.iaso/``: the change
    a merge-boundary waiver covers (iaso's own records and logs are left out, so recording
    the waiver does not move the digest it pins; any other edit does)."""
    import subprocess
    from pathlib import Path

    from iaso import gitrun
    from iaso.normalize import file_digest, sha256_bytes

    out = gitrun.run(["git", "diff", fork, "--no-color", "--no-ext-diff",
                      "--no-textconv", "--", ".", ":(exclude).iaso"], cwd=root,
                     capture_output=True, timeout=30,
                     stdin=subprocess.DEVNULL)
    others = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", "-z", "--",
                             ".", ":(exclude).iaso"], cwd=root,
                            capture_output=True,
                            timeout=30, stdin=subprocess.DEVNULL)
    parts = [out.stdout.replace(b"\r\n", b"\n")]
    for rel in sorted(p for p in others.stdout.decode("utf-8", "replace").split("\0") if p):
        try:
            digest = file_digest(Path(root) / rel)
        except OSError:
            digest = "unreadable"
        parts.append(f"\0{rel}\0{digest}".encode())
    return sha256_bytes(b"".join(parts))


def tree_digest(root: Any, tree: str | None) -> str | None:
    """The digest that pins the code of git tree ``tree`` (everything outside ``.iaso/``), or
    None when git cannot read it. A merge-boundary waiver also pins this (report-bfc940e8):
    ``range_digest`` reads one checkout's working files against one base, so the digest a
    branch's worktree pinned never matched the one the main checkout's merge hook computed
    once main had moved or either checkout held a file of its own. The merged tree is the
    same wherever it is computed, and any edit to what is merged changes it."""
    import subprocess

    from iaso.normalize import sha256_bytes

    if not tree:
        return None
    out = subprocess.run(["git", "ls-tree", tree], cwd=root, capture_output=True, timeout=30,
                         stdin=subprocess.DEVNULL)
    if out.returncode != 0:
        return None
    rows = [row for row in out.stdout.split(b"\n")
            if row and row.split(b"\t", 1)[-1] != b".iaso"]
    return sha256_bytes(b"merged-tree\0" + b"\n".join(rows))


def index_digest(root: Any) -> str | None:
    """``tree_digest`` of what the index holds: the staged result during a merge, the commit
    after a fast-forward. None while a conflict is open."""
    import subprocess

    from iaso import gitrun

    out = gitrun.run(["git", "write-tree"], cwd=root, capture_output=True, text=True,
                     timeout=30, stdin=subprocess.DEVNULL)
    return tree_digest(root, out.stdout.strip()) if out.returncode == 0 else None


def merged_digests(root: Any, other: str) -> list[str]:
    """``tree_digest`` of what merging ``other`` and HEAD gives, computed without touching
    the checkout (``git merge-tree``), plus the index's while that merge is already staged
    here. Empty when the two conflict or git is too old to tell."""
    import subprocess

    found = []
    out = subprocess.run(["git", "merge-tree", "--write-tree", other, "HEAD"], cwd=root,
                         capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    if out.returncode == 0 and out.stdout.strip():
        found.append(tree_digest(root, out.stdout.split()[0]))
    staged = subprocess.run(["git", "rev-parse", "-q", "--verify", "MERGE_HEAD"], cwd=root,
                            capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
    if staged.returncode == 0:
        found.append(index_digest(root))
    return sorted({d for d in found if d})


def waived(core: Any, *digests: str | None) -> bool:
    """Whether an owner waiver pins one of ``digests``: written outside the agent session
    marker (``iaso tests waive``), or by the question-answer hook from the owner's WAIVE
    answer to the question ``ask_waiver`` filed (SR-254 EX-11, as a proof's yes is: DEC-257).
    A waiver logged in another checkout of this repository counts (report-bfc940e8): the owner
    answers in the branch's worktree and the merge is checked in the main checkout."""
    from iaso import ownerstore
    from iaso.log import waivers_of_other_checkouts

    wanted = {d for d in digests if d}
    if not wanted:
        return False
    for entry in (*core.events(), *waivers_of_other_checkouts(core.paths)):
        if (entry.kind == "waiver"
                and (entry.marker == "none" or entry.payload.get("via") == "question-tool")
                and entry.payload.get("by") == "owner"
                and ownerstore.holds(core.paths.root, entry)    # SR-537
                and wanted & {entry.payload.get("diff_digest"),
                              *(entry.payload.get("also") or ())}):
            return True
    return False


# SR-254 EX-11: the run-or-waive question the agent asks once through the question tool
WAIVE = "Waive it for this exact change"
RUN = "Run the full suite now"
WAIVER_QUESTIONS_FILE = "waiver_questions.json"


WAIVER_OPTIONS = [
    {"label": RUN, "description": "the merge waits until a full run passes"},
    {"label": WAIVE, "description": "the merge goes ahead without the full run; any later edit "
     "brings this question back"}]


def waiver_question(core: Any, digest: Any, also: Any) -> str:
    """The run-or-waive question about the change with these digests, which its code stands for:
    a waiver covers what the owner was shown, never what the file the agent can write says."""
    from iaso.normalize import canonical_json, sha256_bytes
    from iaso.verify import open_verify

    reasons = ", ".join(open_verify(core).full_pending().reasons) or "the full run is pending"
    code = sha256_bytes(canonical_json([digest, *also])).removeprefix("sha256:")[:12]
    return (f"The full test suite has not run on this change ({reasons}). Run it now, or waive "
            f"it for this exact change [{code}]?")


def ask_waiver(core: Any, base: str, session: str) -> dict[str, Any]:
    """File the owner's run-or-waive question for the change from the merge base of ``base``
    as a pending ``{key, diff_digest}`` in the session's ``waiver_questions.json`` and return
    the question-tool JSON; the question-answer hook turns a WAIVE answer into the owner's
    ``waiver`` of that digest (any later edit moves the digest, so it no longer counts)."""
    import subprocess

    from iaso.understand import files
    from iaso.understand.judge import question_key

    fork = subprocess.run(["git", "merge-base", base, "HEAD"], cwd=core.root,
                          capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if fork.returncode != 0:
        raise ValueError(f"cannot find the merge base of {base} and HEAD")
    digest = range_digest(core.root, fork.stdout.strip())
    also = merged_digests(core.root, base)
    question = waiver_question(core, digest, also)
    key = question_key(question)
    path = files.session_dir(core.root, session) / WAIVER_QUESTIONS_FILE
    raw = files.read_json(path)
    kept = [q for q in raw if isinstance(q, dict) and q.get("key") != key] \
        if isinstance(raw, list) else []
    files.write_json_atomic(path, [*kept, {"key": key, "diff_digest": digest,
                                           "also": also}])
    return {"questions": [{
        "question": question, "header": "Full run", "multiSelect": False,
        "options": WAIVER_OPTIONS}]}


def waive(core: Any, diff_digest: str, reason: str, also: Any = ()) -> Any:
    """Append the owner's ``waiver`` event pinned to ``diff_digest``; refused under the
    agent session marker and outside an interactive terminal (``approvals.require_owner``).
    Using it in place of a full rerun belongs to sub-project 3."""
    from iaso.approvals import Refused, require_owner

    try:
        require_owner("tests waive", f"waive the full run for diff {diff_digest[:19]} "
                      f"({reason}), as yourself (by: owner)?")
    except Refused as exc:
        raise WaiverRefused(str(exc)) from exc
    payload = {"diff_digest": diff_digest, "reason": reason, "by": "owner"}
    if also:
        payload["also"] = sorted(also)   # the merged tree's digests (``merged_digests``)
    return core.log_append("events", "waiver", payload)
