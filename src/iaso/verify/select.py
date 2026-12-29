"""Covering-test selection for a set of changed paths (spec 7.2, ruling R5).

Priority (SR-110, when a function record exists and ``verify.coverage`` is not ``off``): for a
changed source file the record has seen, the tests that executed a changed function come
first; the import-closure rules below then apply only to a file no recorded test executed, to a
change outside every function, and to a file with a changed function no recorded test executes
(``Selection.unrecorded``, said in ``Selection.notes``). Otherwise, and after those:

Priority: tests ``verified_by`` requirements whose ``implemented_by`` ends or record files
changed; tests that mention a changed path literally; tests whose import closure reaches a
changed file, nearest first; tests matched by naming. Documentation selects nothing; shared
test infrastructure adds nothing (it makes a full run pending); a changed source file with no
covering test adds a bounded, deterministic sample of the nearest tests; the turn budget
defers the overflow. Estimates are recorded test durations times ``scale``, the pace observed
in earlier runs (wall clock over estimate, from the evidence index), and they fill only
``verify.fill_fraction`` of the budget, so a selection slower than its estimate still ends
well before the hard limit. A selection never names a directory, so it never runs the whole suite.

The infrastructure matcher and documentation rule are extracted from pi-agent-factory's
``coherence/integration/failure_policy.py`` (``InfrastructureMatcher``,
``is_documentation``).
"""

from __future__ import annotations

import fnmatch
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import PurePosixPath
from typing import Any

from iaso.contracts import Selection, SelectionReason

_DOC_SUFFIXES = frozenset({".md", ".rst"})
_PRIORITY: Mapping[str, int] = {"verified_by": 0, "literal": 1, "import": 2, "naming": 3,
                                "sample": 4}


def coverage_off(vcfg: Any) -> bool:
    """``verify.coverage: off`` (YAML reads an unquoted ``off`` as false: both mean off)."""
    value = getattr(vcfg, "coverage", "auto")
    return value is False or str(value).strip().lower() in ("off", "false", "no")


def normalize_path(raw: str) -> str | None:
    """A repository-relative POSIX path, or None when unsafe."""
    text = str(raw).replace("\\", "/").strip()
    while text.startswith("./"):
        text = text[2:]
    text = text.rstrip("/")
    if not text or text.startswith("/") or (len(text) > 1 and text[1] == ":"):
        return None
    parts = text.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    return text


def is_documentation(path: str) -> bool:
    """``docs/**`` and ``*.md``/``*.rst`` outside ``.iaso/``."""
    pure = PurePosixPath(path)
    if pure.parts and pure.parts[0] == ".iaso":
        return False
    return pure.parts[0] == "docs" or pure.suffix.lower() in _DOC_SUFFIXES


def without_version(text: str) -> str:
    """A pyproject.toml's text without its ``[project]`` version line. The landing bumps that
    line (SR-377), which changes no test, so it is no shared test infrastructure change (owner,
    DEC-551: the pytest configuration, conftest.py and the lock file are)."""
    out: list[str] = []
    table = ""
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("["):
            table = stripped
        elif table == "[project]" and stripped.split("=", 1)[0].strip() == "version":
            continue
        out.append(line)
    return "".join(out)


def is_pyproject(rel: str) -> bool:
    return PurePosixPath(rel).name.casefold() == "pyproject.toml"


