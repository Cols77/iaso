"""The testchange job kind (SR-207, report-fba0ba92): a model reads the edit that made a
regressed acceptance test of an approved example pass again, and says whether it was a real,
needed change or made only so the test passes. ``apply`` logs the verdict (``test-change-
verdict``, keyed by the test's changed body); ``verdicts`` reads it back. It approves nothing.

report-4901add3 (owner 2026-11-24): no flag is put to the owner. ``cascade`` decides: a level
that is unsure hands the change one level up (owner rule of 2026-11-16), and the last level's
reading stands. Only a confident "real, needed" ends the flag; anything else is work
(``WORK``) the flag holds the merge on, as a failing test, until the original check is
restored or the requirement change that made the edit needed is shown; each is read again."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from iaso.contracts import Applied, DispatchError, Job, NoModel, Target
from iaso.understand import files

kind = "testchange"
# what a flag the cascade did not clear asks of the landing or build workflow; never the owner
WORK = ("restore the original check, or show the requirement change that made the edit "
        "needed (change the requirement first, then the test in a commit naming it)")
# until 2026-11-24 a flag was put to the owner at a landing (report-683650f8); an answer
# given then still stands (``owner_needed``), and none is asked any more
_EARLIER_NEEDED = "The change was needed"
SCHEMA_ID = "testchange.v1"
VERDICT_KIND = "test-change-verdict"
CONFIDENT = 0.8
DIFF_LIMIT = 12000
LEAD_LINES = 5            # kept above a test's own line in a cut hunk: its decorators
COMMITS_LIMIT = 12       # commits that changed the test, newest first
NAMED_LIMIT = 12         # records those commits name
RECORD_LIMIT = 1500      # characters of one named record
_RECORD_ID = re.compile(r"\b[A-Z]{2,6}-\d+\b")
HERE = Path(__file__).resolve().parent


def _load_schema() -> Mapping[str, Any]:
    try:
        data = json.loads((HERE / "schemas" / "testchange.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {**data, "id": SCHEMA_ID}


schema: Mapping[str, Any] = _load_schema()


def __getattr__(name: str) -> Any:
    """``Waiting``: what the worker catches around a kind's ``cascade``. Read on demand, so a
    hook that only reads verdicts does not load the judge."""
    if name == "Waiting":
        from iaso.understand.verdict import Waiting

        return Waiting
    raise AttributeError(name)


def _git_text(root: Path, *args: str) -> str:
    import subprocess

    from iaso import gitrun

    try:
        done = gitrun.run(["git", *args], cwd=root, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=20)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout if done.returncode == 0 else ""


def key_of(core: Any, node: str, failed_in: Any, head: Any) -> list[str]:
    """What a verdict is about: the test, the failing run, the passing run's commit and the
    test file's current body (a new edit is a new question, for a deleted test too: the
    restored check may now sit in the file)."""
    current = core.hash_target(Target(path=node.split("::", 1)[0]))
    return [node, str(failed_in or ""), str(head or ""), str(current or "")]


def commits_of(root: Path, test_file: str, head: str | None) -> list[dict[str, Any]]:
    """The commits that changed ``test_file`` since the passing run's commit (the latest few
    when it is not recorded), newest first: ``{commit, message, records}``, ``records`` the
    record ids the message or its trailers name. The judge reads why the test was edited from
    them, not only from the requirements the test is linked to (report-4901add3)."""
    span = [f"{head}..HEAD"] if head else ["-n", "5", "HEAD"]
    out = _git_text(root, "log", f"--max-count={COMMITS_LIMIT}", "--format=%H%x1f%B%x1e",
                    *span, "--", test_file)
    found = []
    for chunk in out.split("\x1e"):
        commit, _, body = chunk.strip().partition("\x1f")
        if not commit:
            continue
        message = " | ".join(line.strip() for line in body.splitlines() if line.strip())
        found.append({"commit": commit, "message": message[:400],
                      "records": list(dict.fromkeys(_RECORD_ID.findall(body)))})
    return found


def _cut(diff: str, node: str) -> str:
    """``diff`` within ``DIFF_LIMIT``, the hunks that name the judged test first. When those
    alone are too long (a whole file deleted or rewritten is one hunk), the parts that start at
    the test's own lines, the removed and the added one each with a share of the limit."""
    if len(diff) <= DIFF_LIMIT:
        return diff
    name = rf"\b{re.escape(node.split('[', 1)[0].rsplit('::', 1)[-1])}\b"
    head, *hunks = re.split(r"(?m)^(?=@@ )", diff)
    own = "".join(hunk for hunk in hunks if re.search(name, hunk))
    rest = "".join(hunk for hunk in hunks if not re.search(name, hunk))
    if own and len(head) + len(own) > DIFF_LIMIT:
        lines = own.splitlines(keepends=True)
        at = [n for n, line in enumerate(lines) if re.search(rf"\bdef {name}", line)] \
            or [n for n, line in enumerate(lines) if re.search(name, line)][:1]
        starts = [max(0, n - LEAD_LINES) for n in at]
        room = (DIFF_LIMIT - len(head)) // len(at)
        own = "".join(("[...]\n" + "".join(lines[start:end]))[:room]
                      for start, end in zip(starts, [*starts[1:], None], strict=True))
    return (head + own + rest)[:DIFF_LIMIT]


