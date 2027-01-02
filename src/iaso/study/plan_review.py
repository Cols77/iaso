"""What the independent reader of a plan is given, so that one review finds what is there and the
next one reads only what changed since (report-7325ef5f: 13 full reviews of one small plan)."""

from __future__ import annotations

import difflib
import json
import os
import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from iaso import concepts
from iaso.study import brief_check
from iaso.study.preview import digest
from iaso.study.preview import text as text_of
from iaso.study.quick_check import lines_of
from iaso.understand import files

ROUNDS = 2      # the owner, 2027-01-01: "Yes, at most two reviews (Recommended)"
_ANY_LINK = re.compile(r"\[([^\]\n]*)\]\(([^)\s]*)\)")
_LABEL = re.compile(r"[\[({|]+\"?([^\[\](){}|\"\n]*(?:\(\d+\))?[^\[\](){}|\"\n]*)\"?[\])}|]")
_EDGE = re.compile(r"-+>|-\.+->|={2,}>|-{3,}|~{3,}|->>|-->>")
_RECORD = re.compile(r"\b[A-Z]+-\d+\b")
# A name of its own: two capitals or more in one word, or a capital inside a sentence.
_ACRONYM = re.compile(r"(?<![\w-])[A-Za-z][A-Za-z0-9]*(?:\(\d+\))?")
_NAMED = re.compile(r"\b[a-z]+,? \(?([A-Z][a-z]{2,}(?: [A-Z][a-z]+)*)")
_KNOWN = frozenset("AI API CI CLI CPU CSS CSV HTML HTTP HTTPS ID IASO JSON OK OS PDF PR RAM README "
                   "SQL UI URL UTF XML YAML Makefile Markdown Python Linux Windows".split())


def _prose(body: str) -> str:
    return re.sub(r"`[^`\n]*`", " ", brief_check._FENCE.sub(" ", body))


def to_fix(root: Path, body: str) -> list[str]:
    """What is surely wrong with the links and notes of a presentation, all of it at once: a term
    with a note used before its link, and a note that explains its concept with no real diagram."""
    prose = _prose(body)
    bare = _ANY_LINK.sub(lambda m: " " * len(m.group(0)), prose)
    found = []
    for slug in concepts.slugs(root):
        note = concepts.read(root, slug)
        linked = prose.find(f"](concept:{slug})")
        for name in sorted({str(n) for n in (note["title"], *note["names"]) if len(str(n)) > 1}):
            said = re.search(rf"(?<!\w){re.escape(name)}(?!\w)", bare,
                             0 if name != name.lower() else re.I)
            if said and (linked < 0 or said.start() < linked):
                found.append(f"'{name}' is used before its link: write "
                             f"[{name}](concept:{slug}) where it first appears")
                break
        if linked >= 0:
            drawn = [code for lang, code in brief_check._FENCE.findall(note["body"])
                     if lang == "mermaid"]
            if not any(len(_EDGE.findall(code)) > 1 for code in drawn):
                found.append(f"the note '{slug}' has no diagram that explains it: draw the "
                             "concept's parts and how they meet")
    return found


def unexplained(root: Path, body: str) -> list[str]:
    """Words that look like the project's own and have neither a note nor a link.
    shortcut: told by their capitals, so a lower-case term is left to the reader."""
    labels = [label for lang, code in brief_check._FENCE.findall(body) if lang == "mermaid"
              for line in code.splitlines() if not re.match(r"\s*(classDef|class|%%)", line)
              for label in _LABEL.findall(line)]
    text = "\n".join([re.sub(r"(?m)^#.*$", "", _ANY_LINK.sub(" ", _prose(body))), *labels])
    have = {name for slug in concepts.slugs(root)
            for name in concepts.called(concepts.read(root, slug))}
    have |= {concepts._key(words) for words, _ in _ANY_LINK.findall(body)}
    text = _RECORD.sub(" ", text)
    words = [w for w in _ACRONYM.findall(text) if sum(c.isupper() for c in w) > 1]
    words += _NAMED.findall(text)
    return [w for w in dict.fromkeys(words) if w not in _KNOWN and concepts._key(w) not in have]


def _example(record: Any, example: Any, plan: str) -> list[str]:
    name = f"{record.id}/{example.id}"
    tests = [line.strip() for line in plan.splitlines() if re.search(rf"{name}(?!\d)", line)]
    return [f"### {name}", f"- given: {example.given}", f"- when: {example.when}",
            f"- then: {example.then}", *(f"- plan: {t}" for t in tests or ["NO TEST NAMES IT"])]


def _decision(record: Any, plan: str) -> list[str]:
    tests = [line.strip() for line in plan.splitlines() if re.search(rf"{record.id}(?!\d)", line)]
    return [f"### {record.id}", f"- {record.fields.get('question') or record.title}",
            f"- chosen: {record.fields.get('chosen') or 'nothing yet'}",
            *(f"- plan: {t}" for t in tests or ["it is not named"])]


