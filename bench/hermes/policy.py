"""The frozen owner policy and the scripted owner that answers from it (SR-484).

``freeze`` copies the policy file into the attempt folder once, before the round, and the
driver reads only that copy: its sha256 is in the attempt record, so what the scripted owner may
say is fixed before the agent runs. ``Policy.reply`` answers a question only by a rule the policy
declares; a question no rule covers is an owner decision: the attempt ends and nothing is sent
(unless the policy carries a ``catch_all`` answer, counted per attempt).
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
CATCH_ALL = "catch-all"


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
        # owner 2026-12-11: a policy may carry one catch-all answer for a question no rule
        # covers; each use keeps the rule name "catch-all", so a report can count them
        catch_all = self.data.get("catch_all")
        if catch_all:
            return Reply(ANSWER, CATCH_ALL, str(catch_all))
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


# Only real code is kept out of the question search (hermes-forge3 round 1: a shown diff's
# `if [[ $? -ne 0 ]]` was taken for an owner question and ended the attempt).
FENCE = re.compile(r"\s*(`{3,}|~{3,})[\w+.-]*\s*")       # a fence marker alone on its line
BOX_DIFF = re.compile(r"\s*[│┃]\s*[+-]?\s")                # a diff shown in a drawn box
SHELL = re.compile(r"\s*\$\s+[a-z][\w.-]*(\s|$)")           # "$ git status"
# unmistakable code, tested only on the sentence that ends in the "?": prose may carry {x},
# ==, || or a ; before it ("I fixed it; should I merge now?")
CODEISH = re.compile(r"\[\[|\]\]|\$[?(]|;\s*(then|do|fi|done)\b|\?\?")
SHORT_QUESTION = re.compile(r"[A-Za-z][A-Za-z' ,/-]*\?")      # words only: "Proceed?", "Y/N?"
QUESTION = re.compile(r"[^?]{2,}?\w[*_`'\")}\]”’»]*\?(?=[\s*_`)\]\"'|!”’»]|$)")
SPAN = re.compile(r"`[^`\n]*`")                                # an inline `code span`
QUOTES = "*_`“”‘’«» "


def _fenced(lines: list[str]) -> set[int]:
    """Lines inside a closed pair of fence markers; a fence that never closes hides nothing."""
    marks = [i for i, line in enumerate(lines) if FENCE.fullmatch(line)]
    inside: set[int] = set()
    for first, last in zip(marks[0::2], marks[1::2], strict=False):   # an odd last one: open
        inside.update(range(first, last + 1))
    return inside


def questions(text: str) -> list[str]:
    """Plain-text questions in a reply (Hermes has no question channel): one per sentence ending
    in '?' after a word, markdown, a quote (>) or a table cell (|) around it allowed, never
    inside a URL (?q=), a closed code fence, a diff shown in a box, a shell command line, or a
    piece that reads as code; a line that is only a short question ("Proceed?") counts too."""
    lines = text.splitlines()
    fenced, found = _fenced(lines), []
    for i, raw in enumerate(lines):
        if i in fenced or BOX_DIFF.match(raw) or SHELL.match(raw):
            continue
        line = re.sub(r"^\s*(?:[>|]\s*)+", "", raw).rstrip(" |")
        line = line.strip().lstrip("-+*#0123456789.)$ ").strip()
        line = re.sub(r"^\[[ xX]\]\s*", "", line)                  # a task-list box
        alone = line.strip(QUOTES).rstrip("!")
        if SHORT_QUESTION.fullmatch(alone):
            found.append(alone)
            continue
        # a "?" inside a code span never ends a question
        masked = SPAN.sub(lambda m: m.group(0).replace("?", "\0"), line)
        for q in QUESTION.findall(masked):
            q = q.replace("\0", "?").strip().strip(QUOTES).strip()
            last = re.split(r"(?<=[.!])\s+", q)[-1]            # the sentence the "?" ends
            if re.search(r"[A-Za-z]{2,}", q) and not CODEISH.search(SPAN.sub("", last)):
                found.append(q)
    return found
