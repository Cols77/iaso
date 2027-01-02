"""SR-747: what a record file says and iaso does not read: a comment, a key written twice (the
last one counts), a "derived" block. None of it is in the record's hash, so no approval covers
it, and an agent reading the file takes it for the owner's word."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from iaso.model import RecordError, split_frontmatter

FOLDERS = ("intents", "requirements", "decisions", "features", "ncs")
COMMENT = ("a comment, which iaso does not read: write its words as a field or in the text below "
           "the second ---")
TWICE = "{key} is written twice and only the last counts: keep one, with all it should say"
DERIVED = ("a derived block, which iaso does not read: take out its two marker lines, and its "
           "words count as text")
NAME = ("a name, a type or << for the file format, which iaso does not read as words: take it "
        "out and write the value itself")

UNKNOWN = ("{key} is no field iaso knows there, so nothing reads or approves it: take it out, or "
           "write its words in the record's own text")
# what iaso writes in the parts the record's hash leaves out (``model.UNHASHED``)
KNOWN = {"links": {"kind", "to", "path", "symbol", "test", "example", "pin"},
         "pin": {"from", "to"}, "frozen": set(),
         "proof": {"plan", "kind", "post_merge", "post_merge_reason", "evaluator", "owner"},
         "evidence": {"at", "summary", "where", "passed", "guided"}}
_PIN = re.compile(r"^ +(?:from|to): sha256:[0-9a-f]{64}$", re.M)


def unread(text: str) -> list[tuple[int, str]]:
    """Each such place in a record file: its line, and what is there and how to write it."""
    import yaml

    from iaso.normalize import _DERIVED_RE

    try:
        front, body = split_frontmatter(text)
        loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
        root = yaml.compose(front, Loader=loader)
        tokens = list(yaml.scan(front, Loader=loader))
    except (RecordError, yaml.YAMLError):
        return []       # not a record: validate says so
    found: list[tuple[int, str]] = []
    end = 0
    for token in tokens:
        gap = front[end:token.start_mark.index]
        found += [(front.count("\n", 0, end + m.start()), COMMENT) for m in re.finditer("#", gap)]
        end = max(end, token.end_mark.index)
        # a tag can empty a value (!!null "words"), an anchor or a << key can hide one
        if isinstance(token, (yaml.DirectiveToken, yaml.AnchorToken, yaml.TagToken)) \
                or isinstance(token, yaml.ScalarToken) and token.plain and token.value == "<<":
            found.append((token.start_mark.line, NAME))
        elif isinstance(token, yaml.ScalarToken) and token.style in ("|", ">") and \
                "#" in front[token.start_mark.index:].partition("\n")[0]:
            found.append((token.start_mark.line, COMMENT))
    found += [(front.count("\n", 0, end + m.start()), COMMENT)
              for m in re.finditer("#", front[end:])]
    if not any(what == NAME for _, what in found):      # an anchor may name itself
        found += [(line, TWICE.format(key=key)) for line, key in _twice(root)]
    found += [(line, UNKNOWN.format(key=key)) for line, key in _unknown(root)]
    first = front.count("\n") + 1      # the line of the second ---, from the first one
    found += [(first + body.count("\n", 0, m.start()), DERIVED)
              for m in _DERIVED_RE.finditer(body)]
    return sorted({(line + 2, what) for line, what in found})


def _unknown(node: Any) -> Iterator[tuple[int, str]]:
    import yaml

    for key, value in node.value if isinstance(node, yaml.MappingNode) else ():
        known = KNOWN.get(str(key.value))
        if known is None:
            continue
        for part in value.value if isinstance(value, yaml.SequenceNode) else [value]:
            if isinstance(part, yaml.MappingNode):
                yield from ((k.start_mark.line, str(k.value)) for k, _ in part.value
                            if str(k.value) not in known)
                if key.value == "links":
                    yield from _unknown(part)
            elif part.tag not in ("tag:yaml.org,2002:bool", "tag:yaml.org,2002:null"):
                yield part.start_mark.line, f"what {key.value} says"


def _twice(node: Any) -> Iterator[tuple[int, str]]:
    import yaml

    if isinstance(node, yaml.MappingNode):
        seen = set()
        for key, value in node.value:
            name = str(key.value)
            if name in seen:
                yield key.start_mark.line, name
            seen.add(name)
            yield from _twice(value)
    elif isinstance(node, yaml.SequenceNode):
        for value in node.value:
            yield from _twice(value)


def added(core: Any, base: str, paths: Iterable[str]) -> list[str]:
    """A line for each such place in the record files the change since ``base`` brings in. A file
    that had it before stays as it is until more than the links' own pins changes in it."""
    from iaso.merge import GitError, _git
    from iaso.paths import state_dir

    root = Path(core.root)
    folders = {f"{state_dir(root).name}/{name}" for name in FOLDERS}
    out = []
    for path in sorted(set(paths)):
        if not path.endswith(".md") or path.rpartition("/")[0] not in folders \
                or not (root / path).is_file():
            continue
        text = (root / path).read_text(encoding="utf-8")
        here = unread(text)
        if not here:
            continue
        try:
            before = _git(core, "show", f"{base}:{path}")
        except (GitError, OSError):
            before = None
        if before is not None and _PIN.sub("", before) == _PIN.sub("", text):
            continue
        out += [f"{path}:{line}: {what}" for line, what in here]
    return out

