"""The answers explicitly tied to a record; uncited messages are not searched."""

from __future__ import annotations

from typing import Any

from iaso.understand import premise


def _answer(core: Any, entry: Any) -> dict[str, Any]:
    data = entry.payload
    return {
        "digest": entry.digest,
        "question": str(data.get("question") or ""),
        "options": list(data.get("options") or ()),
        "answer": str(data.get("answer") or data.get("text") or ""),
        **premise.said_on(core, entry),
    }


class Sources:
    """Reuse the existing prompt and event snapshots for the whole job."""

    def __init__(self, core: Any) -> None:
        self.core = core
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
                    if not 0 <= start < end <= len(_answer(self.core, entry)["answer"]):
                        continue
                    passage = (start, end)
                spans.setdefault(entry.digest, []).append(passage)
            found = []
            for digest, passages in spans.items():
                item = _answer(self.core, self.eligible[digest])
                if None not in passages:
                    ranges = sorted({p for p in passages if p is not None})
                    item["answer"] = "\n".join(item["answer"][start:end] for start, end in ranges)
                found.append(item)
            return found
        # Compatibility for pre-lineage jobs. Reuse the existing eligibility check and
        # require a recorded binding.
        return [
            _answer(self.core, entry)
            for entry in premise.answer_entries(self.core, record)
            if entry.payload.get("asked") or self.bound.get(entry.digest)
        ]
