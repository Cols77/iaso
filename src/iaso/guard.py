"""The guard: what the agent's shell and edit tools may never do (concept 4.6 check 2; SP7 4.3,
re-aligned with SP8 in ``docs/specs/sp7-realign-sp8.md`` slice 6).

One table, three readers that agree by construction:

- the plugin's ``pre-tool`` command hook (``iaso.hosts.claude_code.pretool``) denies with
  ``denied(tool, tool_input)``;
- the legacy per-repository install writes ``permissions.deny`` rules from the rows marked
  ``legacy`` (``install.deny_rules``);
- the mod's ``tool.call`` hook (SP7 5.9) reads ``plugin/hooks/guard.gen.ts``, generated from
  this table by ``scripts/build_plugin.py``.

A row names a iaso command by its words. Some commands are the owner's only with their proof:
``conflict choose`` and ``owner`` carry ``--prompt <digest>`` of the owner's typed command (the
command re-checks that digest) and the owner's relayed words. Without the proof they are
denied; with it they reach the command, which re-checks it. ``mod hello|press|typed`` are
the mod's alone (the key never leaves it).
Every launcher spelling counts: ``iaso``, ``iaso.exe``, ``iaso.cmd``, ``<path>/bin/iaso``,
``<path>/scripts/iaso``, ``uv run [--no-sync] iaso``, ``python -m iaso``
and ``<path>/python(.exe) -m iaso``, also
inside ``sh -c``/``bash -c`` strings, ``$( )``, backquotes and after ``env``/``exec``.

Standard library only: the hook imports it on every guarded tool call."""

from __future__ import annotations

import posixpath
import re
import shlex
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

MARKER_NAME = "IASO_AGENT_SESSION"
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
PROOF = "--prompt"


@dataclass(frozen=True)
class Row:
    """One guarded command: ``words`` after the launcher (the first is the verb, the others
    must follow it), ``first_of`` alternatives for the word after the verb, ``unless`` the
    option that carries the owner's proof (``None``: always denied), ``legacy`` whether the
    per-repository install writes a ``permissions.deny`` rule for it."""

    words: tuple[str, ...]
    why: str
    unless: str | None = None
    legacy: bool = False
    first_of: tuple[str, ...] = ()

    @property
    def name(self) -> str:
        tail = ("|".join(self.first_of),) if self.first_of else ()
        return " ".join((*self.words, *tail))


_OWNER = "only the owner can do this, in their own terminal or by a button"
_TYPED = ("only the owner's typed command does this: run it with --prompt and the digest of "
          "the owner's message that is exactly that command")
_MOD = "this is the iaso panel's own step; only a press in the panel runs it"
_LOG = "the prompt hook logs the owner's messages itself"
_ANSWER = "iaso's own hook logs the owner's answers itself"

TABLE: tuple[Row, ...] = (
    Row(("ui",), _OWNER, legacy=True),
    Row(("approve",), _OWNER, legacy=True),
    Row(("revoke",), _OWNER, legacy=True),
    Row(("tests", "waive"), _OWNER, legacy=True),
    Row(("config", "auto-approve"), _OWNER, legacy=True),
    Row(("workcopy", "migrate"), _OWNER, legacy=True),   # SR-535: the owner's clean-up
    Row(("loops", "repair", "--apply"), _OWNER),   # SR-291 EX-11: the dry run stays open
    Row(("config", "evaluator"), _OWNER, legacy=True),   # SR-434
    Row(("config", "runner"), _OWNER, legacy=True),
    Row(("config", "show"), _OWNER, legacy=True),
    Row(("computers",), _OWNER, first_of=("add", "remove")),   # SR-721
    Row(("turn", "start"), _LOG, legacy=True),
    Row(("hook", "prompt"), _LOG, legacy=True),
    # SR-210: an answer feeds the judge's approval; a forged one must not reach the log
    Row(("hook", "question-answer"), _ANSWER, legacy=True),
    # the legacy rule denies it outright (a prefix rule cannot see --prompt); the hook lets the
    # owner's relayed choice through to the command, which re-checks it (sp6 8.4)
    Row(("conflict", "choose"), _TYPED, unless=PROOF, legacy=True),
    # SP7 7.2's one choke point for owner actions, the agent's form carrying the owner's words
    Row(("owner",), _TYPED, unless=PROOF),
    # SP7 5.5, 5.7: the mod's handshake, its button press and its log of a typed command
    Row(("mod",), _MOD, legacy=True, first_of=("hello", "press", "typed")),
)

