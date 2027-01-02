"""SR-344, SR-345: one benchmark run: a scratch repository adopted by iaso, a cheap model
working through the task's requests one turn each, the scripted owner answering what it asks."""

from __future__ import annotations

import errno
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from iaso import usage
from iaso.evaluate import ask_server, proctree
from iaso.evaluate import issues as issues_mod
from iaso.evaluate import score as score_mod
from iaso.hosts.claude_code import ask_gate
from iaso.paths import state_dir

# DEC-308: the owner chose no limits by default; each limit is set only when named (None: none)
NO_LIMITS = {"exchanges": None, "turns": None, "minutes": None}
BUILD_TOOLS = ("make", "cc", "gcc", "g++", "cmake", "cargo", "go", "node", "npm")
# what the agent may run unasked in the scratch repository (headless: nobody answers a prompt)
ALLOWED_TOOLS = ("Bash(python:*)", "Bash(python3:*)", "Bash(iaso:*)", "Bash(git:*)",
                 "Bash(pytest:*)", "Bash(ls:*)", "Bash(cat:*)", "Bash(echo:*)",
                 # report-52789cd0: a non-Python project is built and tested with its own tools;
                 # they run in the evaluator's copy, never in the built tree
                 *(f"Bash({t}:*)" for t in BUILD_TOOLS), "Bash(sh -c:*)", "Bash(bash -c:*)")


@dataclass
class Turn:
    role: str            # owner | agent
    text: str
    request: int         # 1-based index of the scripted request this turn belongs to
    # owner: "script" | "scripted-owner"; agent: "" | "question" | "capped" | "error"
    source: str = ""


@dataclass
class RunResult:
    run_dir: Path
    scratch: Path
    score: dict
    issues: list[dict]
    unanswered: int


def _git(cwd: Path, *args: str) -> None:
    # a hook's GIT_DIR would point git init at the host repository instead
    from iaso.background import child_env

    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                   encoding="utf-8", env=child_env())


def _name_the_judge(scratch: Path, host: Path | None) -> None:
    """eval-8ba65c4a: the agent may not change the scratch config, so the run names the judge:
    the host repository's when it has one (its provider decides which credential is read), else
    decider. Without a key the agent still sees "judging unavailable", naming the key."""
    from iaso.capture.configfile import update_section
    from iaso.config import load_config

    judgment = load_config(host).judgment if host else None
    if judgment is None or not judgment.backend:
        update_section(scratch, "judgment", {"backend": "judge"})
        return
    update_section(scratch, "judgment", {"backend": judgment.backend,
                                         "hook_timeout_ms": judgment.hook_timeout_ms,
                                         "judge": dict(judgment.judge)})


def provider_of_session(root: Path) -> str:
    """SR-466: ``codex`` or ``claude-code``, the provider the evaluation's turns and evaluator
    run on. SR-463: no other is borrowed, so ``RuntimeError`` names why when there is none."""
    from iaso.contracts import NoModel
    from iaso.understand.dispatch import providers

    try:
        name = providers.provider_of(Path(root), role="evaluator")[0]
    except NoModel as exc:
        raise RuntimeError(str(exc)) from exc
    if name not in ("codex", "claude-code"):
        raise RuntimeError(f"{name} cannot run an evaluation: only claude-code and codex can")
    return name


def codex_binary() -> str | None:
    import shutil as _shutil

    return _shutil.which("codex")


CODEX_MISSING = "the codex command was not found on this machine: Codex cannot run this here"


_NOT_SEEDED = (".git", ".iaso", ".claude", ".codex", ".agents", ".hermes", ".cursor",
               ".mcp.json", "CLAUDE.md", "AGENTS.md")   # at any depth


def seed_built_tree(scratch: Path, built: Path) -> None:
    """report-3f272f4d: the files ``built`` tracks (its code, tests and docs; never its git
    data, iaso records, host settings or agent instructions) are copied into ``scratch``, so a
    case's agent works on the built code instead of writing it again from nothing."""
    out = subprocess.run(["git", "-C", str(built), "ls-files", "-z"], capture_output=True,
                         check=True).stdout
    skipped = []
    for name in filter(None, out.split(b"\0")):
        rel = Path(os.fsdecode(name))
        source = Path(built) / rel
        if any(part in _NOT_SEEDED for part in rel.parts):
            continue
        if source.is_symlink() or not source.is_file():   # a link is never followed; a gitlink
            skipped.append(rel.as_posix())                 # (submodule) is a folder
            continue
        (scratch / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, scratch / rel)
    if skipped:
        print(f"iaso: evaluate case: not copied (symlinks, submodules): {', '.join(skipped)}")


