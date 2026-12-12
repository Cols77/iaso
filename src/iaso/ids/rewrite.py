"""Rewriting references for a renumber (sp6 5.3). Pure text functions, no git.

A reference is rewritten when the incoming side introduced it: it is in the incoming
(``theirs``) version of a file and not in the merge base's version. A reference our side
introduced still names the old ID. When both sides introduced the same reference, both stay:
the old ID for ours, the new ID for the incoming record. Who introduced a reference is
decided per place, never by its text alone (identical text added on both sides is common):
a link or list entry by count (``owed``), a test marker by the test node it decorates
(``_marker_owners``), a body line by its position (``incoming_lines``). The places:

- the incoming record itself (``incoming_record``): every reference, since the whole file
  is the incoming side's;
- frontmatter references in records: ``links[].to``, ``feature``, ``requirements``,
  ``members``, ``supersedes``, ``decides`` and any other field holding an ID or a list of
  IDs;
- every mention of the ID as a whole token in a record's text, frontmatter strings
  (statement, rationale, ...) and body alike: plain prose ``(SR-070)``, example references
  ``SR-070/EX-2``, wikilinks ``[[SR-070]]`` and ``[[SR-070|title]]``. The whole mapping is
  applied in one pass to the strings and lines found incoming in the unmodified text;
- test markers ``@pytest.mark.sr("SR-070")`` (``markers``);
- ``.iaso/claims.yaml`` baseline entries naming an incoming NC (``claims``);
- ``SR:`` trailers of the pending commit message (``trailers``).

``mapping`` is ``{old ID: new ID}``. Every function returns ``(new text, references
rewritten)``.
"""

from __future__ import annotations

import ast
import copy
import re
from collections.abc import Iterator, Mapping
from typing import Any

from iaso.model import RecordError, load_yaml, split_frontmatter

_ID = r"(?:INT|SR|DEC|FEAT|NC|IC)-\d+"


def token(record_id: str) -> re.Pattern[str]:
    """``record_id`` as a whole token (``SR-070`` matches neither ``SR-0701`` nor
    ``XSR-070``)."""
    return re.compile(rf"(?<![A-Za-z0-9_-]){re.escape(record_id)}(?![0-9])")


def swap_text(text: str, mapping: Mapping[str, str]) -> tuple[str, int]:
    """Every mention of one of ``mapping``'s old IDs in ``text`` (a whole token: a plain
    mention in prose, an example reference, a wikilink), mapped. One pass over the text
    for the whole mapping, so two IDs on one line both follow and a new ID is never
    mapped again."""
    if not mapping:
        return text, 0
    olds = "|".join(re.escape(old) for old in sorted(mapping, key=len, reverse=True))
    pattern = re.compile(rf"(?<![A-Za-z0-9_-])(?:{olds})(?![0-9])")
    return pattern.subn(lambda match: mapping[match.group(0)], text)


def parse(text: str | None) -> tuple[dict[str, Any], str] | None:
    """``(frontmatter, body)`` of a record file's text, or None when absent or unparsable."""
    if text is None:
        return None
    try:
        yaml_text, body = split_frontmatter(text)
        data = load_yaml(yaml_text)
    except RecordError:
        return None
    return (data, body) if isinstance(data, dict) else None


_CONFLICT_MARKER = re.compile(r"^(?:<{7}|>{7})(?: |$)", re.MULTILINE)


def readable(path: str, text: str) -> bool:
    """Whether ``merge-fix`` can read ``text`` (the file at ``path``) to rewrite its
    references: a record parses, ``claims.yaml`` is YAML, a test file is Python. A file
    still holding conflict markers is not."""
    if _CONFLICT_MARKER.search(text):
        return False
    if path.endswith(".py"):
        try:
            ast.parse(text)
        except (SyntaxError, ValueError):
            return False
        return True
    if path == ".iaso/claims.yaml":
        import yaml

        try:
            yaml.safe_load(text)
        except yaml.YAMLError:
            return False
        return True
    return parse(text) is not None


def dump(data: Mapping[str, Any], body: str) -> str:
    from iaso.store import dump_frontmatter

    return "---\n" + dump_frontmatter(data) + "---\n" + body