def _changes(title: str, before: str, after: str) -> list[str]:
    lines = list(difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=1))
    return [f"## What changed in the {title}", "",
            *(["~~~~diff", *lines[2:], "~~~~"] if lines else ["Nothing."]), ""]


def _tests_changed(before: str, after: str, name: str) -> bool:
    def naming(plan: str) -> list[str]:
        return [line for line in plan.splitlines() if re.search(rf"{name}(?!\d)", line)]

    return naming(before) != naming(after)


def opening(data: Mapping[str, Any], args: Any, second: Path) -> str:
    """The reviewer's first file. It shows nothing of the plan: the brief is read alone first, as
    the owner will read it (SR-602)."""
    return "\n".join([
        f"# Review of a design brief ({data['intent']})", "", f"- revision: {data['revision']}",
        f"- brief: {Path(args.preview_file).resolve()}", f"- second part: {second}",
        f"- save your answer in: {second.with_suffix('').with_suffix('.answer.json')}", "",
        "Read the brief alone and write down your first-pass answers. Only then open the second "
        "part: it shows the plan.", "",
        "Save this form, also when your task asks for another one:", "",
        '{"revision": "' + data["revision"] + '", "examples": [], "untested": {}, "findings": '
        '[{"level": "high|medium|low", "what": "", "owner": "only when the plan goes against the '
        'owner: their words, word for word"}]}', ""])


def task(core: Any, data: Mapping[str, Any], args: Any, last: Mapping[str, Any],
         said: Sequence[Mapping[str, str]] = ()) -> str:
    """The second file, for after the brief was read alone. ``last`` is the review this one
    follows: what it was given and what it found; empty for a first review."""
    index = core.index()
    records = [index[r["id"]] for r in data["records"] if r["id"] in index]
    was = {r["id"]: r["hash"] for r in last.get("records", ())}
    lines = [f"# The plan for {data['intent']}: {index[data['intent']].title}", "",
             f"- plan: {Path(args.plan_file).resolve()}", ""]
    if last:
        lines += ["This is a later review. Check each earlier finding, then what changed and what "
                  "the change touches. The rest was reviewed before: report nothing on it.", "",
                  "## Earlier findings", "",
                  *([f"- {f['level']}: {f['what']}" for f in last["findings"]] or ["None."]), "",
                  *_changes("brief", last["body"], data["body"]),
                  *_changes("plan", last["plan"], data["plan"])]
    else:
        lines += ["This is the first review: read everything.", ""]
    if said:
        lines += ["## The owner's own words in this loop", "",
                  "Before anything else, in every review: take these one by one and compare each "
                  "with the plan as it is now. Where the plan does something they rule out, report "
                  "it with the words in `owner`: nothing else holds the plan after its second "
                  "review.", "",
                  *(f"{n}. asked: {' '.join(s['asked'].split())}\n   answered: "
                    f"{' '.join(s['words'].split())}" if s.get("asked")
                    else f"{n}. {' '.join(s['words'].split())}"
                    for n, s in enumerate(said, 1)), ""]
    notes = [s for s, was_ in data["notes"].items() if last.get("notes", {}).get(s) != was_]
    if notes:
        lines += ["## Concept notes that are new or changed" if last else "## Concept notes", "",
                  *(f"- {concepts.folder(Path(core.root)) / s}.md" for s in notes), ""]
    examples: list[str] = []
    decisions: list[str] = []
    for record in records:
        moved = not last or was.get(record.id) != record.hash
        if record.kind == "requirement":
            for example in record.examples:
                if moved or _tests_changed(last["plan"], data["plan"], f"{record.id}/{example.id}"):
                    examples += _example(record, example, data["plan"])
        elif record.kind == "decision" and (
                moved or _tests_changed(last["plan"], data["plan"], record.id)):
            decisions += _decision(record, data["plan"])
    scope = " that changed, or whose test did" if last else ""
    if examples:
        lines += [f"## Each example{scope}, beside its test in the plan", "", *examples, ""]
    if decisions:
        lines += [f"## Each decision{scope}, and where the plan names it", "", *decisions, ""]
    return "\n".join(lines)


def _notes(root: Path, body: str) -> dict[str, str]:
    return {slug: digest(path.read_text(encoding="utf-8"))
            for slug in dict.fromkeys(concepts._LINK.findall(body))
            if (path := concepts.folder(root) / f"{slug}.md").is_file()}


def _kept(loop_path: Path) -> Path:
    """What the last reviewer was given and found, beside the loop's state and not in it."""
    return loop_path.parent.parent / "plan-review" / loop_path.name