def scratch_repo(parent: Path, host: Path | None = None, *, agent: str = "claude-code",
                 judge_model: str = "", built: bool = False, design: bool = False) -> Path:
    """A git repository with a first commit (so hooks work), adopted by iaso with the hooks of
    ``agent`` installed (Claude Code's by the owner's choice, DEC-306; SR-466: Codex's from a
    Codex session; SR-477: Hermes's) and a judge named from ``host``."""
    from iaso.capture.configfile import update_section
    from iaso.commands import init_repo
    root = Path(parent) / "scratch"
    root.mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "eval@example.com")
    _git(root, "config", "user.name", "Eval")
    _git(root, "commit", "-q", "--allow-empty", "-m", "initial")
    if built and host:   # a case about the built tree starts from it (report-3f272f4d)
        seed_built_tree(root, host)
    init_repo(root)
    # report-47ecc6c7: on every host the scripted task is done in this checkout
    update_section(root, "merge", {"guard_main": False})
    _name_the_judge(root, host)
    _test_with_the_hosts_python(root, host)
    # SR-607, on every host; an evaluator's case may ask for it, or no proof of it can be shown
    update_section(root, "present", {"design": design})
    if agent == "codex":
        from iaso.hosts.codex import install as codex_install

        codex_install.install(root)
        codex_install.hear_stand_in(root)
        _skills_as_the_plugin(root)
        return root
    if agent == "hermes":   # SR-477: iaso installed for Hermes; the judge answers through it too
        from iaso.config import LEVELS, load_config
        from iaso.hosts.hermes import install as hermes_install

        # the case spends no more than the project it checks may (report-482c4deb)
        update_section(root, "understand", {
            "dispatch": "hermes", "model": judge_model,
            "models": {"hermes": dict.fromkeys(LEVELS, judge_model)} if judge_model else {},
            "paid_fallback": load_config(host).understand.paid_fallback if host else True})
        hermes_install.install(root)
        return root
    from iaso.hosts.claude_code import install

    # the one command ALLOWED_TOOLS lets the agent run; every turn's PATH holds it
    install.install(root, launcher="path")
    _guard_as_the_plugin(root)
    _hear_stand_in(root)
    return root


def _test_with_the_hosts_python(scratch: Path, host: Path | None) -> None:
    """report-e1a601a7: the scratch repository has no .venv, so its tests would run in the
    interpreter iaso runs in, which may have no pytest; they run in the host project's."""
    from iaso.capture.configfile import update_section
    from iaso.config import load_config
    from iaso.verify.envid import test_interpreter

    python = test_interpreter(host, load_config(host).verify.python) if host else sys.executable
    update_section(scratch, "verify", {"python": python})


def _guard_as_the_plugin(root: Path) -> None:
    """report-be4231dc: the legacy install's PreToolUse runs ``gate.sh``, which checks only the
    gate; the plugin's ``pre-tool`` hook, which carries the record guard, takes its place."""
    from iaso.hosts.claude_code import install

    settings = install.read_settings(root)
    prefix = install.choose_launcher(root, "path").hook_prefix
    groups = settings["hooks"]["PreToolUse"]
    groups[:] = [g for g in groups
                 if not any(install.is_iaso_command(h.get("command")) for h in g["hooks"])]
    groups.append({"matcher": install.PLUGIN_PRE_TOOL_MATCHER,
                   "hooks": [{"type": "command", "command": f"{prefix} hook pre-tool",
                              "timeout": install.PLUGIN_PRE_TOOL_TIMEOUT_S}]})
    (root / ".claude" / "settings.json").write_text(install._dump(settings), encoding="utf-8")


def _skills_as_the_plugin(root: Path) -> None:
    """Codex's project install writes no skills (a Codex user has them from the plugin), so a loop
    run here had the hooks and not the loop's instructions; they go where Codex looks for them."""
    from iaso.hosts.claude_code import install

    launcher = install.choose_launcher(root, "path")
    for rel in install.skill_files():
        target = root / ".agents" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        text = install.template(rel, launcher).replace(install.LOCAL_SKILLS, ".agents/skills/")
        target.write_text(text, encoding="utf-8")


def _hear_stand_in(root: Path) -> None:
    """DEC-407: the scratch repository's hooks check a call to the stand-in question tool and
    log its answers as they do AskUserQuestion's (the plugin's hooks.json does the same, by
    matcher); without the check a live run asks what a real session is refused. The answer hook
    is synchronous: the scripted owner answers at once, and the agent's next step may capture
    the evaluator pick, which reads the logged answer (``proof.require_pick``)."""
    from iaso.hosts.claude_code import install

    settings = install.read_settings(root)
    prefix = install.choose_launcher(root, "path").hook_prefix
    for event, name in (("PreToolUse", "pre-tool"), ("PostToolUse", "question-answer")):
        settings.setdefault("hooks", {}).setdefault(event, []).append({
            "matcher": ask_gate.STAND_IN_TOOL,
            "hooks": [{"type": "command", "command": f"{prefix} hook {name}"}]})
    (root / ".claude" / "settings.json").write_text(install._dump(settings), encoding="utf-8")