# --------------------------------------------------------------------------- the record


def _swap_value(value: Any, mapping: Mapping[str, str]) -> tuple[Any, int]:
    """Every ID string and every mention of an ID inside ``value``, mapped."""
    if isinstance(value, str):
        if value in mapping:
            return mapping[value], 1
        return swap_text(value, mapping)
    if isinstance(value, list):
        out, total = [], 0
        for item in value:
            item, n = _swap_value(item, mapping)
            out.append(item)
            total += n
        return out, total
    if isinstance(value, dict):
        out_d, total = {}, 0
        for key, item in value.items():
            item, n = _swap_value(item, mapping)
            out_d[key] = item
            total += n
        return out_d, total
    return value, 0


def swap_record(data: Mapping[str, Any], body: str,
                mapping: Mapping[str, str]) -> tuple[dict[str, Any], str, int]:
    """The whole record with every reference mapped (its ``id`` included)."""
    new_data, count = _swap_value(dict(data), mapping)
    new_body, n = swap_text(body, mapping)
    return new_data, new_body, count + n


def incoming_record(text: str, mapping: Mapping[str, str]) -> tuple[str, int]:
    """The incoming record's file under its new ID: every reference mapped, since the
    whole file is the incoming side's. The ``id`` change is not counted."""
    parsed = parse(text)
    if parsed is None:
        raise RecordError("the incoming record cannot be parsed")
    data, body = parsed
    new_data, new_body, count = swap_record(data, body, mapping)
    return dump(new_data, new_body), max(0, count - 1)


# --------------------------------------------------------------------------- other records


def _link_keys(data: Mapping[str, Any] | None) -> set[tuple[str, str]]:
    if not data:
        return set()
    return {(str(link.get("kind")), str(link.get("to"))) for link in data.get("links") or []
            if isinstance(link, dict) and link.get("to") is not None}


def _values(data: Mapping[str, Any] | None, key: str) -> list[str]:
    if not data:
        return []
    value = data.get(key)
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [v for v in value if isinstance(v, str)]
    return []


def _strings(value: Any, path: tuple[Any, ...] = ()) -> Iterator[tuple[tuple[Any, ...], str]]:
    """``(path, string)`` of every string inside ``value``; list positions are ``*`` so a
    reordered list does not count as a change."""
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item, (*path, "*"))
    elif isinstance(value, dict):
        for key, item in value.items():
            if key != "links":
                yield from _strings(item, (*path, key))


def _introduced(theirs: set[Any], base: set[Any]) -> set[Any]:
    return theirs - base


class _Sides:
    """What each side introduced relative to the merge base, for one record file."""

    def __init__(self, base: Mapping[str, Any] | None, ours: Mapping[str, Any] | None,
                 theirs: Mapping[str, Any] | None) -> None:
        self.base, self.ours, self.theirs = base or {}, ours or {}, theirs or {}
        self.links_t = _introduced(_link_keys(theirs), _link_keys(base))
        self.links_o = _introduced(_link_keys(ours), _link_keys(base))
        self.strings_b = set(_strings(dict(self.base)))
        self.strings_t = _introduced(set(_strings(dict(self.theirs))), self.strings_b)
        self.strings_o = _introduced(set(_strings(dict(self.ours))), self.strings_b)

    def value(self, key: str, old: str) -> tuple[bool, bool]:
        """Whether theirs, ours introduced ``old`` under ``key``."""
        base = old in _values(self.base, key)
        return (old in _values(self.theirs, key) and not base,
                old in _values(self.ours, key) and not base)

    def theirs_link(self, kind: str, old: str) -> Mapping[str, Any] | None:
        for link in self.theirs.get("links") or []:
            if isinstance(link, dict) and str(link.get("kind")) == kind and \
                    str(link.get("to")) == old:
                return link
        return None


_SKIP = {"id", "title", "links"}


