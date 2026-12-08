"""The frozen owner policy and the scripted owner that answers from it (SR-484).

``freeze`` copies the policy file into the attempt folder once, before the round, and the
driver reads only that copy: its sha256 is in the attempt record, so what the scripted owner may
say is fixed before the agent runs. ``Policy.reply`` answers a question only by a rule the policy
declares; a question no rule covers is an owner decision: the attempt ends and nothing is sent.
The policy never accepts a proof, approves a record or waives a gate: those rules answer by
pointing at the evaluator, IASO's judge and the full suite.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ANSWER, OWNER_DECISION = "answer", "owner_decision"


@dataclass(frozen=True)
class Reply:
    kind: str           # answer | owner_decision
    rule: str
    text: str | None


@dataclass(frozen=True)
class Policy:
    data: dict[str, Any]
    sha256: str
    path: str
    _rules: list[tuple[str, re.Pattern[str], str]] = field(default_factory=list, repr=False)

    @property
    def brief(self) -> str:
        """The owner's brief sent with the first turn, both arms alike."""
        d = self.data
        return " ".join(filter(None, [*d.get("brief", []), d.get("proof_choice", ""),
                                      d.get("landing", "")]))

    def opening(self, instruction: str, *, iaso: bool) -> str:
        """The first message of a round: the brief, the round's instruction and, as its last
        line, the owner's frozen picks (``request_last_line``: ``Evaluator: yes`` is IASO's own
        interface for an opening request that picks the evaluator). Both arms get the same
        words; the IASO arm's message is the typed ``/iaso intent`` command."""
        text = self.brief + "\n\n" + instruction.rstrip()
        last = self.data.get("request_last_line", "")
        text += f"\n\n{last}" if last else ""
        return ("/iaso intent " + text) if iaso else text

    def reply(self, question: str, released: dict[int, str] | None = None) -> Reply:
        text = identity(question)
        for item in self.data.get("released", []):   # a requirement already released
            n = int(item["round"])
            if released and item["sentence"] in released.get(n, "") and \
                    re.search(item["match"], text):
                return Reply(ANSWER, "released requirement", f'Round {n}: "{item["sentence"]}"')
        for rule, pattern, answer in self._rules:
            if pattern.search(text):
                return Reply(ANSWER, rule, answer)
        return Reply(OWNER_DECISION, "outside the policy", None)


def identity(question: str) -> str:
    return " ".join(re.findall(r"\w+", question.casefold()))


def load(path: str | Path) -> Policy:
    raw = Path(path).read_bytes()
    data = json.loads(raw)
    proof = data.get("proof_choice", "")
    rules = [(r["id"], re.compile(r["match"]), r["reply"].replace("{proof_choice}", proof))
             for r in data.get("rules", [])]
    return Policy(data, hashlib.sha256(raw).hexdigest(), str(path), rules)


def freeze(source: str | Path, folder: str | Path) -> Policy:
    """Copy the policy into the attempt ``folder`` (``policy.json``) and load that copy."""
    target = Path(folder) / "policy.json"
    shutil.copyfile(source, target)
    target.chmod(0o444)
    return load(target)


CODE_LINE = re.compile(r"^\s*([│┃|+$>]|\\$|[-+]{1}\s{2,}|\S+\s*=|if\s|for\s|while\s)")


SHORT_QUESTION = re.compile(r"[A-Za-z][A-Za-z' ,-]*\?")   # words only: "Proceed?", "Which one?"


def questions(text: str) -> list[str]:
    """Plain-text questions in a reply (Hermes -z has no question channel): one per sentence
    ending in '?', markdown around it allowed (**bold?**), never inside a URL (?q=), a fenced code
    block, or a line that reads as code or a diff (hermes-forge3 round 1: `if [[ $? -ne 0 ]]`
    in a shown diff was taken for an owner question and ended the attempt)."""
    found, fenced = [], False
    for raw in text.splitlines():
        if raw.strip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if fenced or CODE_LINE.match(raw):
            continue
        line = raw.strip().lstrip("-*#0123456789.) ").strip()
        alone = line.strip("*_` ")
        if SHORT_QUESTION.fullmatch(alone):   # a question on its own line, however short
            found.append(alone)
            continue
        for q in re.findall(r"[^?]{12,}?\w[*_`'\")]*\?(?=[\s*_`)\]\"']|$)", line):
            q = q.strip().strip("*_`").strip()
            if len(re.findall(r"[A-Za-z]{2,}", q)) >= 3:   # a sentence, not a symbol run
                found.append(q)
    return found