def claude_turn(binary: str, scratch: Path, message: str, *, model: str, session_id: str | None,
                system: str, timeout_s: float | None, env: dict[str, str] | None = None,
                max_turns: int | None = None, ask: dict[str, str] | None = None) -> dict[str, Any]:
    """One headless ``claude -p`` call in the scratch repository. ``ask`` (the owner's brief,
    the request in hand and the owner model) gives the agent the stand-in question tool that
    the scripted owner answers (DEC-407, SR-345)."""
    with tempfile.TemporaryDirectory(prefix="iaso-ask-") as folder:
        extra, tools, stand_in = _stand_in(Path(folder), ask)
        got = _claude_call(binary, scratch, message, model=model, session_id=session_id,
                           system=system + stand_in, timeout_s=timeout_s, env=env,
                           max_turns=max_turns, extra=extra, tools=tools)
        return {**got, "asked": _asked(Path(folder))}


def _asked(folder: Path) -> list[dict[str, str]]:
    """The questions the stand-in question tool answered in this call, as the owner saw them."""
    log = folder / ask_server.ASKED
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


def _stand_in(folder: Path, ask: dict[str, str] | None) -> tuple[list[str], list[str], str]:
    """The ``claude`` arguments, the allowed tools and the system prompt line of the stand-in
    question tool, with its config files in ``folder`` (outside the scratch repository: the
    agent never reads the owner's brief)."""
    if not ask:
        return [], [], ""
    config = folder / "ask.json"
    config.write_text(json.dumps(ask, ensure_ascii=False), encoding="utf-8")
    iaso_src = str(Path(ask_server.__file__).resolve().parents[2])
    servers = folder / "mcp.json"
    servers.write_text(json.dumps({"mcpServers": {ask_gate.STAND_IN_SERVER: {
        "command": sys.executable, "args": ["-P", "-m", "iaso.evaluate.ask_server"],
        "env": {ask_server.CONFIG_ENV: str(config), "PYTHONPATH": iaso_src}}}}),
        encoding="utf-8")
    line = (f"\n\nTo ask the owner a question, call the {ask_gate.STAND_IN_TOOL} tool; the owner "
            "answers at once. Never write a question for the owner into your reply.")
    return ["--mcp-config", str(servers)], [ask_gate.STAND_IN_TOOL], line


def codex_turn(binary: str, scratch: Path, message: str, *, model: str, session_id: str | None,
               system: str, timeout_s: float | None, env: dict[str, str] | None = None,
               max_turns: int | None = None, ask: dict[str, str] | None = None) -> dict[str, Any]:
    """SR-466: one headless ``codex exec`` call in the scratch repository, the Codex form of
    ``claude_turn``. The first turn starts a session; a later one (``session_id`` set) resumes
    the newest session of this folder, which is the scratch repository's own. The system text
    goes in Codex's own setting for it: in front of the message, a typed ``/iaso intent`` was no
    command any more and opened no loop (SR-466). ``ask`` gives the agent the
    stand-in question tool as an MCP server. ``max_turns`` has no Codex counterpart."""
    with tempfile.TemporaryDirectory(prefix="iaso-ask-") as folder:
        # Codex runs a folder's hooks only when the folder is trusted, and skips them with a
        # warning otherwise: the scratch repository, whose hooks iaso just wrote, is, for this call
        config = Path(folder)
        extra = ["-c", f"projects={{{_toml(str(scratch.resolve()))}={{trust_level=\"trusted\"}}}}"]
        if ask:
            extra += _codex_stand_in(config, ask)
            env = {**(os.environ if env is None else env), ask_gate.STAND_IN_ENV: "1"}
            system += (f"\n\nTo ask the owner a question, call the {ask_gate.STAND_IN_NAME} tool "
                       "of the iaso_ask server; the owner answers at once. Never write a "
                       "question for the owner into your reply.")
        extra += ["-c", f"developer_instructions={_toml(system)}"]
        got = _codex_call(binary, scratch, message, model=model, resume=bool(session_id),
                          system="", timeout_s=timeout_s, env=env, extra=extra,
                          answer=config / "answer.txt")
        return {**got, "asked": _asked(config)}


def _toml(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)   # a JSON string, list or number is TOML too


# Codex gives a tool server few of its variables: without these the stand-in owner, a model call of
# its own, never answers on a machine behind a proxy. Passed by name: a value may hold a password
PROXY_VARS = [n for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY")
              for n in (name, name.lower())]


def _codex_stand_in(folder: Path, ask: dict[str, str]) -> list[str]:
    """The ``-c`` overrides that register the stand-in question tool (``ask_server``) as an MCP
    server of the call; its brief file is in ``folder``, outside the scratch repository."""
    from iaso.background import GIT_HOOK_VARS
    from iaso.understand.dispatch import providers

    config = folder / "ask.json"
    config.write_text(json.dumps(ask, ensure_ascii=False), encoding="utf-8")
    keep = ("PATH", "HOME", "IASO_HOME", "CODEX_HOME", "OPENROUTER_API_KEY")
    env = {k: v for k, v in os.environ.items() if k in keep and k not in GIT_HOOK_VARS}
    env.update({ask_server.CONFIG_ENV: str(config), providers.MARKER: "codex",
                "PYTHONPATH": str(Path(ask_server.__file__).resolve().parents[2])})
    name = f"mcp_servers.{ask_gate.STAND_IN_SERVER}"
    inline = "{" + ", ".join(f"{k} = {_toml(v)}" for k, v in env.items()) + "}"
    return ["-c", f"{name}.command={_toml(sys.executable)}",
            "-c", f'{name}.args=["-P", "-m", "iaso.evaluate.ask_server"]',
            "-c", f"{name}.env={inline}",
            "-c", f"{name}.env_vars={_toml(PROXY_VARS)}",
            # a headless call has nobody to approve the tool: this one tool server is allowed
            "-c", f'{name}.default_tools_approval_mode="approve"']