def _rewrite_links(data: dict[str, Any], sides: _Sides, old: str, new: str) -> int:
    links = data.get("links")
    if not isinstance(links, list):
        return 0
    out: list[Any] = []
    count = 0
    owed: dict[tuple[str, str], Mapping[str, Any]] = {}  # both introduced: a new-ID copy
    for link in links:
        if not (isinstance(link, dict) and str(link.get("to")) == old):
            out.append(link)
            continue
        key = (str(link.get("kind")), old)
        if key not in sides.links_t:
            out.append(link)
            continue
        if key in sides.links_o:
            if key in owed:  # a second copy in the merged file: it is the incoming one
                moved = dict(link)
                moved["to"] = new
                out.append(moved)
                owed.pop(key)
                count += 1
            else:
                out.append(link)
                owed[key] = sides.theirs_link(*key) or link
            continue
        moved = dict(link)
        moved["to"] = new
        out.append(moved)
        count += 1
    for theirs in owed.values():
        added = copy.deepcopy(dict(theirs))
        added["to"] = new
        out.append(added)
        count += 1
    data["links"] = out
    return count


def _rewrite_fields(data: dict[str, Any], sides: _Sides, old: str, new: str) -> int:
    count = 0
    for key in list(data):
        if key in _SKIP:
            continue
        value = data[key]
        if value == old:
            theirs, ours = sides.value(key, old)
            if theirs and not ours:
                data[key] = new
                count += 1
        elif isinstance(value, list) and old in value:
            theirs, ours = sides.value(key, old)
            if not theirs:
                continue
            if ours:
                if new not in value:
                    position = value.index(old) + 1
                    data[key] = [*value[:position], new, *value[position:]]
                    count += 1
            else:
                data[key] = [new if v == old else v for v in value]
                count += 1
    return count


def _at(data: Mapping[str, Any], path: tuple[Any, ...]) -> str | None:
    """The string at ``path`` (keys only) of ``data``, or None."""
    value: Any = data
    for key in path:
        if not isinstance(value, Mapping) or key not in value:
            return None
        value = value[key]
    return value if isinstance(value, str) else None


_ID_ONLY = re.compile(_ID)
_NO_TEXT = {"id", "links"}


def _rewrite_strings(value: Any, sides: _Sides, mapping: Mapping[str, str],
                     path: tuple[Any, ...] = ()) -> tuple[Any, int]:
    """Every ID mention in the frontmatter strings the incoming side introduced, mapped:
    a string that is the incoming side's as a whole, or, where both sides changed one
    string, its lines the incoming side inserted. Decided against the unmodified sides,
    the whole mapping at once. A field that is an ID or a list of IDs is
    ``_rewrite_fields``'s."""
    if isinstance(value, str):
        if len(path) <= 2 and _ID_ONLY.fullmatch(value):
            return value, 0
        place = (path, value)
        if place in sides.strings_t:
            return (value, 0) if place in sides.strings_o else swap_text(value, mapping)
        if "*" in path or place in sides.strings_o or place in sides.strings_b:
            return value, 0
        return _swap_lines(value, _at(sides.base, path), _at(sides.ours, path),
                           _at(sides.theirs, path), mapping)
    if isinstance(value, list):
        out, total = [], 0
        for item in value:
            item, n = _rewrite_strings(item, sides, mapping, (*path, "*"))
            out.append(item)
            total += n
        return out, total
    if isinstance(value, dict):
        out_d, total = {}, 0
        for key, item in value.items():
            if key in _NO_TEXT and not path:
                out_d[key] = item
                continue
            item, n = _rewrite_strings(item, sides, mapping, (*path, key))
            out_d[key] = item
            total += n
        return out_d, total
    return value, 0


def _inserted(base: list[str], side: list[str]) -> set[int]:
    """Indexes of ``side``'s lines that are not ``base``'s (by a line diff)."""
    from difflib import SequenceMatcher

    matched: set[int] = set()
    for _, b, size in SequenceMatcher(None, base, side, autojunk=False).get_matching_blocks():
        matched.update(range(b, b + size))
    return set(range(len(side))) - matched


def _aligned(merged: list[str], side: list[str], wanted: set[int],
             skip: set[int]) -> set[int]:
    """Indexes of ``merged``'s lines (``skip`` left out) that align with ``wanted`` lines of
    ``side``."""
    from difflib import SequenceMatcher

    keep = [i for i in range(len(merged)) if i not in skip]
    out: set[int] = set()
    matcher = SequenceMatcher(None, [merged[i] for i in keep], side, autojunk=False)
    for a, b, size in matcher.get_matching_blocks():
        out.update(keep[a + k] for k in range(size) if b + k in wanted)
    return out


