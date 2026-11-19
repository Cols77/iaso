"""The owner's question about a hidden regression of an approved example (SR-207,
report-683650f8): after a regressed acceptance test passes again only because the test was
changed, the session that lands asks the owner once through the question tool; "needed" ends
the flag, anything else keeps it until the original test body passes again. No judge reads
the change or releases the flag (DEC-261, owner 2026-11-12); the ``test-change-verdict``
entries an earlier judge job logged are no longer read."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

NEEDED = "The change was needed"
RESTORE = "Not sure: restore the original check"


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
    """One question row per hidden-regression flag, in the merge check's ``questions`` shape
    with the question's text and options, for the landing session to ask through the question
    tool."""
    from iaso.understand.judge import question_key

    index = core.index()
    flags: dict[str, list[str]] = {}
    for record_id, items in (verification.get("failing") or {}).items():
        for item in items:
            for hidden in item.get("hidden_nodes") or ():
                if not isinstance(hidden, Mapping):
                    continue
                records = flags.setdefault(str(hidden["node"]), [])
                if record_id not in records:
                    records.append(record_id)
    out = []
    for node, records in sorted(flags.items()):
        srs = sorted(records)
        text = flag_question(node, srs)
        out.append({"key": question_key(text), "question": text, "records": srs,
                    "titles": [index[i].title for i in srs if i in index],
                    "header": "the test was changed after it failed",
                    "options": [{"label": NEEDED,
                                 "description": "the flag goes and never holds a merge again"},
                                {"label": f"{RESTORE} (Recommended)",
                                 "description": "the flag stays until the original check "
                                                "passes again"}]})
    return out


def owner_needed(answers: Mapping[str, str], node: str, requirements: Sequence[str]) -> bool:
    """The owner answered the flag's question with "needed" (``judge.answers_by_key``)."""
    from iaso.understand.judge import question_key

    answer = answers.get(question_key(flag_question(node, requirements)), "")
    return question_key(answer).startswith(question_key(NEEDED))