def infra_digest(rel: str, path: Any) -> str:
    """The hash a full run records for a shared test infrastructure file: a pyproject.toml
    without its version line, any other file as it is."""
    from iaso.normalize import file_digest, sha256_text

    if is_pyproject(rel):
        try:
            return sha256_text(without_version(path.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError):
            pass
    return file_digest(path)


def matches_infra(path: str, globs: Iterable[str]) -> bool:
    """``**/<name>`` matches that name at any depth; other patterns are fnmatch globs on
    the whole path. Case-insensitive, so a case-insensitive checkout fails toward pending."""
    candidate = path.casefold()
    for pattern in globs:
        folded = str(pattern).casefold()
        if folded.startswith("**/"):
            tail = folded[3:]
            if fnmatch.fnmatchcase(candidate, tail) or fnmatch.fnmatchcase(candidate,
                                                                            "*/" + tail):
                return True
        elif fnmatch.fnmatchcase(candidate, folded):
            return True
    return False


def _strip_root(parts: Sequence[str], roots: Iterable[str]) -> list[str]:
    roots = {r.strip("/") for r in roots}
    if parts and parts[0] in roots:
        return list(parts[1:])
    return list(parts)


def nearest_tests(path: str, tests: Sequence[str], source_dirs: Iterable[str],
                  test_dirs: Iterable[str], limit: int) -> list[str]:
    """The ``limit`` tests nearest ``path`` by directory, deterministically."""
    src_parent = PurePosixPath(path).parent
    dirs = _strip_root(src_parent.parts, source_dirs)

    def rank(test: str) -> tuple[int, str]:
        parent = PurePosixPath(test).parent
        if parent == src_parent:
            return (-1, test)
        tparts = set(_strip_root(parent.parts, test_dirs))
        for k in range(len(dirs)):
            if dirs[len(dirs) - 1 - k] in tparts:
                return (k, test)
        return (len(dirs), test)

    return sorted(tests, key=rank)[:limit]


class _Ordered:
    """Selection entries in priority order; a file absorbs its earlier node entries."""

    def __init__(self) -> None:
        self.items: list[str] = []
        self.reasons: dict[str, SelectionReason] = {}
        self._split: set[str] = set()       # the files entered node by node so far

    def add(self, entry: str, reason: SelectionReason) -> None:
        if entry in self.reasons:
            return
        file = entry.split("::", 1)[0]
        if file in self.reasons:
            return  # the whole file is already selected
        if "::" in entry:
            self._split.add(file)
        elif entry in self._split:
            nodes = [i for i in self.items if i.startswith(entry + "::")]
            if nodes:
                at = self.items.index(nodes[0])
                first_reason = self.reasons[nodes[0]]
                for n in nodes:
                    self.items.remove(n)
                    del self.reasons[n]
                self.items.insert(at, entry)
                self.reasons[entry] = first_reason
                return
        self.items.append(entry)
        self.reasons[entry] = reason


def with_families(durations: Mapping[str, float]) -> dict[str, float]:
    """``durations`` with, for each parametrized test, the sum of its ids under its node."""
    out = dict(durations)
    family: dict[str, float] = {}
    for key, value in durations.items():
        cut = key.find("[", key.find("::"))
        if "::" in key and cut > 0:
            family[key[:cut]] = family.get(key[:cut], 0.0) + float(value)
    for base, total in family.items():
        out.setdefault(base, total)
    return out


def expected_duration(entry: str, nodes_of: Callable[[str], list[str]],
                      durations: Mapping[str, float], default_s: float) -> float:
    """Expected seconds: known node durations (``with_families``), ``default_s`` once for any
    unknown remainder."""
    if "::" in entry:
        value = durations.get(entry)
        return round(float(value), 6) if value is not None else default_s
    total = 0.0
    unknown = False
    nodes = nodes_of(entry)
    for node in nodes:
        value = durations.get(node)
        if value is None:
            unknown = True
        else:
            total += float(value)
    if unknown or not nodes:
        total += default_s
    return round(total, 6)


def _function_tests(funcmap: Any, env_key: str | None, path: str, test_set: set[str]
                    ) -> tuple[list[str], list[str], bool, bool]:
    """``(tests that executed a changed function of path, unrecorded changed functions,
    the module part changed, anything changed at all)`` for a file the record has seen."""
    from iaso.verify.funcmap import MODULE

    tests: list[str] = []
    unrecorded: list[str] = []
    module = False
    changes = funcmap.functions_changed([path])
    for change in changes:
        if change.qualname == MODULE:
            module = True
            continue
        found = [n for n in funcmap.tests_executing(path, change.qualname, env_key)
                 if n.split("::", 1)[0] in test_set]
        if found:
            tests += [n for n in found if n not in tests]
        else:
            unrecorded.append(change.qualname)
    return tests, unrecorded, module, bool(changes)


def select_tests(core: Any, tmap: Any, changed: Iterable[str], *,
                 budget_s: float | None = None,
                 durations: Mapping[str, float] | None = None,
                 scale: float = 1.0, funcmap: Any = None,
                 env_key: str | None = None) -> Selection:
    """The covering selection of ``changed`` (spec 7.2; SR-110 with a ``funcmap``)."""
    config = core.config
    vcfg = config.verify
    budget = float(vcfg.turn_budget_s if budget_s is None else budget_s)
    fill = budget * min(max(float(getattr(vcfg, "fill_fraction", 1.0)), 0.05), 1.0)
    scale = max(float(scale or 1.0), 1.0)
    durations = with_families(durations or {})
    root = core.root
    norm = []
    for raw in changed:
        rel = normalize_path(raw)
        if rel and rel not in norm:
            norm.append(rel)
    docs = [p for p in norm if is_documentation(p)]
    infra = sorted(p for p in norm if p not in docs and matches_infra(p, vcfg.infra_globs))
    rest = [p for p in norm if p not in docs and p not in infra]
    rest = [p for p in rest if not (root / p).is_dir()]
    test_set = set(tmap.test_files)
    source_dirs = tuple(config.source_dirs)

    def is_source(path: str) -> bool:
        # the one source definition the trace shares (flat layouts and root files included)
        from iaso.trace import is_code_path

        return is_code_path(config, path)

    candidates: list[tuple[int, int, str, str, SelectionReason]] = []
    covered: dict[str, bool] = {p: False for p in rest}
    use_funcs = funcmap is not None and not coverage_off(vcfg)
    unrecorded: list[str] = []
    notes: list[str] = []
    recorded_files: set[str] | None = None
    for path in rest:
        # "closure": every test the import rules name; "unknown": only the tests nothing
        # was recorded for (the function record decides about the others)
        closure = "closure"
        if use_funcs and path not in test_set and funcmap.is_recorded(path, env_key):
            tests, missing, module, any_change = _function_tests(funcmap, env_key, path,
                                                                 test_set)
            for test in tests:
                candidates.append((0, -1, test, test, "executed"))
                covered[path] = True
            for name in missing:
                unrecorded.append(f"{path}::{name}")
                notes.append(f"no recorded test executes {name} ({path}): selected by the "
                             "import closure of the file")
            if any_change and not missing and not module:
                closure = "unknown"
                if recorded_files is None:
                    recorded_files = funcmap.recorded_files(env_key)
                covered[path] = True
        for rid in tmap.implemented.get(path, ()):
            for test in tmap.records.get(rid, ()):
                if test.split("::", 1)[0] in test_set:
                    candidates.append((0, 0, "", test, "verified_by"))
                    covered[path] = True

        def named(test: str, closure: str = closure,
                  known: set[str] = recorded_files or set()) -> bool:
            return closure == "closure" or test not in known

        for test in tmap.mentions(path):
            if named(test):
                candidates.append((1, 0, test, test, "literal"))
                covered[path] = True
        if path in test_set:
            candidates.append((2, 0, path, path, "import"))
            covered[path] = True
        for test, depth in tmap.importers.get(path, {}).items():
            if named(test):
                candidates.append((2, depth, test, test, "import"))
                covered[path] = True
        for test in tmap.naming.get(path, ()):
            if named(test):
                candidates.append((3, 0, test, test, "naming"))
                covered[path] = True
    candidates.sort(key=lambda c: (c[0], c[1], c[2]))
    ordered = _Ordered()
    for _, _, _, entry, reason in candidates:
        ordered.add(entry, reason)
    unknown = tuple(p for p in rest if not covered[p] and is_source(p))
    sampled: list[str] = []
    for path in unknown:
        pool = [t for t in tmap.test_files if t not in ordered.reasons]
        for test in nearest_tests(path, pool, source_dirs, config.test_dirs, vcfg.sample_size):
            if len(sampled) >= vcfg.sample_size:
                break
            if test not in ordered.reasons:
                ordered.add(test, "sample")
                sampled.append(test)
    chosen: list[str] = []
    deferred: list[str] = []
    total = 0.0
    for entry in ordered.items:
        cost = scale * expected_duration(entry, tmap.nodes_of, durations, vcfg.default_test_s)
        if not chosen and not deferred and cost > budget + 1e-9 and "::" not in entry:
            # one file longer than the whole turn: take the nodes that fit the fill (at
            # least one), so the run ends inside its budget and the rest is deferred
            parts = tmap.nodes_of(entry)
            if len(parts) > 1:
                for node in parts:
                    node_cost = scale * expected_duration(node, tmap.nodes_of, durations,
                                                          vcfg.default_test_s)
                    ordered.reasons[node] = ordered.reasons[entry]
                    if deferred or (chosen and total + node_cost > fill + 1e-9):
                        deferred.append(node)
                        continue
                    chosen.append(node)
                    total += node_cost
                continue
        if deferred or (chosen and total + cost > fill + 1e-9):
            deferred.append(entry)
            continue
        chosen.append(entry)
        total += cost
    return Selection(changed=tuple(norm), nodes=tuple(chosen),
                     reasons={k: v for k, v in ordered.reasons.items()},
                     deferred=tuple(deferred), sampled=tuple(sampled),
                     unknown_coverage=unknown, infra_changed=tuple(infra),
                     doc_only=bool(norm) and len(docs) == len(norm),
                     expected_s=round(total, 6), unrecorded=tuple(unrecorded),
                     notes=tuple(notes))