def codex_contained() -> list[str]:
    """The Codex evaluator's sandbox (owner, 2026-11-29): ``workspace-write``, so it writes only
    its work folder, the temporary folders and Codex's own; the network is on, because the case
    it runs starts Codex sessions of its own. The built tree is read-only to it."""
    own = os.environ.get("CODEX_HOME") or str(Path.home() / ".codex")
    return ["-c", "sandbox_workspace_write.network_access=true",
            "-c", f"sandbox_workspace_write.writable_roots={_toml([own])}"]


# set in the Codex evaluator's environment, so the Codex sessions its case starts know of it
EVALUATOR_SANDBOX = "IASO_EVAL_SANDBOX"
# report-d00cbd91: set by the proof evaluator on Hermes, which has no sandbox: its own
# workspace, and every checkout of the repository it checks (os.pathsep-separated)
EVAL_WORKSPACE = "IASO_EVAL_WORKSPACE"
EVAL_TREE = "IASO_EVAL_TREE"
# the name of the variable the judge's key is read from (its value is never in this one)
EVAL_JUDGE_ENV = "IASO_EVAL_JUDGE_ENV"


def copy_argvs(tree: Any, home: Any) -> list[list[str]]:
    """The two commands, as argument lists, that make the Hermes evaluator's throwaway copy of
    ``tree`` under ``home`` with no way back to the real repository (its origin removed, no hard
    links). Two plain commands, not one joined by ``&&``: the evaluator's shell runs only plain
    commands (proofcheck.BRIEF)."""
    copy = f"{home}/tree"
    return [["git", "clone", "--quiet", "--no-hardlinks", str(tree), copy],
            ["git", "-C", copy, "remote", "remove", "origin"]]


def copy_commands(tree: Any, home: Any) -> list[str]:
    """``copy_argvs`` as command lines for the evaluator's shell. Paths are shell-quoted: a
    folder with a space would split the command. Windows' cmd.exe knows only double quotes."""
    import shlex

    if sys.platform == "win32":
        return [subprocess.list2cmdline(argv) for argv in copy_argvs(tree, home)]
    return [shlex.join(argv) for argv in copy_argvs(tree, home)]


def copy_steps(tree: Any, home: Any) -> str:
    """``copy_commands`` as words: each in backticks, the second after "then"."""
    first, second = copy_commands(tree, home)
    return f"`{first}`, then `{second}`"


def case_outside_copy(folder: Any, runs_dir: Any, root: Any, texts: Sequence[str],
                      env: Mapping[str, str] | None = None) -> str:
    """report-d00cbd91: inside a Hermes proof evaluator (``EVAL_WORKSPACE`` set), a case runs
    only in the evaluator's own throwaway copy: its repository, its folder and its runs folder
    all lie in the workspace, and none of its texts names a checkout of the real repository
    (a case agent told to work there did, and committed a held merge). Returns why the case
    may not run, or "" (always "" outside such an evaluator)."""
    env = os.environ if env is None else env
    workspace = env.get(EVAL_WORKSPACE)
    if not workspace:
        return ""
    home = Path(workspace).resolve()
    trees = [t for t in str(env.get(EVAL_TREE) or "").split(os.pathsep) if t]
    how = (f"make your throwaway copy first ({copy_steps(trees[0] if trees else '<tree>', home)})"
           f", write the case under {home}, and run `iaso evaluate case {home}/<case> --root "
           f"{home}/tree --runs-dir {home}/runs`")
    for what, path in (("the repository", root), ("the case folder", folder),
                       ("the runs folder", runs_dir)):
        if path is None or not Path(path).resolve().is_relative_to(home):
            return (f"{what} ({path or 'not given'}) is outside your workspace {home}: a case "
                    f"never runs on the real repository; {how}")
    for tree in trees:
        # the path itself, not a longer name that starts with it (/x/repo.bak, /x/repository)
        named = re.compile(re.escape(tree.rstrip("/")) + r"(?![\w-])(?!\.[\w-])")
        if any(named.search(text or "") for text in texts):
            return (f"the case names the repository being checked ({tree}): a case works only "
                    f"in its own copy; {how}")
    return ""


def inside_evaluator_sandbox() -> bool:
    """Whether this process is held by the Codex evaluator's sandbox: it is marked so, and a
    write to the home folder is really refused (the mark alone is never trusted). Codex cannot
    start a sandbox inside one, so a session started here adds none and stays held by it
    (owner, 2026-11-29: one outer sandbox)."""
    if os.environ.get(EVALUATOR_SANDBOX) != "1":
        return False
    try:
        with tempfile.TemporaryFile(prefix=".iaso-sandbox-check-", dir=Path.home()):
            return False
    except OSError:
        return True


