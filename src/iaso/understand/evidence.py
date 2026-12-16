"""Select possible omissions without using relevance as an answer association."""

from __future__ import annotations

import re
from typing import Any

from iaso.approvals import Refused, _checked_prompt, _prompt_snapshot, is_owner_entry
from iaso.understand import premise

_WORD = re.compile(r"[^\W\d_]{4,}", re.UNICODE)
_DIRECTIVE = re.compile(
    r"\b(?:actually|also|but|correction|except(?:ion)?|instead|must|never|only|skip\w*|"
    r"do not|don't|include|exclude|allow)\b",
    re.IGNORECASE,
)
_STOP = set(
    "about after also answer before both could from have include must only record "
    "should that their then these this what when where which will with would".split()
)


def _terms(text: str) -> set[str]:
    return set(_WORD.findall(text.casefold())) - _STOP


def _answer(entry: Any) -> dict[str, Any]:
    data = entry.payload
    return {
        "digest": entry.digest,
        "question": str(data.get("question") or ""),
        "options": list(data.get("options") or ()),
        "answer": str(data.get("answer") or data.get("text") or ""),
    }


class Sources:
    """Reuse the existing prompt and event snapshots for the whole job."""

    def __init__(self, core: Any) -> None:
        self.core = core
        prompts, _ = _prompt_snapshot(core.paths)
        self.prompts = prompts
        self.owner_prompts = [
            (digest, data, _terms(str(data.get("text") or "")))
            for digest, data in prompts.items()
            if is_owner_entry(data)
        ]
        _, self.bound, self.answers = premise._answer_index(core.events())
        self.eligible = {entry.digest: entry for entry in self.answers}
        try:
            from iaso.understand.lineage import evidence_for
        except ModuleNotFoundError as error:
            if error.name != "iaso.understand.lineage":
                raise
            evidence_for = None
        self.lineage = evidence_for

    def linked(self, record: Any) -> list[dict[str, Any]]:
        if self.lineage is not None:
            spans: dict[str, list[tuple[int, int] | None]] = {}
            for row in self.lineage(self.core, record):
                if row["status"] != "applicable" or row.get("target") != {
                    "id": record.id,
                    "hash": record.hash,
                }:
                    continue
                entry = self.eligible.get(row["source"])
                if entry is None:
                    continue
                passage = row.get("passage")
                if passage is not None:
                    start, end = passage
                    if not 0 <= start < end <= len(_answer(entry)["answer"]):
                        continue
                    passage = (start, end)
                spans.setdefault(entry.digest, []).append(passage)
            found = []
            for digest, passages in spans.items():
                item = _answer(self.eligible[digest])
                if None not in passages:
                    ranges = sorted({p for p in passages if p is not None})
                    item["answer"] = "\n".join(item["answer"][start:end] for start, end in ranges)
                found.append(item)
            return found
        # Compatibility for pre-lineage jobs. Reuse the existing eligibility check and
        # require a recorded binding. Unbound answers are separately reviewable.
        return [
            _answer(entry)
            for entry in premise.answer_entries(self.core, record)
            if entry.payload.get("asked") or self.bound.get(entry.digest)
        ]

    def source_times(self, given: dict[str, Any]) -> dict[str, str]:
        times = {}
        for source in given["messages"]:
            digest = source["digest"]
            if digest in self.prompts:
                times[digest] = str(self.prompts[digest].get("at") or "")
        for source in given.get("answers", ()):
            digest = source["digest"]
            if digest in self.eligible:
                times[digest] = self.eligible[digest].at
        return times

    def select(self, text: str, given: dict[str, Any]) -> list[dict[str, Any]]:
        cited = {m["digest"] for m in given["messages"] if not m.get("partial")}
        anchors = [self.prompts[digest] for digest in cited if digest in self.prompts]
        if not anchors:
            return []
        sessions = {a.get("session") for a in anchors if a.get("session")}
        since = min(str(a.get("at") or "") for a in anchors)
        query = _terms(text + " " + str(given.get("question") or ""))
        linked = {a["digest"] for a in given.get("answers", ())}
        # A typed answer can also be present in the prompt log. An identical whole
        # answer already shown with its binding adds no evidence as a second copy.
        for answer in given.get("answers", ()):
            entry = self.eligible.get(answer["digest"])
            if entry is None or entry.kind != "pre-intent":
                continue
            source = entry.payload.get("source")
            if source in self.prompts and answer["answer"] == self.prompts[source].get("text"):
                cited.add(source)
        candidates = []
        for digest, data, terms in self.owner_prompts:
            at = str(data.get("at") or "")
            words = str(data.get("text") or "")
            overlap = query & terms
            same_session = data.get("session") in sessions
            if (
                digest not in cited
                and at >= since
                and _DIRECTIVE.search(words)
                and len(overlap) >= (1 if same_session else 2)
            ):
                try:
                    _checked_prompt(digest, data)
                except Refused:
                    continue
                candidates.append(
                    {
                        "source": digest,
                        "at": at,
                        "text": words,
                        "kind": "owner instruction",
                        "same_session": same_session,
                    }
                )
        for entry in self.answers:
            data = entry.payload
            if (
                entry.digest in linked
                or data.get("asked")
                or self.bound.get(entry.digest)
                or any(data.get(key) for key in ("proof", "study", "free_text", "non_answer"))
                or data.get("via") != "question-tool"
                or entry.at < since
            ):
                continue
            answer = _answer(entry)
            same_session = data.get("session") in sessions
            overlap = query & _terms(answer["question"] + " " + answer["answer"])
            if len(overlap) >= (1 if same_session else 2):
                candidates.append(
                    {
                        "source": entry.digest,
                        "at": entry.at,
                        "kind": "unlinked reply",
                        "same_session": same_session,
                        **answer,
                    }
                )
        return sorted(candidates, key=lambda item: (item["at"], item["source"]))