REASON = ("iaso: refused: `{form}` {why}. The agent never runs it for the owner; tell the owner "
          "what it would do and let them do it.")
MARKER_REASON = ("iaso: refused: the command names the agent session marker; the agent never "
                 "reads, changes or removes it.")
LOG_REASON = ("iaso: refused: iaso's log under .iaso/log/ is written by iaso alone; the agent "
              "never edits it.")
OWNER_REASON = ("iaso: refused: the owner store holds the owner's own words, written by iaso's "
                "hooks alone; the agent never edits it.")
# a record written by hand never reaches the judge, so its loop waits forever (SR-593, SR-595)
RECORD_REASON = ("iaso: refused: records (intents, requirements, decisions, features) are "
                 "written only through `iaso capture --prompt <digest> --file <doc.json>`, "
                 "which sends them to the judge; to reword one, capture an \"updates\" entry: "
                 "{\"updates\": [{\"id\": \"SR-###\", \"statement\": ..., \"examples\": [...]}]}.")

# --------------------------------------------------------------------------- launchers

_PY = re.compile(r"^(?:python(?:3(?:\.\d+)?)?|py)(?:\.exe)?$", re.IGNORECASE)
_IASO = re.compile(r"^iaso(?:\.exe|\.cmd|\.bat)?$", re.IGNORECASE)
_SHELLS = re.compile(r"^(?:ba|z|da|k)?sh(?:\.exe)?$", re.IGNORECASE)
_PWSH = re.compile(r"^(?:powershell|pwsh)(?:\.exe)?$", re.IGNORECASE)
_PREFIX_WORDS = {"env", "exec", "command", "nohup", "time", "sudo", "builtin", "nice"}
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _base(word: str) -> str:
    return re.split(r"[\\/]", word)[-1].strip("\"'")


def iaso_args(words: Sequence[str]) -> list[str] | None:
    """The arguments a command passes to iaso (after the launcher), or ``None`` when it does
    not run iaso. ``words`` is one simple command, already split."""
    rest = list(words)
    while rest and (_ASSIGN.match(rest[0]) or rest[0] in _PREFIX_WORDS
                    or (rest[0].startswith("-") and rest[0] != "-")):
        rest.pop(0)
    if not rest:
        return None
    head = _base(rest[0])
    if _IASO.match(head):
        return rest[1:]
    if head in ("uv", "uv.exe", "uvx", "uvx.exe"):
        tail = rest[1:]
        if tail and tail[0] == "run":
            tail = tail[1:]
        while tail and tail[0].startswith("-"):
            option = tail.pop(0)
            if option in ("--with", "--python", "-p", "--project", "--directory", "--group",
                          "--extra", "--env-file", "--from") and tail:
                tail.pop(0)
        if tail and _IASO.match(_base(tail[0])):
            return tail[1:]
        return iaso_args(tail) if tail else None
    if _PY.match(head):
        tail = rest[1:]
        while tail and tail[0].startswith("-") and tail[0] != "-m":
            tail.pop(0)
        if tail[:1] == ["-m"] and len(tail) > 1 and tail[1] in ("iaso", "iaso.cli",
                                                                 "iaso.__main__"):
            return tail[2:]
        if tail[:1] and tail[0].startswith("-miaso"):
            return tail[1:]
    return None