def incoming_lines(merged: str, base: str | None, ours: str | None,
                   theirs: str | None) -> set[int]:
    """0-based indexes of ``merged``'s lines that the incoming side inserted and ours did
    not, decided by position: ours' insertions are aligned first, then the incoming
    side's among the remaining lines. Two identical lines, one added on each side, give
    one to each."""
    lines = merged.splitlines()
    b = (base or "").splitlines()
    o = (ours or "").splitlines()
    t = (theirs or "").splitlines()
    from_ours = _aligned(lines, o, _inserted(b, o), set())
    return _aligned(lines, t, _inserted(b, t), from_ours)


def _swap_lines(text: str, base: str | None, ours: str | None, theirs: str | None,
                mapping: Mapping[str, str]) -> tuple[str, int]:
    """``text`` with every ID mention mapped on the lines the incoming side inserted
    (``incoming_lines``, decided once from the unmodified text)."""
    if not swap_text(text, mapping)[1]:
        return text, 0
    incoming = incoming_lines(text, base, ours, theirs)
    out: list[str] = []
    count = 0
    for n, line in enumerate(text.splitlines(keepends=True)):
        if n in incoming:
            line, k = swap_text(line, mapping)
            count += k
        out.append(line)
    return "".join(out), count


def record(merged: str, base: str | None, ours: str | None, theirs: str | None,
           mapping: Mapping[str, str]) -> tuple[str, int]:
    """A record file other than the renumbered one, merged: the references the incoming
    side introduced are mapped; ours and the base's stay."""
    parsed = parse(merged)
    if parsed is None:
        return merged, 0
    data, body = parsed
    b, o, t = parse(base), parse(ours), parse(theirs)
    if t is None:
        return merged, 0
    sides = _Sides(b[0] if b else None, o[0] if o else None, t[0])
    # which strings and lines are incoming is decided once, on the unmodified text
    data, count = _rewrite_strings(data, sides, mapping)
    body, n = _swap_lines(body, b[1] if b else None, o[1] if o else None, t[1], mapping)
    count += n
    for old, new in mapping.items():
        count += _rewrite_links(data, sides, old, new)
        count += _rewrite_fields(data, sides, old, new)
    if count == 0:
        return merged, 0
    return dump(data, body), count


# --------------------------------------------------------------------------- test markers


def _dotted(node: ast.AST) -> str:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


_Owner = tuple[str | None, ast.AST | None, tuple[int, int, int]]


def _marker_owners(text: str | None, old: str) -> list[_Owner] | None:
    """``(qualified name, node, (line, start col, end col))`` of every ``mark.sr("<old>")``
    argument, owned by the innermost function or class it decorates or sits in (``None`` at
    module level); ``None`` when the text does not parse."""
    if text is None:
        return []
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    out: list[_Owner] = []
    owners = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)

    def visit(node: ast.AST, qual: str | None, owner: ast.AST | None) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, owners):
                visit(child, f"{qual}.{child.name}" if qual else child.name, child)
                continue
            if isinstance(child, ast.Call):
                name = _dotted(child.func)
                if name == "mark.sr" or name.endswith(".mark.sr"):
                    for arg in child.args:
                        if isinstance(arg, ast.Constant) and arg.value == old and \
                                arg.end_col_offset is not None and \
                                arg.lineno == arg.end_lineno:
                            out.append((qual, owner,
                                        (arg.lineno, arg.col_offset, arg.end_col_offset)))
            visit(child, qual, owner)

    visit(tree, None, None)
    return out


def _carriers(text: str | None, old: str) -> dict[str, set[str]]:
    """``{qualified name: source of each node so named}`` carrying a ``mark.sr("<old>")``."""
    out: dict[str, set[str]] = {}
    for qual, node, _ in _marker_owners(text, old) or []:
        if qual is not None and node is not None:
            out.setdefault(qual, set()).add(ast.get_source_segment(text or "", node) or "")
    return out


