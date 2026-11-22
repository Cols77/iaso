"""The testchange job kind (SR-207, report-fba0ba92): a model reads the edit that made a
regressed acceptance test of an approved example pass again, and says whether it was a real,
needed change or made only so the test passes. ``apply`` logs the verdict (``test-change-
verdict``, keyed by the test's changed body); ``verdict`` reads it back. No verdict, a failed
job or a doubtful one keeps the hidden-regression flag. It approves nothing."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from iaso.contracts import Applied, Job, Target
from iaso.understand import files

kind = "testchange"
# report-683650f8 (owner 2026-11-08: old items reach them once through the question tool): a
# flag the judge left standing is put to the owner by the session that lands; "needed" ends it
NEEDED = "The change was needed"
RESTORE = "Not sure: restore the original check"
SCHEMA_ID = "testchange.v1"
VERDICT_KIND = "test-change-verdict"
CONFIDENT = 0.8
DIFF_LIMIT = 12000
HERE = Path(__file__).resolve().parent


def _load_schema() -> Mapping[str, Any]:
    try:
        data = json.loads((HERE / "schemas" / "testchange.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {**data, "id": SCHEMA_ID}


schema: Mapping[str, Any] = _load_schema()


def _git_text(root: Path, *args: str) -> str:
    import subprocess

    try:
        done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=20)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout if done.returncode == 0 else ""


def key_of(core: Any, node: str, failed_in: Any, head: Any, deleted: bool) -> list[str]:
    """What a verdict is about: the test, the failing run, the passing run's commit and the
    test file's current body (a new edit is a new question)."""
    test_file = node.split("::", 1)[0]
    current = "deleted" if deleted else core.hash_target(Target(path=test_file))
    return [node, str(failed_in or ""), str(head or ""), str(current or "")]


def context_of(core: Any, item: Mapping[str, Any], head: str | None) -> str:
    """What the judge reads: each requirement the test verifies with its examples, the runs,
    and the diff of the test file from the body that passed to the current one."""
    from iaso.judgment.common import record_text

    node = str(item["node"])
    test_file = node.split("::", 1)[0]
    index = core.index()
    parts = [f"Acceptance test: {node}",
             f"It passed in run {item.get('passed_in')}, failed in run "
             f"{item.get('failed_in')} (a regression), then the test file was changed "
             f"and it passed in run {item.get('masked_by')}."]
    for record_id, examples in sorted(dict(item.get("requirements") or {}).items()):
        record = index.get(record_id)
        if record is None:
            continue
        parts.append(f"\nRequirement {record_id}: {record_text(record)}")
        for example in record.examples:
            mark = " (verified by this test)" if example.id in examples else ""
            text = example.criterion or (f"given {example.given}, when {example.when}, "
                                         f"then {example.then}")
            parts.append(f"  {example.id}{mark}: {text}")
    base = head or "HEAD"
    root = Path(core.root)
    diff = _git_text(root, "diff", base, "--", test_file)
    if not diff.strip():
        old = _git_text(root, "show", f"{base}:{test_file}")
        diff = f"(no diff from {base}; the earlier body)\n{old}" if old else \
            "(the earlier body is not available)"
    since = f"commit {head}" if head else "its commit is not recorded; diff from HEAD"
    parts.append(f"\nChange to {test_file} since the passing run ({since}):"
                 f"\n{diff[:DIFF_LIMIT]}")
    return "\n".join(parts)


def verdicts(core: Any) -> dict[tuple[str, ...], dict[str, Any]]:
    """Latest verdicts for a verification pass, keyed by the exact test change."""
    from iaso.words import events_of

    found = {}
    for entry in events_of(core, (VERDICT_KIND,)):
        payload = entry.payload
        key = payload.get("key") or ()
        if not isinstance(key, (list, tuple)) or not all(isinstance(part, str) for part in key):
            continue
        probability = float(payload.get("probability") or 0.0)
        found[tuple(key)] = {"real": payload.get("verdict") == "real" and probability >= CONFIDENT,
                             "verdict": payload.get("verdict"), "probability": probability,
                             "reason": str(payload.get("reason") or "")}
    return found


def flag_question(node: str, requirements: Sequence[str]) -> str:
    """The owner's question about one hidden-regression flag, worded from the node and its
    requirements alone, so it has the same key when asked and when the answer is read."""
    return (f"After {node} failed, its test was changed and it passes again (it covers "
            f"{', '.join(sorted(requirements))}). Was the change needed, or made just to pass?")