def _words(segment: str) -> list[str]:
    # a Windows drive path keeps its backslashes: posix shlex would read them as escapes
    segment = re.sub(r"(?<!\w)[A-Za-z]:\\\S*", lambda m: m.group().replace("\\", "\\\\"), segment)
    try:
        return shlex.split(segment, posix=True)
    except ValueError:
        return segment.split()


def _inner_scripts(words: Sequence[str]) -> list[str]:
    """``sh -c "..."`` and friends: the script string, read as a command of its own."""
    out = []
    rest = [w for w in words if not _ASSIGN.match(w)]
    while rest and rest[0] in _PREFIX_WORDS:
        rest.pop(0)
    if rest and rest[0] == "eval":
        return [" ".join(rest[1:])]
    if rest and _PWSH.match(_base(rest[0])):
        for n, word in enumerate(rest[1:], 1):
            if word.lower() in ("-command", "-c") and n + 1 < len(rest):
                return [" ".join(rest[n + 1:])]
        return []
    if rest and _SHELLS.match(_base(rest[0])):
        for n, word in enumerate(rest[1:], 1):
            if word.startswith("-") and "c" in word.lstrip("-") and n + 1 < len(rest):
                out.append(rest[n + 1])
                break
    return out


_HEREDOC = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")


def _without_heredocs(text: str) -> str:
    """The command line without here-document bodies (a commit message is data, not a
    command)."""
    out: list[str] = []
    waiting: list[tuple[str, bool]] = []
    for line in text.split("\n"):
        if waiting:
            delim, strip_tabs = waiting[0]
            if (line.lstrip("\t") if strip_tabs else line).strip() == delim:
                waiting.pop(0)
            continue
        out.append(line)
        for match in _HEREDOC.finditer(line):
            waiting.append((match.group(2), match.group(0).startswith("<<-")))
    return "\n".join(out)


# ; && || and a lone & end a statement; a pipe does not, so `cat <<X | bash` stays one
_STATEMENT = re.compile(r"""'[^']*'|"(?:\\.|[^"\\])*"|(&&|\|\||;|(?<![<>|])&(?!>))""")
_REDIRECT = re.compile(r"""\d*(?:<<-?\s*['"]?\w+['"]?|&?>>?&?\s*[^\s;&|<>]+|<\s*[^\s;&|<>]+)""")
_COMMENT = re.compile(r"""('(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*")|(?<![^\s;])#[^\n]*""")
_MARK = "__heredoc__"


_KEYWORDS = {"if", "then", "else", "elif", "do", "while", "until", "!", "coproc"}
# they run a command named further on, after options of their own
_WRAPPERS = _PREFIX_WORDS | {"rtk", "proxy", "timeout", "stdbuf", "setsid", "ionice", "flock",
                             "uv", "uv.exe", "uvx", "uvx.exe"}


def _reads_script(words: Sequence[str]) -> str:
    """``"python"`` or ``"shell"`` when this simple command runs its standard input as a
    script, else ``""`` (it names a script, ``-c`` or ``-m``: its input is data). shortcut:
    perl, node, a group (``{ python3 -; } <<X``) and a script written to a file first are not
    seen; the merge check names a made-up entry whatever wrote it."""
    rest = list(words)
    while rest and (_ASSIGN.match(rest[0]) or rest[0] in _KEYWORDS):
        rest.pop(0)
    if not rest:
        return ""
    if _base(rest[0]) in _WRAPPERS or (iaso_args(rest) or [])[:1] == ["heavy"]:
        # whichever options take a value, any interpreter further on may be the one run
        return next(filter(None, (_stdin_script(rest[n:]) for n in range(1, len(rest)))), "")
    return _stdin_script(rest)