def markers(merged: str, base: str | None, ours: str | None, theirs: str | None,
            mapping: Mapping[str, str]) -> tuple[str, int]:
    """Test markers the incoming side introduced, attributed to the test node they decorate
    (a function or class whose marker theirs added and ours did not; when both sides added
    a node of that name, the merged node whose source is the incoming one). A marker outside
    any function or class goes by its line's position (``incoming_lines``)."""
    lines = merged.splitlines(keepends=True)
    count = 0
    for old, new in mapping.items():
        text = "".join(lines)
        found = _marker_owners(text, old)
        if not found:
            continue
        t_nodes, b_nodes, o_nodes = (_carriers(theirs, old), _carriers(base, old),
                                     _carriers(ours, old))
        by_line: set[int] | None = None
        chosen: list[tuple[int, int, int]] = []
        for qual, node, position in found:
            if qual is None:
                if by_line is None:
                    by_line = incoming_lines(text, base, ours, theirs)
                if position[0] - 1 in by_line:
                    chosen.append(position)
                continue
            if qual not in t_nodes or qual in b_nodes:
                continue
            if qual in o_nodes:  # both added a node of that name: by its source
                source = ast.get_source_segment(text, node) if node is not None else None
                if source not in t_nodes[qual] or source in o_nodes[qual]:
                    continue
            chosen.append(position)
        for lineno, start_col, end_col in sorted(chosen, key=lambda p: (p[0], -p[1])):
            line = lines[lineno - 1]
            # ast columns count UTF-8 bytes
            raw = line.encode("utf-8")
            quote = raw[start_col:start_col + 1].decode()
            raw = raw[:start_col] + f"{quote}{new}{quote}".encode() + raw[end_col:]
            lines[lineno - 1] = raw.decode("utf-8")
            count += 1
    return "".join(lines), count


# --------------------------------------------------------------------------- claims.yaml


def _baseline(text: str | None) -> set[tuple[str, str, str]]:
    if not text:
        return set()
    import yaml

    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return set()
    items = data.get("baseline") if isinstance(data, dict) else None
    return {(str(i.get("commit")), str(i.get("path")), str(i.get("nc")))
            for i in items or [] if isinstance(i, dict)}


_FIELD = re.compile(r"\b(commit|path|nc)\s*:\s*['\"]?([^,'\"}\s]+)")


def claims(merged: str, base: str | None, ours: str | None, theirs: str | None,
           mapping: Mapping[str, str]) -> tuple[str, int]:
    """Baseline entries the incoming side added that name an incoming NC."""
    introduced = (_baseline(theirs) - _baseline(base)) - (_baseline(ours) - _baseline(base))
    if not introduced:
        return merged, 0
    lines = merged.splitlines(keepends=True)
    count = 0
    # each baseline item: a "- " line and its continuation lines (more indented)
    i = 0
    while i < len(lines):
        if not lines[i].lstrip().startswith("- "):
            i += 1
            continue
        indent = len(lines[i]) - len(lines[i].lstrip())
        j = i + 1
        while j < len(lines) and lines[j].strip() and \
                len(lines[j]) - len(lines[j].lstrip()) > indent and \
                not lines[j].lstrip().startswith("- "):
            j += 1
        item = dict(_FIELD.findall("".join(lines[i:j])))
        key = (item.get("commit", ""), item.get("path", ""), item.get("nc", ""))
        old = key[2]
        if key in introduced and old in mapping:
            pattern = token(old)
            for k in range(i, j):
                lines[k], n = pattern.subn(mapping[old], lines[k])
                count += n
        i = j
    return "".join(lines), count


# --------------------------------------------------------------------------- trailers


_TRAILER = re.compile(r"^SR:.*$", re.MULTILINE)


def trailers(message: str, mapping: Mapping[str, str]) -> tuple[str, int]:
    """``SR:`` trailer lines of the pending commit message, mapped to the new IDs."""
    count = 0

    def swap(match: re.Match[str]) -> str:
        nonlocal count
        line = match.group(0)
        for old, new in mapping.items():
            line, n = token(old).subn(new, line)
            count += n
        return line

    return _TRAILER.sub(swap, message), count