def flag_key(words: str) -> str | None:
    """The key of ``words`` when they are a flag's question as ``flag_question`` words it,
    else None. The merge check builds these questions (``flag_questions``) and no session's
    question file holds them, so ``iaso question reword`` and the question-answer hook take
    such a key as coverable: one merged question settles every flag it covers
    (report-5f6565d7)."""
    from iaso.understand.judge import question_key

    shape = re.escape(question_key(flag_question("@node@", ["@covers@"])))
    shape = shape.replace("@node@", r"\S.*").replace("@covers@", r"[^()]+")
    key = question_key(words)
    return key if re.fullmatch(shape, key) else None


def flag_questions(core: Any, verification: Mapping[str, Any]) -> list[dict[str, Any]]:
    """One question row per hidden-regression flag a judge left standing (read as made just to
    pass, or real but unsure), in the merge check's ``questions`` shape with the question's
    text and options, for the landing session to ask through the question tool."""
    from iaso.understand.judge import question_key

    index = core.index()
    flags: dict[str, dict[str, Any]] = {}
    for record_id, items in (verification.get("failing") or {}).items():
        for item in items:
            for hidden in item.get("hidden_nodes") or ():
                judge = hidden.get("judge") if isinstance(hidden, Mapping) else None
                if not isinstance(judge, Mapping) or judge.get("pending") or judge.get("real"):
                    continue
                row = flags.setdefault(str(hidden["node"]), {"records": [], "judge": judge})
                if record_id not in row["records"]:
                    row["records"].append(record_id)
    out = []
    for node, row in sorted(flags.items()):
        srs, judge = sorted(row["records"]), row["judge"]
        to_pass = judge.get("verdict") == "to_pass"
        text = flag_question(node, srs)
        read = "made just to pass" if to_pass else "real, but was not sure"
        reason = str(judge.get("reason") or "")
        out.append({"key": question_key(text), "question": text, "records": srs,
                    "titles": [index[i].title for i in srs if i in index],
                    "header": f"the judge read the change as {read}" + (f": {reason}" if reason
                                                                        else ""),
                    "options": [{"label": NEEDED if to_pass else f"{NEEDED} (Recommended)",
                                 "description": "the flag goes and never holds a merge again"},
                                {"label": f"{RESTORE} (Recommended)" if to_pass else RESTORE,
                                 "description": "the flag stays until the original check "
                                                "passes again"}]})
    return out


def owner_needed(answers: Mapping[str, str], node: str, requirements: Sequence[str]) -> bool:
    """The owner answered the flag's question with "needed" (``judge.answers_by_key``)."""
    from iaso.understand.judge import question_key

    answer = answers.get(question_key(flag_question(node, requirements)), "")
    return question_key(answer).startswith(question_key(NEEDED))


def build(core: Any, session: str, **context: Any) -> Job | None:
    item = context.get("item")
    if core is None or not item:
        return None
    head, deleted = context.get("head"), bool(context.get("deleted"))
    return files.make_job(kind, session, SCHEMA_ID, {
        "item": dict(item), "head": head, "deleted": deleted,
        "key": key_of(core, str(item["node"]), item.get("failed_in"), head, deleted),
        "context": context_of(core, item, head)})


def recompute(core: Any, job: Job) -> Mapping[str, Any] | None:
    """Nothing left to read once the test file changed again (a new job asks about that)."""
    inputs = job.inputs
    item, head = inputs.get("item") or {}, inputs.get("head")
    now = key_of(core, str(item.get("node")), item.get("failed_in"), head,
                 bool(inputs.get("deleted")))
    if now != list(inputs.get("key") or []):
        return None
    return {**inputs, "context": context_of(core, item, head)}


def describe(job: Job) -> str:
    return "reading a change to a test"


def enqueue(core: Any, item: Mapping[str, Any], head: str | None,
            deleted: bool) -> dict[str, str] | None:
    """Queue the reading and report an existing failure without rebuilding the job."""
    from iaso.stale import current_session
    from iaso.understand import jobs, queue

    session = current_session(core.root)
    job = build(core, session, item=item, head=head, deleted=deleted)
    if job is None:
        return None
    queue.enqueue(core, job)
    outcome = jobs.result(Path(core.root), session, job.id)
    if outcome is None or outcome.status != "error":
        return None
    return {"judge": outcome.dispatcher or "the judge",
            "reason": outcome.error.message if outcome.error else "it failed"}


def apply(core: Any, job: Job, answer: Mapping[str, Any]) -> Applied:
    from iaso.convert import rewrite_text

    return Applied(job=job.id, entries=({"kind": VERDICT_KIND, "payload": {
        "key": list(job.inputs["key"]), "subject": str(job.inputs["item"]["node"]),
        "verdict": str(answer.get("verdict")),
        "probability": float(answer.get("probability") or 0.0),
        # owner 2026-11-16: a judge quoting a rename diff must not log the old name
        "reason": rewrite_text(str(answer.get("reason") or ""))}},))