def given(loop_path: Path) -> dict[str, Any]:
    held = files.read_json(_kept(loop_path))
    return dict(held) if isinstance(held, Mapping) else {}


def answer(loop_path: Path) -> Path:
    """Where the reviewer saves its answer, for the gate and the next review."""
    return _kept(loop_path).with_suffix(".answer.json")


def _readers(loop_path: Path) -> Path:
    return _kept(loop_path).with_suffix(".readers.json")


def _opened(transcript: bytes) -> str:
    """What the subagent's tools gave it: not its assignment, nor what it said itself."""
    found = []
    for line in transcript.splitlines():
        try:
            content = json.loads(line)["message"]["content"]
        except (ValueError, KeyError, TypeError):
            continue
        found += [json.dumps(part, ensure_ascii=False) for part in content
                  if isinstance(part, dict) and part.get("type") == "tool_result"]
    return "\n".join(found)


def ended(loop_path: Path, agent: str, transcript: bytes) -> None:
    """A subagent ended: when it opened both files of the review under way, it read this plan.
    Told by what its tools gave it, so a reviewer of another type counts, and so does one whose
    answer the loop's agent saved for it; one only told of the plan does not."""
    revision, read = str(given(loop_path).get("revision") or ""), _opened(transcript)
    second = _kept(loop_path).with_suffix(".plan.md")
    if not revision or revision not in read or not second.is_file():
        return
    heading = second.read_text(encoding="utf-8").partition(":")[0]   # a title may hold quotes
    if heading + ":" in read:
        held = files.read_json(_readers(loop_path))
        files.write_json_atomic(_readers(loop_path),
                                {**(held if isinstance(held, dict) else {}), revision: agent})


def read_by(loop_path: Path, revision: str) -> str | None:
    """The subagent seen reading ``revision``, "" when none was; None where iaso can't see one: the
    host tells it nothing of its subagents, or its hooks don't run in this session (an older plugin
    is still loaded), as the turn its prompt hook writes says. It stops a shortcut, an answer the
    loop's agent wrote itself, and not an agent that forges this file too."""
    held = files.read_json(_readers(loop_path))
    if isinstance(held, Mapping) and held.get(revision):
        return str(held[revision])
    session = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not session:
        return None
    from iaso.awareness.gitfiles import worktrees

    here = loop_path.parents[4]
    turns = (files.read_json(files.session_dir(root, session) / "turn.json")
             for root in (here, *(tree.path for tree in worktrees(here))))
    return "" if any(isinstance(t, dict) and t.get("sees_subagents") for t in turns) else None


def found(loop_path: Path, revision: str, findings: list[dict[str, str]],
          counts: bool = True) -> None:
    """Keep the answer to the review of ``revision``: the next review starts from it. Each task
    counts once as a review, and the same answer handed in again is no new one. Not ``counts``:
    nobody was seen reading it, so it is kept and is no review yet."""
    held = given(loop_path)
    if held.get("revision") == revision:
        answers, key = list(held.get("answers", ())), digest([revision, findings])
        if counts and not held.get("counted") and key not in answers:
            held = {**held, "answers": [*answers, key], "counted": True}
        files.write_json_atomic(_kept(loop_path), {**held, "findings": findings})


def rounds(loop_path: Path) -> int:
    """How many reviews this loop's plan has had."""
    return len(given(loop_path).get("answers", ()))


def claim(loop_path: Path) -> None:
    """A saved answer that names no revision answers the task it was saved after: the reviewers of
    numer-r (2027-01-01) followed a form of the agent's, and nine reviews counted as two."""
    saved, held = answer(loop_path), given(loop_path)
    task_file = _kept(loop_path).with_suffix(".md")
    try:
        raw = json.loads(saved.read_text(encoding="utf-8"))
        late = saved.stat().st_mtime_ns >= task_file.stat().st_mtime_ns
    except (OSError, ValueError):
        return
    raw = {"findings": raw} if isinstance(raw, list) else raw
    if late and isinstance(raw, dict) and not raw.get("revision") and "first" not in held \
            and isinstance(raw.get("findings"), list) and held.get("revision"):
        files.write_json_atomic(saved, {**raw, "revision": held["revision"]})


def _required(records: Iterable[Mapping[str, Any]]) -> set[str]:
    return {r["id"] for r in records if str(r["id"]).startswith("SR-")}


def spent(loop_path: Path, records: Sequence[Mapping[str, Any]]) -> bool:
    """The plan had its reviews. What is reworded after them, in it or in a requirement, is checked
    quickly; a requirement added or dropped makes it another plan. A reviewer's finding in the
    owner's own words still brings a review: cmd_intent asks _still_against beside this."""
    held = given(loop_path)
    return (rounds(loop_path) >= ROUNDS and "findings" in held
            and _required(held["records"]) == _required(records))