def _stdin_script(words: Sequence[str]) -> str:
    """``_reads_script`` for a command that starts at the interpreter itself."""
    head = _base(words[0])
    if not (_PY.match(head) or _SHELLS.match(head)):
        return ""
    kind = "python" if _PY.match(head) else "shell"
    # options whose value is the next word, also at the end of a cluster (``-euo pipefail``)
    valued = r"-[A-Za-z]*[WX]" if kind == "python" else r"[-+][A-Za-z]*[oO]|--rcfile|--init-file"
    args = iter(words[1:])
    for word in args:
        if word == "-" or (kind == "shell" and re.fullmatch(r"-[A-Za-z]*s[A-Za-z]*", word)):
            return kind
        if (kind == "python" and word[:2] in ("-c", "-m")) \
                or (kind == "shell" and re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", word)):
            return ""
        if re.fullmatch(valued, word):
            next(args, None)
        elif not word.startswith(("-", "+") if kind == "shell" else "-"):
            return ""
    return kind


def _fed_to(line: str, start: int) -> str:
    """What runs the here-document opened at ``line[start:]``: the command it is written on,
    or one that command is piped into (``_reads_script``)."""
    marked = f"{line[:start]} {_MARK} {line[start:]}"
    cuts = [0, *(m.start(1) for m in _STATEMENT.finditer(marked) if m.group(1)), len(marked)]
    for begin, end in zip(cuts, cuts[1:], strict=False):
        statement = marked[begin:end].lstrip(";&| ")
        if _MARK not in statement:
            continue
        fed = False
        for segment in _segments(statement):
            fed = fed or _MARK in segment
            if fed:
                kind = _reads_script(_words(_REDIRECT.sub(" ", segment.replace(_MARK, " "))))
                if kind:
                    return kind
    return ""


def _with_scripts(text: str) -> str:
    """``_without_heredocs``, but a body an interpreter runs stays, without its comments: it
    is part of the command. For the checks that look for a path."""
    out: list[str] = []
    waiting: list[tuple[str, bool, str]] = []
    body: list[str] = []
    opener = ""

    def close() -> None:
        kind = waiting.pop(0)[2]
        if kind:
            script = "\n".join(body)
            if kind == "shell":
                script = _with_scripts(script)   # it may hold data here-documents of its own
            out.append(_COMMENT.sub(lambda m: m.group(1) or "", script))
        body.clear()

    for line in text.split("\n"):
        if waiting:
            delim, strip_tabs, _ = waiting[0]
            if (line.lstrip("\t") if strip_tabs else line).strip() == delim:
                close()
            else:
                body.append(line)
            continue
        out.append(line)
        if line.endswith("\\") and not _HEREDOC.search(line):
            opener += line[:-1]
            continue
        whole, opener = opener + line, ""
        for match in _HEREDOC.finditer(line):
            start = len(whole) - len(line) + match.start()
            waiting.append((match.group(2), match.group(0).startswith("<<-"),
                            _fed_to(whole, start)))
    while waiting:   # never closed: the shell feeds the rest in all the same
        close()
    return "\n".join(out)


def _segments(text: str) -> list[str]:
    """Split a command line into simple commands at ``;``, ``&&``, ``||``, ``|``, ``&``,
    newlines and parentheses outside quotes, and at ``$( )`` and backquotes anywhere but
    single quotes (their content is a command of its own)."""
    segments: list[str] = []
    current: list[str] = []
    # the stack of contexts: "'" or '"' (quoted), "(" ($( ) substitution), "`" (backquote)
    stack: list[str] = []

    def cut() -> None:
        segments.append("".join(current))
        current.clear()

    i = 0
    while i < len(text):
        char = text[i]
        top = stack[-1] if stack else ""
        if top == "'":
            if char == "'":
                stack.pop()
            current.append(char)
            i += 1
            continue
        if char == "\\" and i + 1 < len(text):
            current.append(text[i:i + 2])
            i += 2
            continue
        if top == '"':
            if char == '"':
                stack.pop()
                current.append(char)
            elif text.startswith("$(", i):
                stack.append("(")
                cut()
                i += 2
                continue
            elif char == "`":
                stack.append("`")
                cut()
            else:
                current.append(char)
            i += 1
            continue
        # unquoted, or inside a substitution
        if char in "'\"":
            stack.append(char)
            current.append(char)
        elif text.startswith("$(", i):
            stack.append("(")
            cut()
            i += 2
            continue
        elif char == "`":
            if top == "`":
                stack.pop()
            else:
                stack.append("`")
            cut()
        elif char == ")" and top == "(":
            stack.pop()
            cut()
        elif text.startswith(("&&", "||"), i):
            cut()
            i += 2
            continue
        elif char in ";|&\n(){}":
            cut()
        else:
            current.append(char)
        i += 1
    cut()
    return [s for s in segments if s.strip()]


def commands(text: str, depth: int = 0) -> list[list[str]]:
    """Every simple command in a shell command line, split into words (also those inside
    ``$( )``, backquotes and ``sh -c`` strings)."""
    found: list[list[str]] = []
    for segment in _segments(_without_heredocs(text or "")):
        words = _words(segment)
        if not words:
            continue
        found.append(words)
        if depth < 3:
            for script in _inner_scripts(words):
                found.extend(commands(script, depth + 1))
    return found


def _has_option(args: Sequence[str], option: str) -> bool:
    return any(a == option or a.startswith(option + "=") for a in args)


def _row_for(args: Sequence[str]) -> Row | None:
    if not args:
        return None
    for row in TABLE:
        verb, *more = row.words
        if args[0] != verb:
            continue
        tail = list(args[1:])
        if any(word not in tail for word in more):
            continue
        if row.first_of:
            after = [a for a in tail if not a.startswith("-")]
            if not after or after[0] not in row.first_of:
                continue
        return row
    return None


_OWNER_PATHS = re.compile(r"\.iaso/log\b|iaso-owner")
STORE_REASON = ("iaso: refused: a shell command naming iaso's log (.iaso/log) or the owner "
                "store is the owner's and iaso's alone; the agent never runs one. To change a "
                "source file or a test that only mentions them, use the edit or write tool, not a "
                "script in a here-document.")


# SR-721: this computer's key and the list of those whose verdicts count; the same shortcut as
# ``_LEVELS_FILE``
_COMPUTERS_FILE = re.compile(r"\.config\b.*\biaso/+computers?(?![\w-])", re.S)
COMPUTERS_REASON = ("iaso: refused: this computer's signing key and the owner's list of "
                    "computers are theirs and iaso's alone; to read the list, use iaso computers.")
IDEAS_REASON = ("iaso: refused: the idea ledger is written by iaso alone, so nobody passes an idea "
                "off as the owner's; read and change it with iaso ideas.")


# never a level of its own (``levels``): who writes this file switches off every other check
LEVELS_REASON = ("iaso: refused: ~/.config/iaso/levels says how hard iaso's checks bite on this "
                 "machine, and only the owner writes it; to read it, use iaso levels; iaso "
                 "levels set gives the loop of this work copy its own.")
# shortcut: the file named, or a copy or move into its folder; a path a script builds, or
# another HOME, is not seen: this stops a slip, not an agent set on it
_LEVELS_FILE = re.compile(r"\.config/+iaso\b.*\blevels\b|\.config\b.*\biaso/+levels(?![\w.-])|"
                          r"\b(?:cp|mv|ln|install|rsync)\b[^;&|\n]*\.config/+iaso/?[\"']?\s*"
                          r"(?:$|[;&|\n])", re.S)
# nothing but one plain read of it; with anything beside it, the command is refused as before
_LEVELS_READ = re.compile(r" *(?:cat|head|tail|wc|ls|stat)(?: +-\w+| +\d+)* +"
                          r"(?:~|\$HOME|(?:[A-Za-z]:)?/[\w./-]+)/\.config/iaso/levels"
                          r"(?: +2> ?/dev/null)?\s*")


def denied_command(text: str) -> str | None:
    """The plain reason the shell command ``text`` is refused, or ``None``."""
    if MARKER_NAME in (text or ""):
        return MARKER_REASON
    run = _with_scripts(text or "")
    if _LEVELS_FILE.search(run.replace("\\", "/")) and not _LEVELS_READ.fullmatch(text):
        return LEVELS_REASON
    if _COMPUTERS_FILE.search(run.replace("\\", "/")):
        return COMPUTERS_REASON
    if _OWNER_PATHS.search(run.replace("\\", "/")):   # SR-538
        return STORE_REASON
    if "iaso-ideas.json" in run:   # SR-646
        return IDEAS_REASON
    for words in commands(text):
        args = iaso_args(words)
        if args is None:
            continue
        row = _row_for(args)
        if row is None:
            continue
        if row.unless and _has_option(args, row.unless):
            continue
        chosen = [a for a in args[1:] if a in row.first_of][:1]
        form = "iaso " + " ".join((*row.words, *chosen))
        return REASON.format(form=form, why=row.why)
    return None


def _paths(tool_input: Mapping[str, Any]) -> Iterable[str]:
    for key in ("file_path", "notebook_path", "path"):
        value = tool_input.get(key)
        if isinstance(value, str):
            yield value
    for edit in tool_input.get("edits") or ():
        if isinstance(edit, Mapping) and isinstance(edit.get("file_path"), str):
            yield edit["file_path"]


def _inside(path: str, folder: str) -> bool:
    """``path``, absolute or relative, names ``folder`` or something in it, however it is
    spelled (``./``, ``../``, ``\\``, other case: two of the platforms ignore it)."""
    norm = posixpath.normpath("/" + path.replace("\\", "/")).lower() + "/"
    return f"/{folder}/" in norm


def is_record_file(path: str) -> bool:
    from iaso import access  # SR-593: the record files are a row of the access table

    row = access.row_for(path)
    return row is not None and row.name == "record_files"


def denied(tool: str, tool_input: Mapping[str, Any] | None) -> str | None:
    """The plain reason the tool call is refused, or ``None`` (allowed): the one function the
    ``pre-tool`` hook asks."""
    tool_input = tool_input if isinstance(tool_input, Mapping) else {}
    if tool == "Bash" or tool == "PowerShell":
        return denied_command(str(tool_input.get("command") or ""))
    if tool in EDIT_TOOLS:
        if any(_LEVELS_FILE.search(p.replace("\\", "/")) for p in _paths(tool_input)):
            return LEVELS_REASON
        if any(_COMPUTERS_FILE.search(p.replace("\\", "/")) for p in _paths(tool_input)):
            return COMPUTERS_REASON
        if any(_inside(p, ".iaso/log") for p in _paths(tool_input)):
            return LOG_REASON
        if any(_inside(p, "iaso-owner") for p in _paths(tool_input)):   # SR-537
            return OWNER_REASON
        if any("iaso-ideas.json" in p for p in _paths(tool_input)):   # SR-646
            return IDEAS_REASON
        if any(is_record_file(p) for p in _paths(tool_input)):
            return RECORD_REASON
    return None


# --------------------------------------------------------------------------- legacy rules


def legacy_forms() -> list[str]:
    """The command forms the legacy ``permissions.deny`` rules name (``approve``, ``mod
    hello``, ...), in table order."""
    out: list[str] = []
    for row in TABLE:
        if not row.legacy:
            continue
        if row.first_of:
            out += [" ".join((*row.words, word)) for word in row.first_of]
        else:
            out.append(" ".join(row.words))
    return out


def table_data() -> list[dict[str, Any]]:
    """The table as plain data (``guard.gen.ts``)."""
    return [{"words": list(r.words), "firstOf": list(r.first_of), "unless": r.unless,
             "legacy": r.legacy, "why": r.why} for r in TABLE]
