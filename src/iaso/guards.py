"""SR-496: the six guards of a normal session, kept in one place. The record judge reads every
requirement against this list (``understand/agents/judge.md``)."""

from __future__ import annotations

from dataclasses import dataclass

NORMAL_GUARDS = ("clarify-gate", "records-per-change", "untraced-line", "judge", "proofs",
                 "merge-hold")


def say(guard: str) -> str:
    """A guard in the owner's words."""
    return guard.replace("-", " ")


# shortcut: a word near each guard, not its meaning; read it with a model when one is missed
_SAID = {"clarify-gate": r"clarif|\bgate", "records-per-change": r"\b(per|each|every)[ -]change",
         "untraced-line": r"untraced|unlinked|no requirement", "judge": r"\bjudg",
         "proofs": r"\bproofs?\b|shown working", "merge-hold": r"\bmerg|\bland"}


def stated(guard: str, text: str) -> bool:
    """Whether a requirement saying ``text`` speaks of ``guard``; any name but the six of a normal
    session is the requirement's own. 2027-01-02: the judge asked for an attempt at a guard the
    requirement never spoke of, another one at each reading, so it could not be finished."""
    import re

    return guard not in _SAID or bool(re.search(_SAID[guard], text, re.I))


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


STATES = ("kept", "replaced", "dropped")


def missing(record) -> list[str]:
    """The guards a requirement's table does not state as kept, replaced or dropped."""
    said = table(record) if record is not None else {}
    return [g for g in NORMAL_GUARDS if said.get(g, ("",))[0] not in STATES]


def entry(raw, name: str) -> dict[str, str]:
    """The table an agent captures, checked: the six guards only, each kept, replaced or
    dropped; a guard that is not kept says by what, or why. ValueError names what is wrong."""
    if not isinstance(raw, dict):
        raise ValueError(f"{name} must map each guard to kept, 'replaced by ...' or "
                         "'dropped, why'")
    out = {}
    for guard, text in raw.items():
        words = " ".join(str(text).split())
        state = words.split()[0].strip(",;:") if words else ""
        if guard not in NORMAL_GUARDS:
            raise ValueError(f"{name}: no guard {guard!r}; they are {', '.join(NORMAL_GUARDS)}")
        if state not in STATES or (state != "kept" and len(words.split()) < 3):
            raise ValueError(f"{name}.{guard}: say kept, 'replaced by ...' or 'dropped, why'")
        out[guard] = words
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


@dataclass(frozen=True)
class GuardRow:
    """SR-549: how a host carries one guard: a real ``hook``, an ``instruction`` the agent
    follows, or ``absent``; ``carrier`` is the hook event or the instruction text."""

    kind: str
    carrier: str


def _rows(**by_guard: tuple[str, str]) -> dict[str, GuardRow]:
    return {g.replace("_", "-"): GuardRow(*row) for g, row in by_guard.items()}


_GIT = ("hook", "git pre-merge-commit hook")   # the merge check, installed by iaso's git hooks
# the hook command that carries a guard where the host names its hooks (Claude Code, Codex)
HOOK_NAMES = {"clarify-gate": "pre-tool", "records-per-change": "stop",
              "untraced-line": "post-edit", "judge": "pre-tool", "proofs": "question-answer",
              "per-edit-check": "edit-check"}
HOST_TABLE: dict[str, dict[str, GuardRow]] = {
    "claude-code": _rows(clarify_gate=("hook", "PreToolUse"), records_per_change=("hook", "Stop"),
                         untraced_line=("hook", "PostToolUse"), judge=("hook", "PreToolUse"),
                         proofs=("hook", "PostToolUse"), merge_hold=_GIT,
                         per_edit_check=("hook", "PostToolUse")),
    # Codex installs no PostToolUse hook for edits (only request_user_input): no per-edit check
    "codex": _rows(clarify_gate=("hook", "PreToolUse"), records_per_change=("hook", "Stop"),
                   untraced_line=("absent", "PostToolUse"), judge=("hook", "PreToolUse"),
                   proofs=("hook", "PostToolUse"), merge_hold=_GIT,
                   per_edit_check=("absent", "PostToolUse")),
    "hermes": _rows(clarify_gate=("hook", "pre_tool_call"),
                    records_per_change=("hook", "pre_verify"),
                    untraced_line=("hook", "post_tool_call"), judge=("hook", "pre_tool_call"),
                    proofs=("hook", "post_tool_call"), merge_hold=_GIT,
                    per_edit_check=("hook", "post_tool_call")),
}


def _installed(host: str, root) -> tuple[set[tuple[str, str | None]], str]:
    """The (event, hook name) pairs the host really has (name None: the host does not name
    them) and the instruction text it is given."""
    import json
    import re
    from pathlib import Path

    from iaso.hosts import common

    text = common.instruction_block(["iaso"], host, hooks=True)
    pairs: set[tuple[str, str | None]] = set()
    if host == "hermes":
        from iaso.hosts.hermes import install as hermes

        plugin = (hermes.TEMPLATES / "plugin.py").read_text("utf-8")
        block = plugin[plugin.index("\nHOOKS = ("):plugin.index("\n\n\ndef register")]
        for event, fn in re.findall(r'\("(\w+)", (\w+)\)', block):   # the hook names it runs
            def source(name: str) -> str:
                found = re.search(rf"\ndef {name}\(.*?(?=\n\n\n|\Z)", plugin, re.S)
                return found.group(0) if found else ""

            body = source(fn)
            body += "".join(source(h) for h in set(re.findall(r"\b(_\w+)\(", body)))  # one level
            pairs |= {(event, n) for n in re.findall(r'_run\("([a-z-]+)"', body)}
        return pairs, text + plugin
    if host == "codex":
        path = Path(root) / ".codex" / "hooks.json"
        data = json.loads(path.read_text("utf-8")) if path.is_file() else {}
        agents = Path(root) / "AGENTS.md"
        text += agents.read_text("utf-8") if agents.is_file() else ""
    else:   # claude-code: the plugin's hooks file (shortcut: a wheel without plugin/ falls back)
        path = Path(__file__).resolve().parents[2] / "plugin" / "hooks" / "hooks.json"
        data = json.loads(path.read_text("utf-8")) if path.is_file() else {}
    for event, groups in (data.get("hooks") or {}).items():
        for group in groups:
            for hook in group.get("hooks") or []:
                found = re.search(r"(?:iaso-hook\"?|\bhook)\s+([a-z-]+)", str(hook.get("command")))
                if found and (host != "codex" or common.is_iaso_command(hook.get("command"))):
                    pairs.add((event, found.group(1)))
    return pairs, text


def false_rows(host: str, root, rows: dict[str, GuardRow] | None = None) -> list[str]:
    """SR-549: the rows of a host's table that are untrue of what the host really installs."""
    pairs, text = _installed(host, root)
    out = []
    for guard, row in (HOST_TABLE[host] if rows is None else rows).items():
        name = HOOK_NAMES.get(guard)
        if row.kind == "instruction":
            present = row.carrier in text
        elif row.carrier.startswith("git "):
            from iaso.hosts import common

            hook = row.carrier.split()[1]   # "git pre-merge-commit hook"
            present = hook not in (common.missing_git_hooks(root) or [])
        else:
            present = any(e == row.carrier and (n is None or n == name) for e, n in pairs)
        if row.kind == "absent" and present:
            out.append(f"{host}: {say(guard)} is marked absent but {row.carrier} carries it")
        elif row.kind != "absent" and not present:
            out.append(f"{host}: {say(guard)} is marked {row.kind} ({row.carrier}) but the "
                       "host does not have it")
    return out
