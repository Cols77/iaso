"""SR-660: a defect of iaso's own met in another project, and what of it may leave there.

Nothing is cleaned out of the project's text: the text that leaves is made again from iaso's own
source (the frames inside iaso, the words of the ``raise`` that ran, a few messages of Python
itself), so a path, a file name, a line of code or anyone's words cannot be in it. What cannot be
made that way is left out, and the case says so."""

from __future__ import annotations

import ast
import builtins
import functools
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

BY = "another project"          # who filed the case that arrives in iaso's own checkout
KINDS = ("hook-error", "job-failed", "landing-step")    # iaso's own steps; the others are about
#                                                 the project's records or are someone's words
LEFT_OUT = "its text was left out: it may hold the project's own words"
_FRAME = re.compile(r'^\s*File "(.+?)", line (\d+), in ([A-Za-z_]\w*|<\w+>)$', re.M)
_RAISED = re.compile(r"^([A-Za-z_][\w.]*)(?:: (.*))?$", re.S)
_NAME = re.compile(r"[a-z][a-z_-]{0,40}")
# messages whose whole matched text is iaso's or Python's own
_OWN_WORDS = re.compile(r"watchdog: hard limit [\d.]+s reached|returned non-zero exit status \d+"
                        r"|timed out after [\d.]+ seconds|list index out of range"
                        r"|maximum recursion depth exceeded"
                        r"|dictionary changed size during iteration")
_ERRNO = re.compile(r"\[Errno (\d+)\]")


def _setting(key: str) -> Any:
    from iaso.understand.dispatch import providers

    return providers.owner_settings().get(key)


def source() -> Path | None:
    """iaso's own checkout on this machine, named once in the owner's settings (DEC-1062)."""
    from iaso.selfdebug import looks_own

    path = Path(str(_setting("iaso_source") or "")).expanduser()
    return path if path.is_absolute() and looks_own(path) else None


def posts() -> bool:
    """Whether this machine's owner turned posting on; a project's shared settings never do
    (DEC-1066)."""
    return _setting("post_defects") is True


@functools.lru_cache(maxsize=1)
def _package() -> Path:
    import iaso

    return Path(iaso.__file__).resolve().parent


def _frames(log: str) -> list[tuple[str, int, str]]:
    """The frames of a traceback that are iaso's own code: ``(file in iaso, line, function)``.
    Each is looked up in iaso's source: an error's text can hold a line that looks like one."""
    out = []
    for file, line, name in _FRAME.findall(log):
        path = Path(os.path.abspath(file))
        if path.is_relative_to(_package()) and path.is_file() and (
                name in ("<module>", "<lambda>") or re.search(
                    rf"\bdef {re.escape(name)}\b", path.read_text("utf-8"))):
            out.append((path.relative_to(_package()).as_posix(), int(line), name))
    return out


def _raised_words(frame: tuple[str, int, str], said: str) -> str:
    """The words iaso's own source gives the error raised at ``frame``, ``…`` for each value in
    it; empty when ``said`` is not that text."""
    try:
        tree = ast.parse((_package() / frame[0]).read_text("utf-8"))
    except (OSError, SyntaxError, ValueError):
        return ""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Raise) or not isinstance(node.exc, ast.Call) \
                or not node.exc.args or not node.lineno <= frame[1] <= (node.end_lineno or 0):
            continue
        first = node.exc.args[0]
        parts = first.values if isinstance(first, ast.JoinedStr) else [first]
        words = [p.value if isinstance(p, ast.Constant) and isinstance(p.value, str) else None
                 for p in parts]
        if any(words) and re.fullmatch(
                "".join(".*" if w is None else re.escape(w) for w in words), said, re.S):
            return "".join("…" if w is None else w for w in words)
    return ""


def _type(name: str) -> str:
    """The error's type when it is Python's or iaso's own, looked up: a project's module can be
    named like one of Python's."""
    module, _, cls = name.rpartition(".")
    owner = sys.modules.get(module) if module else builtins
    own = not module or module.partition(".")[0] in {"iaso", *sys.stdlib_module_names}
    return name if own and hasattr(owner, cls) else "an error"


def _error(text: str, frames: list[tuple[str, int, str]]) -> str:
    """The last line of a failure, in iaso's and Python's own words only."""
    if whole := _OWN_WORDS.fullmatch(text):
        return whole.group()
    raised = _RAISED.match(text)
    if raised is None:
        return LEFT_OUT
    said = raised[2] or ""
    kind = _type(raised[1])
    if not said:
        return kind
    if words := _raised_words(frames[-1], said) if frames else "":
        return f"{kind}: {words}"
    if own := _OWN_WORDS.search(said):
        return f"{kind}: … {own.group()}"
    if errno := _ERRNO.search(said):
        return f"{kind}: [Errno {errno[1]}] {os.strerror(int(errno[1]))}"
    return f"{kind} ({LEFT_OUT})"


def stripped(case: dict[str, Any]) -> dict[str, str] | None:
    """What of a case may leave its project: ``{kind, target, detail, log}``; None for a case
    that is not about a step of iaso's own."""
    from iaso import __version__

    kind, target = str(case.get("kind")), str(case.get("target") or "")
    log, detail = str(case.get("log") or ""), str(case.get("detail") or "")
    if kind not in KINDS:
        return None
    if kind == "job-failed":
        target = target.rpartition("-")[0]      # the job's kind, without the digest of its inputs
        try:
            last = dict(json.loads(log))
        except (ValueError, TypeError):
            last = {}
        detail, log = str(last.get("message") or ""), ""
        step = str(last.get("step") or "")
        where = f"the step {step} of the job" if _NAME.fullmatch(step) else "a job"
    else:
        where = "a hook" if kind == "hook-error" else "a landing's own step"
    if not _NAME.fullmatch(target):
        target = "unnamed"
    frames = _frames(log)
    said = _error(detail.strip(), frames) if detail.strip() else "no error text"
    lines = [f"IASO {__version__}, in {where} ({target}), met in another project."]
    if frames:
        lines += ["In IASO's own code:",
                  *(f"  src/iaso/{f}:{n} in {name}" for f, n, name in frames)]
    else:
        lines.append("Missing: nothing shows where in IASO it failed.")
    return {"kind": kind, "target": target, "detail": f"{target}: {said}", "log": "\n".join(lines)}


def pass_on(root: Path | str, case: dict[str, Any]) -> str:
    """Open the case, stripped, in iaso's own checkout and end it here; the id it has there, or
    ``""`` when nothing may leave or no checkout is named."""
    from iaso import debug

    there, what = source(), stripped(case)
    if there is None or what is None:
        return ""
    new = debug.open_case(
        there, id=f"far-{what['kind']}-{debug._same(what['detail'] + what['log'])}",
        session=BY, by=BY, **what)
    if new:
        debug.finish(root, str(case["id"]), closed=f"passed on to IASO's own checkout as {new}")
    return new or ""
