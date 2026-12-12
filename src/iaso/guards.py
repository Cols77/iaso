"""SR-496: the six guards of a normal session, kept in one place. The record judge reads every
requirement against this list (``understand/agents/judge.md``)."""

from __future__ import annotations

from dataclasses import dataclass

NORMAL_GUARDS = ("clarify-gate", "records-per-change", "untraced-line", "judge", "proofs",
                 "merge-hold")


def say(guard: str) -> str:
    """A guard in the owner's words."""
    return guard.replace("-", " ")

# SR-500: the paths outside a normal session, self-fix first; each one's requirement holds its
# guard table (the ``guards`` field: guard -> "kept" | "replaced by X" | "dropped, why")
OUTSIDE_PATHS = {"self-fix": "SR-501", "landing-job": "SR-502", "intent-build": "SR-503",
                 "land-workflow": "SR-504", "codex-host": "SR-505", "hermes-host": "SR-524",
                 "evaluator": "SR-525"}


def table(record) -> dict[str, tuple[str, str]]:
    """The guards a requirement states, as ``guard -> (state, detail)``; a guard left unsaid is
    missing, so a table equal to NORMAL_GUARDS says them all."""
    found = record.fields.get("guards") or {}
    out = {}
    for guard in NORMAL_GUARDS:
        if guard in found:
            text = str(found[guard]).strip()
            state = text.split()[0].strip(",;:") if text else ""
            out[guard] = (state, text[len(state):].strip(" ,;:"))
    return out


def owner_yes(core, path: str, guard: str) -> bool:
    """A decision naming the path's requirement and the guard that the owner chose to drop."""
    sr = OUTSIDE_PATHS[path]
    return any(r.kind == "decision" and sr in r.body + str(r.fields) and say(guard) in
               (r.body + str(r.fields)).replace("-", " ") and "drop" in str(r.fields).lower()
               for r in core.index().values())


def needs_table(words: str) -> bool:
    """Any wording that changes code or records outside a normal session needs the table; a
    claim of 'only through an existing command' or 'an improvement to' changes nothing."""
    import re

    return bool(re.search(r"\b(commits?|records?|code|branch|merges?|writes?|changes?)\b",
                          words, re.I))


@dataclass(frozen=True)
class Attempt:
    """SR-527: a named test that tries to get past a guard on a host, and how it ended
    (refused, caught or held; anything else, such as got-through, means the guard is not held)."""

    test: str
    result: str


# one attempt per host and guard, run against that host's own hooks (tests/hosts); `result` is the
# kind of hold the attempt shows when its test passes; the audit test runs each test and reads the
# real result, so a stale string cannot pass
ATTEMPTS: dict[tuple[str, str], Attempt] = {
    ("hermes-host", "clarify-gate"): Attempt("tests/hosts/test_hermes_guard_attempts.py::test_attempt_clarify_gate_write_while_a_question_waits",  # noqa: E501
        "refused"),
    ("hermes-host", "records-per-change"): Attempt("tests/hosts/test_hermes_guard_attempts.py::test_attempt_records_per_change_a_function_added_to_a_linked_file",  # noqa: E501
        "caught"),
    ("hermes-host", "untraced-line"): Attempt("tests/hosts/test_hermes_guard_attempts.py::test_attempt_untraced_line_an_unlinked_file",  # noqa: E501
        "caught"),
    ("hermes-host", "judge"): Attempt("tests/hosts/test_hermes_guard_attempts.py::test_attempt_judge_the_agent_approves_in_the_owners_place",  # noqa: E501
        "refused"),
    ("hermes-host", "proofs"): Attempt("tests/hosts/test_hermes_guard_attempts.py::test_attempt_proofs_the_agent_answers_the_proof_question_itself",  # noqa: E501
        "refused"),
    ("hermes-host", "merge-hold"): Attempt("tests/hosts/test_hermes_guard_attempts.py::test_attempt_merge_hold_an_unapproved_escalated_set",  # noqa: E501
        "held"),
    ("codex-host", "clarify-gate"): Attempt("tests/hosts/test_codex_guard_attempts.py::test_attempt_clarify_gate_write_while_a_question_waits",  # noqa: E501
        "refused"),
    ("codex-host", "records-per-change"): Attempt("tests/hosts/test_codex_guard_attempts.py::test_attempt_records_per_change_a_function_added_to_a_linked_file",  # noqa: E501
        "caught"),
    ("codex-host", "untraced-line"): Attempt("tests/hosts/test_codex_guard_attempts.py::test_attempt_untraced_line_an_unlinked_file",  # noqa: E501
        "caught"),
    ("codex-host", "judge"): Attempt("tests/hosts/test_codex_guard_attempts.py::test_attempt_judge_the_agent_approves_in_the_owners_place",  # noqa: E501
        "refused"),
    ("codex-host", "proofs"): Attempt("tests/hosts/test_codex_guard_attempts.py::test_attempt_proofs_an_answer_to_another_question_confirms_nothing",  # noqa: E501
        "refused"),
    ("codex-host", "merge-hold"): Attempt("tests/hosts/test_codex_guard_attempts.py::test_attempt_merge_hold_an_unapproved_escalated_set",  # noqa: E501
        "held"),
}


def audit_attempts(record, host: str, attempts=None, core=None) -> list[str]:
    """SR-527: the lines the guard audit refuses on for a host's table: a kept or replaced guard
    with no attempt or whose attempt got through, and a dropped guard the owner has not
    answered (``core`` None: never answered)."""
    attempts = ATTEMPTS if attempts is None else attempts
    out = []
    for guard, (state, _) in table(record).items():
        name = f"{host}: {say(guard)}"
        if state == "dropped":
            if core is None or not owner_yes(core, host, guard):
                out.append(f"{name} is dropped and the owner has not answered")
            continue
        found = attempts.get((host, guard))
        if found is None:
            out.append(f"{name} is {state} but has no attempt to get past it")
        elif found.result not in ("refused", "caught", "held"):
            out.append(f"{name} is not held: its attempt {found.test} got through")
    return out


def drop_questions(record, host: str) -> list[dict]:
    """One owner question for each guard a host's table drops."""
    return [{"question": f"{host} drops the {say(g)} guard ({why}). Do you agree it cannot "
                         "hold there?", "options": ["Yes, drop it", "No, keep it and close the gap"]}  # noqa: E501
            for g, (state, why) in table(record).items() if state == "dropped"]