def context_of(core: Any, item: Mapping[str, Any], head: str | None) -> str:
    """What the judge reads: each requirement the test verifies with its examples, the runs,
    the diff of the test file from the body that passed to the current one, the commits that
    made that change and the records those commits name."""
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
    diff = _git_text(root, "diff", "--no-ext-diff", "--no-textconv", base, "--", test_file)
    if not diff.strip():
        old = _git_text(root, "show", f"{base}:{test_file}")
        diff = f"(no diff from {base}; the earlier body)\n{old}" if old else \
            "(the earlier body is not available)"
    since = f"commit {head}" if head else "its commit is not recorded; diff from HEAD"
    parts.append(f"\nChange to {test_file} since the passing run ({since}):"
                 f"\n{_cut(diff, node)}")
    commits = commits_of(root, test_file, head)
    if commits:
        parts.append(f"\nCommits that changed {test_file} since the passing run, newest first:")
        parts += [f"  {c['commit'][:9]} {c['message']}" for c in commits]
    shown = set(dict(item.get("requirements") or {}))
    named = [i for c in commits for i in c["records"] if i in index and i not in shown]
    for record_id in list(dict.fromkeys(named))[:NAMED_LIMIT]:
        parts.append(f"\nNamed by those commits, {record_id}: "
                     f"{record_text(index[record_id])[:RECORD_LIMIT]}")
    return "\n".join(parts)


def state_of(core: Any, item: Mapping[str, Any]) -> str:
    """What the requirements the test verifies say now, as one digest: a reading that left
    the flag standing is made again when one of them changes (the requirement change shown)."""
    import hashlib

    from iaso.judgment.common import record_text

    index = core.index()
    texts = [f"{i}\n{record_text(index[i])}"
             for i in sorted(dict(item.get("requirements") or {})) if i in index]
    return hashlib.sha256("\n\n".join(texts).encode("utf-8")).hexdigest()[:16]


def levels_from(core: Any, start: Any = None) -> list[str]:
    """SR-389: the levels the cascade asks in turn, smallest first: from ``start``, else from
    ``understand.model`` (a model name that is no level is asked first and counts as sonnet),
    up to the largest."""
    from iaso.config import LEVELS

    first = str(start or core.config.understand.model)
    if first in LEVELS:
        return list(LEVELS[LEVELS.index(first):])
    return [first, *LEVELS[2:]]


def cascade(core: Any, job: Job, *, system: str, schema: Mapping[str, Any],
            guard: Any = None, **_: Any) -> Any:
    """Who reads the change (report-4901add3): the first level, and while the answer is
    unsure (below ``CONFIDENT``) the next level up; the last level's answer stands. The
    answer carries the ``level`` that gave it. A level that cannot be reached fails the job
    (the flag stays, the job is tried again); the owner is never asked."""
    from iaso.understand import dispatch
    from iaso.understand.verdict import Cascaded

    user = json.dumps(job.inputs, ensure_ascii=False, sort_keys=True, indent=1)
    levels = levels_from(core, job.inputs.get("start"))
    for n, level in enumerate(levels):
        try:
            dispatcher = dispatch.configured(core, model=level)
        except NoModel as exc:
            raise DispatchError("dispatch", str(exc)) from exc
        gap = dispatcher.available()
        if gap:
            raise DispatchError("dispatch", gap)
        name = dispatcher.name
        if guard is not None:
            dispatcher = dispatch.Unlocked(dispatcher, guard)
        answer = dict(dispatcher.run(job, system=system, user=user, schema=schema,
                                     on_step=lambda text: None))
        try:
            sure = float(answer.get("probability") or 0.0) >= CONFIDENT
        except (TypeError, ValueError):
            sure = False
        if sure or n == len(levels) - 1:
            return Cascaded({**answer, "level": level}, f"{name}:{level}")
    raise DispatchError("dispatch", "no level to ask")   # levels_from is never empty