def quick(loop_path: Path) -> Path:
    """What the quick check after the last review found, in a reviewer's form for the gate."""
    return _kept(loop_path).with_suffix(".quick.json")


def checked(loop_path: Path, revision: str) -> bool:
    """Whether this revision, which nobody reviewed, had the quick check."""
    held = files.read_json(quick(loop_path))
    return isinstance(held, Mapping) and held.get("revision") == revision


def check_quickly(core: Any, loop_path: Path, data: Mapping[str, Any],
                  said: Sequence[Mapping[str, str]]) -> dict[str, Any]:
    """The plan as it is now against the one reviewed last, in seconds and with no reviewer."""
    from iaso.study import quick_check

    held = given(loop_path)
    found = quick_check.check(core, held, data, said)
    files.write_json_atomic(quick(loop_path), {
        "revision": data["revision"], "findings": [*held["findings"], *found["findings"]]})
    return found


def _before(path: Path) -> str:
    try:
        return text_of(path)
    except ValueError:
        return ""


def changed(loop_path: Path) -> bool:
    """Whether the plan or its brief is no longer the one reviewed last."""
    held = given(loop_path)
    return any(_before(Path(held["files"][name])) != held[key]
               for name, key in (("plan", "plan"), ("brief", "body")))


def anew(loop_path: Path, records: Sequence[Mapping[str, Any]]) -> None:
    """A plan gets its two reviews again only when a requirement was added or dropped since the
    last one. What a new answer of the owner changes is checked quickly, like any other change."""
    held = given(loop_path)
    if held.get("answers") and _required(held["records"]) != _required(records):
        files.write_json_atomic(_kept(loop_path), {**held, "answers": []})


def untested(index: Mapping[str, Any], ids: Iterable[str], plan: str) -> list[str]:
    """The examples of the requirements ``ids`` that ``plan`` names no test for."""
    return [f"{rid}/{e.id}" for rid in ids if rid in index and index[rid].kind == "requirement"
            for e in index[rid].examples if f"{rid}/{e.id}" not in plan]


def forget(loop_path: Path) -> None:
    """SR-308: the ended loop leaves no working file."""
    for end in (".json", ".md", ".plan.md", ".answer.json", ".quick.json", ".readers.json"):
        _kept(loop_path).with_suffix(end).unlink(missing_ok=True)


def prepare(core: Any, loop_path: Path, data: Mapping[str, Any], args: Any,
            said: Sequence[Mapping[str, str]] = ()) -> dict[str, Any]:
    """What ``review-plan`` adds to the bound inputs: ``first`` (to settle before any review),
    ``terms``, ``review`` (the file the reviewer starts from) and ``answer`` (where it saves).
    ``said``: the owner's words in the loop, which a finding has to quote to hold for good."""
    from iaso import levels

    root = Path(core.root)
    first = to_fix(root, data["body"])
    # the gate refuses it after the review, and the repair makes another review due
    if not levels.off("gate.examples", root) and (bare := untested(
            core.index(), [r["id"] for r in data["records"]], data["plan"])):
        first.append("the plan names no test for these examples: " + ", ".join(bare))
    out: dict[str, Any] = {"first": first, "terms": unexplained(root, data["body"]),
                           "review": None, "answer": str(answer(loop_path))}
    last = given(loop_path)
    answers = list(last.get("answers", ()))
    task_file = _kept(loop_path).with_suffix(".md")
    named = {"plan": str(Path(args.plan_file).resolve()),
             "brief": str(Path(args.preview_file).resolve()),
             "baseline": args.baseline, "sources": list(args.baseline_source)}
    if first and levels.stop("gate.form", "no review yet: settle what `first` lists", root,
                             hint="settle what `first` lists before you start the reviewer"):
        # the files are kept, so a reviewer started too early is told why there is nothing to read
        files.write_json_atomic(_kept(loop_path), {**last, "files": named, "first": first})
        return out
    if (last.get("revision") != data["revision"] or "findings" in last
            or last.get("files") != named or "first" in last or not task_file.is_file()):
        notes = _notes(root, data["body"])
        if "findings" not in last:      # nobody read that one, or its answer never came back
            last = {}
        text = task(core, {**data, "notes": notes}, args, last, said)
        files.write_json_atomic(_kept(loop_path), {
            **{k: data[k] for k in ("revision", "body", "plan", "records")}, "notes": notes,
            "files": named, "answers": answers,
            "texts": {r["id"]: lines_of(core.index()[r["id"]]) for r in data["records"]}})
        second = task_file.with_suffix(".plan.md")
        second.write_text(text, encoding="utf-8")
        task_file.write_text(opening(data, args, second), encoding="utf-8")
    return {**out, "review": str(task_file)}