def _codex_cause(text: str) -> str:
    """What to report of a failed Codex call: the line saying Codex cannot serve (its usage
    limit) when there is one, since later noise follows it (SR-463), else the end."""
    from iaso.contracts import host_unavailable

    for line in reversed(text.splitlines()):
        if host_unavailable(line):
            return line.strip()[:300]
    return text.strip()[-300:]


def _codex_diagnostic(text: str) -> str:
    """Remove Codex token accounting at the edge of a captured stream."""
    tokens = r"tokens used\n[ \t]*[0-9]+(?:,[0-9]{3})*"
    return re.sub(rf"\A{tokens}(?:\n|\Z)|\n{tokens}\Z", "", text.strip()).strip()


def _codex_sandbox_denial(text: str) -> str:
    """Find an explicit Codex sandbox denial even when other diagnostics follow it."""
    match = re.search(r"^[ \t]*(?:Error:[ \t]*)?sandbox denied\b[^\n]*",
                      text, re.IGNORECASE | re.MULTILINE)
    return match[0].strip()[:300] if match else ""


def _codex_storage_diagnostic(stdout: str, stderr: str) -> str:
    """Find a complete storage diagnostic after removing token accounting from each stream."""
    if _codex_sandbox_denial(f"{stdout}\n{stderr}"):
        return ""
    stdout, stderr = _codex_diagnostic(stdout), _codex_diagnostic(stderr)
    cause = (
        r"(?:(?:EDQUOT|ENOSPC): )?"
        r"(?:no space left on device|(?:disk )?quota exceeded)"
        r"(?: \(os error \d+\)|, [a-z]+)?"
    )
    write_error = r'Error: Failed to write last message file "[^"\n]+"\n\n?Caused by:\n[ \t]*'
    if re.fullmatch(rf"(?:{write_error}|Error: )?{cause}", stderr, re.IGNORECASE):
        return stderr

    # Stdout can contain the model's reply. Require Codex's full write error across
    # the remaining output when the diagnostic includes stdout.
    for diagnostic in (f"{stdout}\n{stderr}".strip(), f"{stderr}\n{stdout}".strip()):
        if re.fullmatch(write_error + cause, diagnostic, re.IGNORECASE):
            return diagnostic
    return ""


def sandbox_leftovers(temp: Path) -> list[Path]:
    """The folders a Codex sandbox makes in a folder it may write, to keep them read-only,
    that are not there now."""
    return [p for name in (".git", ".agents", ".codex") if not (p := temp / name).exists()]


def remove_leftovers(absent: list[Path]) -> None:
    """Remove those left behind empty (a cut-off sandbox does): an empty ``/tmp/.git`` makes
    every temporary folder look like part of a repository. Only empty folders go."""
    for path in absent:
        try:
            path.rmdir()
        except OSError:
            pass


# the words that make a variable's name a secret's (AWS_SECRET_ACCESS_KEY, GITHUB_PAT)
_SECRET = re.compile(r"(?:^|_)(?:(?:API)?KEYS?|(?:AUTH)?TOKENS?|SECRETS?|PATS?)(?:_|$)"
                     r"|PASS(?:WORDS?|WD|PHRASES?)(?:_|$)|_(?:PASS|PWD)$", re.I)
# a file's place, a limit counted in tokens (CLAUDE_CODE_MAX_OUTPUT_TOKENS), or a git setting's
# name (git refuses every command when GIT_CONFIG_COUNT says there is one and it is missing)
_NO_SECRET = re.compile(r"_PATH$|(?:^|_)(?:MAX|MIN)_(?:.*_)?TOKENS$|^GIT_CONFIG_KEY_\d+$", re.I)

_GIT_SETTING = re.compile(r"^GIT_CONFIG_(?:COUNT|PARAMETERS|(?:KEY|VALUE)_\d+)$")
_GIT_LOGIN = re.compile(r"https?://[^/\s]*@|extraheader|authorization:|password", re.I)


def _without_secrets(env: Any, prefixes: Sequence[str] = (),
                     names: Sequence[str] = ()) -> dict[str, str]:
    """report-95c8be62: the evaluator may run python, so it gets no secret but those of its own
    model login (``prefixes``, ``names``) and the judge's (``EVAL_JUDGE_ENV``, OpenRouter's). Not
    an allow list: proxies, certificates and build tools are set by variables nobody can list."""
    git = [k for k in env if _GIT_SETTING.match(k)]
    if any(_GIT_LOGIN.search(env[k]) for k in git):     # all or none: git refuses a missing one
        env = {k: v for k, v in env.items() if k not in git}
    keep = {*names, "OPENROUTER_API_KEY", env.get(EVAL_JUDGE_ENV)}
    return {k: v for k, v in env.items() if not _SECRET.search(k) or _NO_SECRET.search(k)
            or k in keep or k.startswith(tuple(prefixes))}