def verdicts(core: Any) -> dict[tuple[str, ...], dict[str, Any]]:
    """Latest verdicts for a verification pass, keyed by the exact test change. ``real`` only
    on a confident "real, needed"; ``final`` when the cascade ended on the reading (one logged
    before the cascade and unsure is not: ``again``); a final reading that is not ``real``
    carries the ``work`` the flag holds on."""
    from iaso import ownerstore
    from iaso.words import events_of

    found = {}
    entries = events_of(core, (VERDICT_KIND,))
    own = {e.name for e in ownerstore.counted(
        core.root, [e for e in entries if e.payload.get("verdict") == "real"])}
    for entry in entries:
        payload = entry.payload
        key = payload.get("key") or ()
        if not isinstance(key, (list, tuple)) or not all(isinstance(part, str) for part in key):
            continue
        probability = float(payload.get("probability") or 0.0)
        real = payload.get("verdict") == "real" and probability >= CONFIDENT
        if real and entry.name not in own:
            continue        # nothing shows the judge wrote it: the change is read again
        final = bool(payload.get("final")) or probability >= CONFIDENT
        found[tuple(key)] = {"real": real, "verdict": payload.get("verdict"),
                             "probability": probability, "final": final,
                             "level": str(payload.get("level") or ""),
                             "state": str(payload.get("state") or ""),
                             "reason": str(payload.get("reason") or ""),
                             **({} if real or not final else {"work": WORK})}
    return found


def again(core: Any, item: Mapping[str, Any], found: Mapping[str, Any]) -> str | None:
    """The level a logged reading that left the flag standing is made again from, else None:
    one level above the first when the reading was unsure and no level above it has read the
    change, the first level when a requirement the test verifies changed since the reading."""
    if found.get("real"):
        return None
    levels = levels_from(core)
    if not found.get("final"):
        return levels[min(1, len(levels) - 1)]
    if found.get("state") and found["state"] != state_of(core, item):
        return levels[0]
    return None


def flag_question(node: str, requirements: Sequence[str]) -> str:
    """The question a flag was put to the owner with until 2026-11-24 (report-683650f8).
    Nothing asks it any more (report-4901add3); ``owner_needed`` reads the answers given."""
    return (f"After {node} failed, its test was changed and it passes again (it covers "
            f"{', '.join(sorted(requirements))}). Was the change needed, or made just to pass?")


def owner_needed(answers: Mapping[str, str], node: str, requirements: Sequence[str]) -> bool:
    """The owner answered the flag's earlier question with "needed" (``judge.answers_by_key``):
    an answer given while flags were still asked stands. No new one can be given."""
    from iaso.understand.judge import question_key

    answer = answers.get(question_key(flag_question(node, requirements)), "")
    return question_key(answer).startswith(question_key(_EARLIER_NEEDED))


def build(core: Any, session: str, **context: Any) -> Job | None:
    item = context.get("item")
    if core is None or not item:
        return None
    head, deleted = context.get("head"), bool(context.get("deleted"))
    start = context.get("start")
    return files.make_job(kind, session, SCHEMA_ID, {
        "item": dict(item), "head": head, "deleted": deleted,
        "key": key_of(core, str(item["node"]), item.get("failed_in"), head),
        "state": state_of(core, item), **({"start": str(start)} if start else {}),
        "context": context_of(core, item, head)})


def recompute(core: Any, job: Job) -> Mapping[str, Any] | None:
    """Nothing left to read once the test file changed again (a new job asks about that)."""
    inputs = job.inputs
    item, head = inputs.get("item") or {}, inputs.get("head")
    now = key_of(core, str(item.get("node")), item.get("failed_in"), head)
    if now != list(inputs.get("key") or []):
        return None
    # only what ``build`` writes: whatever else a job file holds would reach the model as fact
    kept = {k: inputs[k] for k in ("item", "head", "deleted", "key", "start") if k in inputs}
    return {**kept, "state": state_of(core, item), "context": context_of(core, item, head)}


def describe(job: Job) -> str:
    return "reading a change to a test"


def enqueue(core: Any, item: Mapping[str, Any], head: str | None,
            deleted: bool, start: str | None = None) -> dict[str, str] | None:
    """Queue the reading and report an existing failure without rebuilding the job. ``start``:
    the level the cascade begins at, for a reading made again (``again``)."""
    from iaso.stale import current_session
    from iaso.understand import jobs, queue

    session = current_session(core.root)
    job = build(core, session, item=item, head=head, deleted=deleted, start=start)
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
        # the cascade ended on this reading: no level above it is asked about the same change
        "final": True, "level": str(answer.get("level") or ""),
        "state": str(job.inputs.get("state") or ""),
        # owner 2026-11-16: a judge quoting a rename diff must not log the old name
        "reason": rewrite_text(str(answer.get("reason") or ""))}},))