def _claude_login(env: Mapping[str, str]) -> tuple[list[str], list[str]]:
    """The prefixes and the names of the variables Claude Code logs in with
    (code.claude.com/docs/en/env-vars): a cloud's own only when its switch is on."""
    def on(*switches: str) -> bool:
        return any(env.get(f"CLAUDE_CODE_USE_{s}", "").lower() not in
                   ("", "0", "false", "no", "off") for s in switches)

    return (["ANTHROPIC_", "CLAUDE_CODE_OAUTH_TOKEN",
             *(["AWS_"] if on("BEDROCK", "MANTLE", "ANTHROPIC_AWS") else []),
             *(["AZURE_"] if on("FOUNDRY") else [])],
            ["CLAUDE_CODE_CLIENT_KEY", "CLAUDE_CODE_CLIENT_KEY_PASSPHRASE"])


def _codex_login(env: Mapping[str, str]) -> tuple[list[str], list[str]]:
    """The prefixes and the names of the variables Codex logs in with: OpenAI's, and those of
    the model provider its own config chooses."""
    home = env.get("CODEX_HOME") or str(Path.home() / ".codex")
    try:
        config = tomllib.loads((Path(home) / "config.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        config = {}
    chosen = config.get("model_provider")
    key = config.get("model_providers", {}).get(chosen, {}).get("env_key")
    return (["OPENAI_", "CODEX_", "AZURE_OPENAI_",
             *(["AWS_"] if chosen == "amazon-bedrock" else [])], [key] if key else [])


def _codex_call(binary: str, cwd: Path, message: str, *, model: str, resume: bool, system: str,
                timeout_s: float | None, env: dict[str, str] | None, extra: list[str],
                answer: Path) -> dict[str, Any]:
    """One ``codex exec`` call in ``cwd`` (``exec resume --last`` when ``resume``: a resume has
    no ``-C`` or ``-s``, so the folder is the process's and the sandbox is a ``-c``)."""
    from iaso.background import GIT_HOOK_VARS
    from iaso.understand.dispatch import providers

    mode = "danger-full-access" if inside_evaluator_sandbox() else "workspace-write"
    flags = ["-c", f"sandbox_mode={_toml(mode)}", "--dangerously-bypass-hook-trust",
             "--skip-git-repo-check", *(["-m", model] if model else []),
             "-o", str(answer), *extra]
    argv = ([binary, "exec", "resume", "--last", *flags, "-"] if resume else
            [binary, "exec", "-C", str(cwd), *flags, "-"])
    env = {k: v for k, v in (os.environ if env is None else env).items()
           if k not in ("IASO_JOB", "IASO_WORKER", "CLAUDE_CODE_SESSION_ATTENDED")
           and k not in GIT_HOOK_VARS}
    env = _without_secrets(env, *_codex_login(env))
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    env[providers.MARKER] = "codex"
    # Codex says no use in a form iaso reads: the call is counted, its use as unknown
    out = {"text": "", "session_id": "last" if resume else None, "capped": False, "error": "",
           "raw": None, "host": "codex"}
    text = message if resume or not system else f"{system}\n\n{message}"
    try:
        done = proctree.run(argv, input=text, cwd=cwd, env=env, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return {**out, "capped": True, "error": "the call ran out of time"}
    except OSError as exc:
        return {**out, "error": str(exc),
                "storage_error": errno.errorcode.get(exc.errno) in ("ENOSPC", "EDQUOT")}
    try:
        reply = answer.read_text(encoding="utf-8").strip()
    except OSError:
        reply = ""
    out["session_id"] = "last"   # the folder now holds a session to resume
    if done.returncode != 0 or not reply:
        streams = f"{done.stdout}\n{done.stderr}"
        denial = _codex_sandbox_denial(streams)
        if denial:
            return {**out, "text": reply, "error": denial, "storage_error": False}
        storage = _codex_storage_diagnostic(done.stdout, done.stderr)
        return {**out, "text": reply, "error": _codex_cause(storage or streams)
                or f"codex gave no answer (exit code {done.returncode})",
                "storage_error": bool(storage)}
    return {**out, "text": reply}


def _claude_call(binary: str, scratch: Path, message: str, *, model: str, session_id: str | None,
                 system: str, timeout_s: float | None, env: dict[str, str] | None,
                 max_turns: int | None, extra: list[str], tools: list[str]) -> dict[str, Any]:
    argv = [binary, "-p", "--model", model, "--output-format", "json", *extra,
            *(["--max-turns", str(max_turns)] if max_turns else []),
            "--permission-mode", "acceptEdits",
            "--setting-sources", "project", "--append-system-prompt", system,
            *(["--resume", session_id] if session_id else []),
            "--allowedTools", *ALLOWED_TOOLS, *tools]
    # eval-52810e26: ``claude -p`` has no question tool; the launching session's
    # CLAUDE_CODE_SESSION_ATTENDED would make iaso's hooks send the agent after it. Nor the git
    # hook variables: the agent's git in the scratch folder stays there (report-2680054f).
    from iaso.background import GIT_HOOK_VARS

    env = {k: v for k, v in (os.environ if env is None else env).items()
           if k not in ("IASO_JOB", "IASO_WORKER", "CLAUDE_CODE_SESSION_ATTENDED")
           and k not in GIT_HOOK_VARS}
    env = _without_secrets(env, *_claude_login(env))
    # the agent's shell finds the iaso command of the interpreter running the benchmark
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    if tools:   # iaso's hooks: a question tool is present although nobody attends (DEC-407)
        env[ask_gate.STAND_IN_ENV] = "1"
    from iaso.hosts.claude_code import login_args

    argv[1:1] = login_args(env)   # report-31313dfd: started from an agent's shell
    out = {"text": "", "session_id": session_id, "capped": False, "error": ""}
    try:
        done = proctree.run(argv, input=message, cwd=scratch, env=env, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return {**out, "raw": "", "capped": True, "error": "the call ran out of time"}
    except OSError as exc:
        return {**out, "raw": "", "error": str(exc)}
    out["raw"] = done.stdout     # for the token record (``record_use``); never kept
    try:
        data = json.loads(done.stdout)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return {**out, "error": (done.stderr or done.stdout).strip()[:300]
                or f"exit code {done.returncode}"}
    text = str(data.get("result") or "")
    maxed = "max_turns" in str(data.get("subtype", "")) or "max turns" in text.lower()
    return {"raw": done.stdout, "text": text,
            "session_id": data.get("session_id") or session_id,
            "capped": maxed or bool(max_turns and int(data.get("num_turns") or 0) >= max_turns),
            "error": text[:300] if data.get("is_error") and not maxed else ""}


# run folders kept per series (task and model, or proof): the new one and one before
KEEP_RUNS = 2


def record_use(root: Path, kind: str, model: str, seconds: float, got: dict[str, Any]) -> None:
    """The token use of a host's call made here; a stand-in's reply (no ``raw``) is none."""
    if "raw" in got:
        usage.record(root, host=got.get("host", "claude-code"), kind=kind, model=model,
                     seconds=seconds, raw=got["raw"], result="error" if got.get("error") else "ok")


def _rmtree(path: Path) -> None:
    """Remove ``path`` and say nothing when it cannot be. Git writes its pack files read-only,
    which Windows refuses to delete: such a file is made writable and removed again."""
    import stat

    def writable(function, name, error):
        try:
            os.chmod(os.path.dirname(name), stat.S_IRWXU)
            os.chmod(name, stat.S_IWRITE | stat.S_IRWXU)
            function(name)
        except OSError:
            pass

    shutil.rmtree(path, onexc=writable)


def _prune_runs(parent: Path, name: str) -> None:
    """report-d5a411ff: a new run folder replaces the older ones of its series (the name after
    the 16-character timestamp), keeping the newest ``KEEP_RUNS - 1``. shortcut: a record's
    ``where`` is not read, so a cited run older than that goes (its verdict is in the proof log)."""
    series = name[16:]
    old = sorted(d for d in parent.iterdir() if d.is_dir() and d.name[16:] == series)
    for d in old[:max(0, len(old) - (KEEP_RUNS - 1))]:
        _rmtree(d)


def _new_run_dir(parent: Path, name: str) -> Path:
    """A fresh run folder: two runs of one task and model in the same second get -2, -3, ...
    The older folders of the same series are removed first."""
    parent.mkdir(parents=True, exist_ok=True)
    _prune_runs(parent, name)
    for n in range(1, 10_000):
        run_dir = parent / (name if n == 1 else f"{name}-{n}")
        try:
            run_dir.mkdir()
            return run_dir
        except FileExistsError:
            continue
    raise RuntimeError(f"no free run folder for {name} in {parent}")


def run_task(root: Path, task: Any, *, model: str, owner: Any, runs_dir: Path | None = None,
             claude=claude_turn, now=time.monotonic, binary: str | None = None,
             limits: dict[str, int | None] | None = None, host: str = "claude-code",
             models: Any = None, built: bool = False) -> RunResult:
    from iaso.config import load_config, model_of
    from iaso.hosts.claude_code import claude_binary, claude_missing

    agent = host
    if claude is claude_turn and binary is None and provider_of_session(root) == "codex":
        # SR-466: the session works in Codex, so the turns are Codex turns on a Codex model
        agent, claude, binary = "codex", codex_turn, codex_binary()
        if binary is None:
            raise RuntimeError(CODEX_MISSING)
    model = model_of(load_config(Path(root)), model, agent)   # SR-464: the level's model
    binary = binary or claude_binary()
    if binary is None:   # raised before any folder is made (SR-344 EX-3)
        raise RuntimeError(claude_missing())
    if hasattr(owner, "dispatcher"):   # the scripted owner's calls are recorded here too
        owner.dispatcher.root = root
    home = Path(tempfile.mkdtemp(prefix="iaso-eval-"))
    try:   # the run folder keeps what is needed; the scratch repository never outlives the run
        return _run_task(root, task, home, model=model, owner=owner, runs_dir=runs_dir,
                         claude=claude, now=now, binary=binary, limits=limits, host=agent,
                         models=models, built=built)
    finally:
        from iaso.understand.recover import forget_sessions_under

        forget_sessions_under(home)   # report-251bc353: nor the host's session folders
        _rmtree(home)


def _log_turn(roots: tuple[Path, Path], job: str, provider: str, model: str,
              error: str) -> None:
    """SR-467: an evaluation turn in the model-run log of the repository it ran from and of
    the scratch repository (kept in the run folder)."""
    from iaso import modelruns
    from iaso.contracts import host_unavailable

    status = ("ran" if not error else
              "waiting" if host_unavailable(error) else "failed")
    for root in roots:
        modelruns.record(root, job, "evaluation turn", provider, model, status, error)


def _run_task(root: Path, task: Any, home: Path, *, model: str, owner: Any,
              runs_dir: Path | None, claude, now, binary: str,
              limits: dict[str, int | None] | None, host: str = "claude-code",
              models: Any = None, built: bool = False) -> RunResult:
    from iaso.config import load_config
    from iaso.judgment.decider import credential_env

    limits = {**NO_LIMITS, **(limits or {})}
    run_cap_s = limits["minutes"] * 60 if limits["minutes"] else None
    root = Path(root)
    run_dir = _new_run_dir(runs_dir or state_dir(root) / "eval" / "runs",
                           f"{time.strftime('%Y%m%dT%H%M%S')}-{task.name}-"
                           + re.sub(r"[^\w.-]", "-", model))
    scratch = scratch_repo(home, host=root, agent=host, judge_model=model, built=built,
                           design=task.design)
    env = {**os.environ, EVAL_JUDGE_ENV: credential_env(load_config(scratch))}
    transcript: list[Turn] = []
    state: dict[str, Any] = {"session": None, "start": now(), "out_of_time": False,
                             "usd": 0.0}

    def send(n: int, message: str, source: str) -> Turn:
        transcript.append(Turn("owner", message, n, source))
        left = None if run_cap_s is None else run_cap_s - (now() - state["start"])
        if left is not None and left <= 0:
            state["out_of_time"] = True
            turn = Turn("agent", "", n, "capped")
        else:
            began = time.monotonic()
            got = claude(binary, scratch, message, model=model, session_id=state["session"],
                         system=task.agent_brief, timeout_s=left, env=env,
                         max_turns=limits["turns"],
                         ask={"brief": task.owner_brief, "request": task.requests[n - 1],
                              "owner_model": str(getattr(owner, "model", "haiku"))})
            total = usage.usd(got.get("raw"))
            if total and state["usd"]:   # Claude Code prices a continued session, not the turn
                got["raw"] = {**json.loads(got["raw"]), "total_cost_usd": total - state["usd"]}
            record_use(root, f"evaluate {task.name}", model, time.monotonic() - began, got)
            state["usd"] = max(state["usd"], total)
            state["session"] = got.get("session_id") or state["session"]
            _log_turn((root, scratch), f"{run_dir.name}-turn-{len(transcript)}", host, model,
                      str(got.get("error") or ""))
            for q in got.get("asked") or ():   # before the reply they led to
                transcript.append(Turn("agent", q["question"], n, "question"))
                transcript.append(Turn("owner", q["answer"], n, "scripted-owner"))
            turn = Turn("agent", got.get("text") or got.get("error") or "", n,
                        "capped" if got.get("capped") else "error" if got.get("error") else "")
        transcript.append(turn)
        return turn

    unanswered = 0
    for n, request in enumerate(task.requests, 1):
        reply = send(n, request, "script")
        sent = 0
        while reply.source == "":   # a capped or failed reply is not put to the owner
            verdict = owner.answer(task.owner_brief, request, reply.text)
            if not verdict["asks"]:
                break
            if limits["exchanges"] is not None and sent >= limits["exchanges"]:
                unanswered += 1
                break
            reply = send(n, verdict["answer"], "scripted-owner")
            sent += 1
        if state["out_of_time"]:
            break
    issues = issues_mod.collect(scratch, run_dir, root, run_dir.name, task.name, model)
    shutil.copytree(state_dir(scratch), run_dir / ".iaso", dirs_exist_ok=True)
    (run_dir / "transcript.jsonl").write_text(
        "".join(json.dumps(asdict(t), ensure_ascii=False) + "\n" for t in transcript),
        encoding="utf-8")
    score = score_mod.checks(scratch, task) | score_mod.trail(scratch, transcript, issues,
                                                              unanswered)
    # what the run took, iaso's own model calls included, the stand-in owner's left out
    score |= {"seconds": round(now() - state["start"]),
              "usd": round(state["usd"] + usage.spent(scratch, but=("owner",)), 4)}
    (run_dir / "score.json").write_text(json.dumps(score, indent=1), encoding="utf-8")
    print(score_mod.line(task.name, model, score))
    if models is not None:
        models.note("judge", model)
        models.write(run_dir)
        print(models.line())
    return RunResult(run_dir, scratch, score, issues, unanswered)
