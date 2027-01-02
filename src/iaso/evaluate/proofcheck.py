"""SR-397, SR-398, SR-399: the independent proof evaluator. A fresh headless session that took
no part in the build is given a requirement, its examples, the proof and the built tree, writes
and runs an evaluation case, and ends on one verdict. ``evaluate_proofs`` runs one per proof,
side by side, and records each verdict through ``proof.record_verdict`` (the only writer)."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from iaso.contracts import OUT_OF_QUOTA
from iaso.evaluate import closed, fault
from iaso.evaluate import run as runmod
from iaso.paths import state_dir

VERDICTS = ("verified", "not verified", "could not check")
# benchmark round lean, 2027-01-02: two remarks repaired after a "verified" cost 28 more minutes
REMARKS = ("iaso: the evaluator also noticed what follows. It is outside what was asked and the "
           "landing does not need it: list it for the owner in your final message. Changing the "
           "code for it now makes the proof stale and costs a new check; do that only for a real "
           "fault in what was asked, and say so")
TREE_NOT_HELD = "the evaluator changed the built tree"   # DEC-471

BRIEF = """\
You are an independent evaluator. You did not build this change and you see nothing of the \
builder's conversation. You are given a requirement, its examples, the proof its owner asked \
for, and the path of the built tree. Read the tree; never change it.

Write an evaluation case and run it. When the proof needs a session of the agent under iaso, \
write a case folder (requests.json, owner.md, agent.md, checks/test_*.py) and run \
`iaso evaluate case <folder> --runs-dir runs`: it makes a scratch repository with this tree's \
iaso set up, sends each request as a headless turn, lets the scripted owner answer the \
questions, runs the checks and leaves transcript.jsonl (every question put through the \
question tool and its answer included), score.json and the scratch \
repository's .iaso/ in the run folder. Name no model for a case or its owner \
unless this text or the proof names one: it runs on a small one by itself, and a large one uses up \
the owner's allowance in minutes. A case draws no design sketch, page or notice unless an \
empty file named design is in its folder: add it when the proof is about them or about the \
project's word notes. Otherwise run the proof's command yourself.

Your case must reach what each example's "given" states before it can judge the "then": read \
the tree's own documentation to learn how that state is reached (the commands its owner types, \
the skills its agent follows) and set it up in the case. A case that never reached the "given" \
shows nothing either way: that is "could not check", never "not verified".

When the proof says the owner asks for or changes something, owner.md has the scripted owner \
do it when the agent puts the question that allows it.

When the proof says a problem is caught, found or refused, plant one in the case that is \
certain to occur there and that your shell and the case agent's can meet; check first that it \
occurs. Nothing the agent or the scripted owner reads may name it: a case with no problem in \
it cannot show one caught, and a case that tells of it shows nothing. What the live case does \
not reach and a plain command can show, run yourself on your copy before the verdict: go \
through every example of every requirement, and call none "not shown" while you could still \
run it (a gate or `iaso intent done` that must refuse is a plain command in a scratch \
repository). When a tool is refused to the case agent and that alone stopped the case, tell it \
in agent.md what it may run and run the case again.

Your shell runs only plain commands that start with python, python3, iaso, git, pytest, ls, \
cat, echo, make, cc, gcc, g++, cmake, cargo, go, node or npm (sh -c and bash -c too): these \
build and test a project that is not Python, and they run only on your copy of the tree in \
your workspace, never on the built tree. No cd, no &&, no pipes, no variables in front. \
Name folders by absolute path and with each tool's own option (git -C, iaso's --root, a path \
given to pytest).

Unless the proof says it is checked after the landing, you check before it: the work is never \
in the main branch yet, and your verdict is one of the things its landing waits for. That it is \
not merged, landed or recorded as finished is then no failure and never a reason for "not \
verified", even where a requirement asks that the work ends up in main: name it in your summary \
as still to come. A rule about landings in general is another matter: try it in a scratch \
repository. Judge everything else as strictly as ever.

Be strict: verified only when you saw what the proof states. End by writing verdict.json in \
your working folder: {"verdict": "verified" | "not verified" | "could not check", \
"checked": "<what your case checked, in one or two sentences>", \
"summary": "<what you saw, or what was not shown, or why you could not check>"}. Anything else \
you noticed, outside what the requirements, their examples and the proof ask, goes in "remarks": \
["<one sentence each>"] and not in the summary. What they do ask and you did not see work is \
never a remark: then the verdict is not "verified". With "not verified", say what is at fault. \
When you saw the code do something else than it is asked, or not do it, add "code_fault": "<one \
sentence: what it does instead, and where>"; that is the answer too when you doubt between the \
code and an example. When you only did not see it happen, as your case never gave it the chance or \
had settled beforehand what it was to leave open, run a better case first; where it still does not \
show and you saw nothing wrong, name no fault. Only when no correct code \
could meet one example as it is written (its arithmetic is wrong, it contradicts the requirement \
or another example, or it asks for something impossible), you saw the behaviour the requirement \
asks for work, and nothing else is wrong, add "example_fault": {"requirement": "<its id>", \
"example": "<EX-n>", "given": "...", "when": "...", "then": "...", "why": "<one sentence>"}, \
with the whole wording the example should have: it asks for what the requirement's statement \
already asks, no less and no more. When you \
could not check only because of your own sandbox (a command your shell refuses, claude or the \
scripted owner not logged in, no judge key, no network, out of time) and you found no failure \
in the tree, add "limit": true; never for a proof that only the owner's own screen shows, never \
for a case that did not reach its "given" by your own design, and never beside another verdict.
When you could not check, also write check.sh in your working folder and add "expect" and \
"failure" to verdict.json (one plain line each: what the owner sees when it works, and what \
would mean it failed). The owner runs check.sh alone with one command, from the repository: it \
makes everything it needs in a fresh temporary folder, finds the repository with \
git rev-parse --show-toplevel, asks no model and needs no login unless the proof is about \
one, needs nothing from your working folder and prints what to look at. It calls the tool as \
plain `iaso`, and python, python3 or pytest plainly: iaso puts its own lines at the top of the \
script, which make iaso the checkout's own tool and python the project's, with pytest, \
stop the script with a loud line when it cannot run, and clear iaso's and git's location \
variables with no global git config (so set \
user.name and user.email in every repository the script makes). Never write your own wrapper \
and never call python -m iaso or python3 -m iaso: a python without iaso fails in a way that \
reads as the expected refusal. Right after `iaso hooks install` in a throwaway repository, \
remove its .git/hooks/post-commit (rm -f), so no merge there starts the landing job. Every \
step is one the script itself carries out: the owner has no session there, so a step that \
needs a question answered or the agent's work is left out, and the script shows only what it \
can show alone. iaso never runs the script: it only reads it, and the owner reads it before \
running it.
"""


BRIEF_CASE = "`iaso evaluate case <folder> --runs-dir runs`"   # relative: the Claude cwd only
CLAUDE_BRIEF = """
Your workspace is {workspace}: it is your working folder, and every file you write goes under \
it, never anywhere else. The built tree at {root} is read-only to you: never write, create, \
move or delete anything in it, never run git commands that change it, and never run a command \
with it as the working folder. Work on your copy at {workspace}/tree.
"""
HERMES_BRIEF = """
This project runs through Hermes, with no Claude. Your workspace is {workspace}: it is your \
working folder, and every file you write goes under it, never anywhere else. The built tree at \
{root} is read-only to you: read it, but never write, create, move or delete anything in it, \
never run git commands that change it, and never run a command with the built tree as its \
working folder (no `cd {root}`). When a case is needed, write its folder under your workspace \
and run it with absolute paths: `iaso evaluate case {workspace}/<case> --host hermes --model \
{model} --root {workspace}/tree --runs-dir {workspace}/runs`: Hermes on OpenRouter works as the \
case's agent and plays the scripted owner, and its profile is already set up in your \
environment (HERMES_HOME). Never read, print or copy any key.
"""


# report-3f272f4d: a case for a plain check verifies code the evaluator never saw
CASE_ONLY = ("starts a fresh agent in a new, empty scratch repository, and its checks see only "
             "what that agent builds there. So run a case only when the proof is about how an "
             "agent works with iaso. ")
CODEX_BRIEF = f"""
A case (`iaso evaluate case`) never tests the built tree by itself: it {CASE_ONLY}For any other \
proof (a command, the project's tests, what its functions return), run the check yourself on a \
copy of the built tree in your working folder. Add --built-tree to the case command only when \
the proof is about the built code itself, so the case's agent must work on it.
"""


def hermes_brief(workspace: Path, root: Path, model: str, host: str = "hermes") -> str:
    """report-122cf13b: the Hermes evaluator has no sandbox and no ``--add-dir``, so the brief
    names its workspace and gives case folders and ``--runs-dir`` as absolute paths under it;
    with relative ones the session worked from inside the built tree and left eval_case/ and
    runs/ there, which turned every verdict into TREE_NOT_HELD. Returns the whole system text:
    BRIEF's relative case command is made absolute under the workspace too. report-5b54fe3b:
    the Claude evaluator (``host`` claude-code) gets the same text, with its copy already made
    and no ``--host``/``--model`` on the case command."""
    flags = f" --host hermes --model {model}" if host == "hermes" else ""
    case = (f"`iaso evaluate case {workspace}/<case>{flags} "
            f"--root {workspace}/tree --runs-dir {workspace}/runs`")
    # report-d00cbd91: the evaluator works on its own copy (iaso evaluate case refuses anything
    # else). report-3f272f4d: a case builds in a fresh scratch repository and, without
    # --built-tree, never tests the built tree, so the evaluator that ran one for a plain check
    # verified code it never saw; the brief says so and sends every other proof to the copy
    made = (f"Start by making your own copy of the built tree: "
            f"{runmod.copy_steps(root, workspace)}. " if host == "hermes" else
            f"Your own copy of the built tree is already at {workspace}/tree. ")
    copy = (made + f"That copy is what you judge. A case "
            f"(`iaso evaluate case`) never tests the built tree or your copy by itself: it "
            f"{CASE_ONLY}For any other proof (a command, the project's tests, what "
            f"its functions return), run the check yourself on your copy, with python, python3 "
            f"or pytest and paths into {workspace}/tree. Add --built-tree to the case command only "
            f"when the proof is about the built code itself, so the case's agent must work on "
            f"it: its scratch repository then starts with the files of your copy, the whole "
            f"test suite included. A case's texts never name the built tree or "
            f"any other checkout of it.\n")
    return (BRIEF.replace(BRIEF_CASE, case)
            + (HERMES_BRIEF if host == "hermes" else CLAUDE_BRIEF).format(
                workspace=workspace, root=root, model=model) + copy)


@dataclass
class Verdict:
    name: str
    verdict: str
    summary: str
    report: Path   # SR-397: the small report kept as evidence; the run folder is not kept
    checked: str = ""
    limit: bool = False   # DEC-620: could not check, from the evaluator's own sandbox limit
    check: str = ""       # SR-472: the guided check's script, in the repository once kept
    expect: str = ""
    failure: str = ""
    fault: dict[str, str] = field(default_factory=dict)   # SR-727: an example's, or the ``code``'s
    remarks: tuple[str, ...] = ()       # beside a "verified": what lies outside what was asked


def subject(record: Any) -> str:
    """What the evaluator is given: the requirement, its examples and the proof. Nothing else."""
    from iaso.capture import proof

    plan = proof.proof_of(record) or {}
    shown = [f"{record.id}: {record.title}", str(record.fields.get("statement") or "")]
    shown += [f"{e.id}: given {e.given}; when {e.when}; then {e.then}" for e in record.examples]
    shown.append(f"Proof ({plan.get('kind', 'other')}): {plan.get('plan', '')}")
    evidence = proof.evidence_of(record) or {}
    if isinstance(evidence.get("guided"), dict):   # SR-472: the evaluator runs the builder's script
        shown.append(f"Run the guided-check script {evidence.get('where')} yourself; "
                     f"working: {evidence['guided'].get('expect')}; "
                     f"failure: {evidence['guided'].get('failure')}")
    if proof.owner_judges(record):   # SR-472: the owner judges what the evaluator captures
        shown.append("Capture what the owner must judge (screenshot or terminal recording) "
                     "and keep it in your report; the owner judges the capture.")
    return "\n".join(shown) + "\n"


def _fingerprint(root: Path) -> str:
    """DEC-471: the tree's content (status, the diff against HEAD and every untracked file), so
    an edit to a file that was already modified or untracked is seen too. The run folders and
    iaso's own log and session files are left out: other sessions write them meanwhile."""
    def git(*args: str) -> bytes:
        return subprocess.run(["git", "-C", str(root), *args, "--", ".",
                               *(f":!.iaso/{d}" for d in ("eval", "log", "session"))],
                              capture_output=True).stdout

    seen = hashlib.sha256(git("status", "--porcelain") + git("diff", "HEAD"))
    for name in filter(None, git("ls-files", "--others", "--exclude-standard", "-z").split(b"\0")):
        seen.update(name)
        path = root / os.fsdecode(name)
        if path.is_file():
            seen.update(path.read_bytes())
    return seen.hexdigest()


def live(root: Path, binary: str, env: dict[str, str], name: str = "claude") -> str:
    """SR-397 EX-10: the evaluator's sandbox drives claude and the judge. The folder of the
    installed ``claude`` goes first on ``env``'s PATH, so the evaluator's shell and its
    ``iaso evaluate case`` runs find it. The judge's key is read where it already lives (the
    environment or the user's own store, under the unchanged HOME): only the place is named
    here, the key is never copied, printed or written. Returns the brief's line saying what the
    sandbox can drive."""
    from iaso.config import load_config
    from iaso.judgment.decider import credential_env, key_source

    found = shutil.which(binary, path=env.get("PATH")) or shutil.which(binary) or binary
    env["PATH"] = os.pathsep.join(filter(None, [os.path.dirname(os.path.abspath(found)),
                                                env.get("PATH", "")]))
    config = load_config(root)
    backend = config.judgment.backend or "judge"   # a scratch repository names judge by default
    key = credential_env(config)
    source = {"env": "environment", "env-file": "user's env file",
              "user-store": "user's store"}.get(key_source(root, env=env, name=key) or "")
    judge = (f"the judge is {backend} in this tree" if backend != "judge" else
             f"the judge is set up: iaso reads its key {key} from the {source} itself; "
             "never read, print or copy it" if source else
             f"no judge key is set up on this machine ({key} is in neither the environment "
             "nor the user's store): a case that needs the judge is \"could not check\"")
    return (f"\nThe installed {name} command is on your PATH ({found}) and {judge}. A case run "
            "(`iaso evaluate case`) drives live sessions and the judge with them.\n")


def _read_verdict(workspace: Path) -> tuple[str, str, str, bool]:
    """The verdict, what the evaluator saw, what its case checked, and whether it could not
    check from its own sandbox limit (DEC-620)."""
    try:
        # only the object counts: a small model leaves an escaped newline after a good verdict
        data, _ = json.JSONDecoder().raw_decode(
            (workspace / "verdict.json").read_text(encoding="utf-8").strip())
        verdict, summary = data["verdict"], str(data["summary"]).strip()
        checked = str(data.get("checked") or "").strip()
        limit = data.get("limit") is True
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return "could not check", "the evaluator wrote no valid verdict.json", "", False
    if verdict not in VERDICTS or not summary:
        return "could not check", "the evaluator wrote no valid verdict.json", "", False
    return verdict, summary, checked, limit and verdict == "could not check"


def texts(value: Any) -> tuple[str, ...]:
    """The texts of a list an evaluator wrote, each on one line."""
    return tuple(" ".join(v.split()) for v in value if isinstance(v, str) and v.strip()) \
        if isinstance(value, list) else ()


def _read_remarks(workspace: Path) -> tuple[str, ...]:
    try:
        data, _ = json.JSONDecoder().raw_decode(
            (workspace / "verdict.json").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return ()
    return texts(data.get("remarks")) if isinstance(data, dict) else ()


def _read_check(workspace: Path) -> tuple[str, str, str]:
    """SR-472: the text of the evaluator's check.sh and what it says working and failure look
    like; empty unless all three are there."""
    try:
        data = json.loads((workspace / "verdict.json").read_text(encoding="utf-8"))
        script = (workspace / "check.sh").read_text(encoding="utf-8")
        expect, failure = str(data["expect"]).strip(), str(data["failure"]).strip()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return "", "", ""
    return (script, expect, failure) if script.strip() and expect and failure else ("", "", "")


def _project_hermes(root: Path) -> bool:
    """SR-477: only the project's own settings (understand.dispatch starting with hermes) put
    the evaluator on Hermes; a Hermes named anywhere else refuses (SR-466)."""
    from iaso.config import load_config

    first = str(load_config(root).understand.dispatch or "").split(",")[0].strip().lower()
    return first == "hermes"


def _runs_on(root: Path) -> str:
    """The provider the evaluator runs on: hermes by the project's settings, else the first of
    DEC-745's order (the owner's pick, roles and dispatch, then the project's), "" when none is
    named (the claude path then says what is missing)."""
    from iaso.contracts import NoModel
    from iaso.understand.dispatch import providers

    if _project_hermes(root):
        return "hermes"
    try:
        return providers.provider_of(root, role="evaluator")[0]
    except NoModel:
        return ""


def owner_model(provider: str, root: Path | None = None) -> str | None:
    """SR-481: the model the owner picked for the evaluator (iaso models set evaluator), when
    the provider it names is ``provider``, the one that runs; else None."""
    from iaso.understand import modelmenu

    picked = modelmenu.pick("evaluator", root)
    return picked[1] if picked and picked[0] == provider else None


def evaluate(root: Path, name: str, subject: str, *, model: str | None = None, minutes: int = 30,
             claude: Any = runmod._claude_call, binary: str | None = None,
             runs_dir: Path | None = None, host: str | None = None) -> Verdict:
    """SR-397 EX-7: one fresh session (no ``--resume``) in a folder outside the repository.
    SR-477: with ``host`` hermes (by default when understand.dispatch starts with hermes) the
    session and its case runs go through ``hermes -z`` on an OpenRouter model, no Claude."""
    root = Path(root)
    if host is None:
        host = "hermes" if _project_hermes(root) else "claude-code"
    runs = "hermes" if host == "hermes" else _runs_on(root)
    model = model or owner_model(runs, root) or "sonnet"     # an explicit model wins
    if host == "hermes":
        import functools

        from iaso.evaluate import hermes_host
        from iaso.hosts.hermes import models as hermes_models

        if binary is None:
            why = closed.missing("hermes") or hermes_host.missing()
            if why:
                return Verdict(name, "could not check", why, Path())
            binary = shutil.which("hermes")
        if "/" not in model:   # a Claude level is no OpenRouter id: the configured free model
            model = hermes_models.DEFAULT_MODEL
        paid = hermes_host.paid_allowed(root)
        if claude is runmod._claude_call:
            claude = functools.partial(_hermes_session, log=hermes_host.ModelLog(),
                                       paid_fallback=paid)
        # the profile lives in this run's env only (groups run in threads), never os.environ;
        # registered with Hermes (no plugin goes in it), or its gateway stays parked and
        # refuses the session (report-ad5490b7)
        with hermes_models.throwaway_profile(binary, paid_fallback=paid,
                                             register=True) as home:
            return _evaluate(root, name, subject, model, minutes, claude, binary, "hermes",
                             {"HERMES_HOME": str(home)})
    from iaso.hosts.claude_code import claude_binary, claude_missing

    codex = False
    if claude is runmod._claude_call and binary is None:   # SR-466: the session's provider
        try:
            codex = runmod.provider_of_session(root) == "codex"
        except RuntimeError as exc:   # SR-463: could not check; claude is not borrowed
            return Verdict(name, "could not check", str(exc), Path())
    if codex:
        binary = runmod.codex_binary()
        if binary is None:   # Codex cannot do it here: the cause is named, claude is not borrowed
            return Verdict(name, "could not check", runmod.CODEX_MISSING, Path())
    binary = binary or claude_binary()
    if binary is None:
        return Verdict(name, "could not check", claude_missing(), Path())
    return _evaluate(root, name, subject, model, minutes, claude, binary, host, {}, codex)


def _hermes_session(binary: str, scratch: Path, message: str, *, extra: Any = None,
                    tools: Any = None, **kw: Any) -> dict[str, Any]:
    """The evaluator's session through Hermes: Claude's ``--add-dir`` and tool list have no
    Hermes form (the built tree's path is in the message; Hermes reads it), so they are dropped
    rather than passed to ``hermes_turn``, which refused them (smoke 2026-12-07)."""
    from iaso.evaluate import hermes_host

    return hermes_host.hermes_turn(binary, scratch, message, **kw)


def _checkouts(root: Path) -> list[str]:
    """Every checkout of ``root``'s repository (the main one and its worktrees), ``root``
    first: a case may name none of them."""
    out = subprocess.run(["git", "-C", str(root), "worktree", "list", "--porcelain"],
                         capture_output=True, text=True, check=False).stdout
    found = [line[len("worktree "):] for line in out.splitlines() if line.startswith("worktree ")]
    # each as given and as resolved: a case may name a symlinked alias of a checkout
    return list(dict.fromkeys([str(Path(root).resolve()), str(root),
                               *(p for f in found for p in (str(Path(f).resolve()), f))]))


def _make_copy(root: Path, workspace: Path) -> str:
    """The evaluator's copy of the built tree in ``workspace``: "" when made, else why not. It
    judges committed code, so uncommitted changes to tracked files (the records in .iaso
    aside: they are given in the subject) are refused, never judged
    stale."""
    dirty = subprocess.run(["git", "-C", str(root), "diff", "HEAD", "--name-only", "--", ".",
                            ":!.iaso"], capture_output=True, text=True, check=False)
    if dirty.returncode == 0 and dirty.stdout.strip():
        return "the built tree has uncommitted changes; commit them, then evaluate"
    for argv in runmod.copy_argvs(root, workspace):
        done = subprocess.run(argv, capture_output=True, text=True, check=False)
        if done.returncode:
            return (f"the evaluator's copy of the built tree could not be made: "
                    f"{(done.stderr or done.stdout).strip()[:200] or done.returncode}")
    return ""


def _uncopied(root: Path) -> str:
    """The new files git does not hold yet, which the evaluator's copy lacks ("" for none)."""
    out = subprocess.run(["git", "-C", str(root), "ls-files", "--others", "--exclude-standard",
                          "--", ".", ":!.iaso"], capture_output=True, text=True, check=False)
    new = out.stdout.splitlines() if out.returncode == 0 else []
    return ", ".join(new[:5]) + (f" and {len(new) - 5} more" if len(new) > 5 else "")


CLOSED_BRIEF = """
You work closed off: the home folder is empty, nothing outside the project and your workspace \
is there, and the network reaches only the models you and your cases run on. A proof that needs \
anything else (a web page, a package to download, the owner's own files) is "could not check", \
with "limit": true and what was out of reach in the summary.
"""


def _closed(root: Path, workspace: Path, env: dict[str, str], binary: str,
            codex: bool) -> contextlib.AbstractContextManager[closed.Box]:
    """The box of one run: what it may read and write, and where its door leads."""
    from iaso.config import load_config
    from iaso.heavy import common_dir

    config = load_config(root)
    read = [root, *closed.programs(binary, *runmod.BUILD_TOOLS, str(config.verify.python or ""))]
    write = [workspace]
    urls = [str((config.judgment.judge or {}).get("base_url") or "")]
    if codex:      # its login, and the model provider its own config chooses
        home = Path(env.get("CODEX_HOME") or Path.home() / ".codex")
        write.append(home / "auth.json")
        if provider := runmod.codex_provider(env):
            read.append(home / "config.toml")
            urls.append(str(provider.get("base_url") or ""))
    return closed.box(read, write, closed.hosts(env, *urls), common_dir(root).resolve())


def _lend(box: closed.Box, root: Path, env: dict[str, str], minutes: int, codex: bool) -> str:
    """Give the box the judge's key and Claude's pass; "" or why the run cannot sign in."""
    from iaso.hosts.claude_code import LOGIN_VARS
    from iaso.judgment.decider import resolve_key

    key = env[runmod.EVAL_JUDGE_ENV]
    keys = {key: resolve_key(root, env, key) or ""}
    if not codex and not any(env.get(n) for n in (*LOGIN_VARS[1:], "ANTHROPIC_AUTH_TOKEN")):
        keys[closed.TOKEN] = env[closed.TOKEN] = closed.claude_pass(env, minutes)
        if not keys[closed.TOKEN]:
            return (f"no Claude sign-in lasts the {minutes} minutes of the run: start claude "
                    "once, which renews it, then evaluate again")
    box.lend(keys)
    return ""


def _evaluate(root: Path, name: str, subject: str, model: str, minutes: int, claude: Any,
              binary: str, host: str, extra_env: dict[str, str],
              codex: bool = False) -> Verdict:
    boxed = codex or claude is runmod._claude_call    # the real session, not a stand-in for it
    if boxed and (why := closed.missing(host)):   # the owner, 2027-01-02: "Don't run it, say why"
        return Verdict(name, "could not check", why, Path())
    workspace = Path(tempfile.mkdtemp(prefix="iaso-proof-"))
    box: closed.Box | None = None
    closing = contextlib.ExitStack()
    try:
        before, uncopied = _fingerprint(root), ""
        from iaso.background import child_env

        env = child_env()   # no hook GIT_DIR: the evaluator's git stays in its workspace
        if (root / "src" / "iaso").is_dir():   # the case and the scratch hooks run the tree
            env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(root / "src"),
                                                              env.get("PYTHONPATH", "")]))
        env.update(extra_env)
        # report-d00cbd91, report-5b54fe3b: no sandbox on Hermes, and Claude's edits are
        # accepted: both work on their own copy and their cases check where they run
        own_copy = host == "hermes" or not codex
        if own_copy:
            env[runmod.EVAL_WORKSPACE] = str(workspace)
            env[runmod.EVAL_TREE] = os.pathsep.join(_checkouts(root))
            if host != "hermes":
                why = _make_copy(root, workspace)
                if why:
                    return Verdict(name, "could not check", why, Path(), limit=True)
                if (workspace / "tree" / "src" / "iaso").is_dir():   # the copy's own iaso
                    env["PYTHONPATH"] = os.pathsep.join(filter(
                        None, [str(workspace / "tree" / "src"),
                               *(p for p in env.get("PYTHONPATH", "").split(os.pathsep)
                                 if p != str(root / "src"))]))
        if own_copy:   # report-122cf13b: the brief keeps it out of the built tree
            system = hermes_brief(workspace, root, model, host)
            if host != "hermes":
                system += live(root, binary, env, "claude")
            message = (f"{subject}\nYour workspace is {workspace}; work only there. The built "
                       f"tree is at {root}: never write in it; work on your copy at "
                       f"{workspace}/tree.")
            if uncopied := _uncopied(root):
                message += f" Not in your copy, because they are not committed: {uncopied}."
        else:
            system = BRIEF + CODEX_BRIEF + live(root, binary, env, "codex")
            message = f"{subject}\nThe built tree is at {root}."
        from iaso.config import load_config, model_of
        from iaso.judgment.decider import credential_env

        env[runmod.EVAL_JUDGE_ENV] = credential_env(load_config(root))
        if boxed:
            box = closing.enter_context(_closed(root, workspace, env, binary, codex))
            if why := _lend(box, root, env, minutes, codex):
                return Verdict(name, "could not check", why, Path())
            system += CLOSED_BRIEF
        began = time.monotonic()
        if codex:
            chosen = model_of(load_config(root), model, "codex")
            env[runmod.EVALUATOR_SANDBOX] = "1"
            got = runmod._codex_call(
                binary, workspace, message, model=chosen,
                resume=False, system=system, timeout_s=minutes * 60, env=env,
                extra=[], answer=workspace / ".answer.txt", box=box)
        else:
            # an OpenRouter id on Hermes is used as it is; a Claude level maps to its model
            chosen = model if host == "hermes" else model_of(load_config(root), model,
                                                             "claude-code")
            got = claude(binary, workspace, message, model=chosen, session_id=None,
                         system=system, timeout_s=minutes * 60, env=env, max_turns=None,
                         extra=[], tools=["Read", "Glob", "Grep", "Write", "Edit"],
                         **({"box": box} if box else {}))
        runmod.record_use(root, f"proof {name}", chosen, time.monotonic() - began, got)
        verdict, summary, checked, limit = _read_verdict(workspace)
        if error := got.get("error"):   # the session itself, not the tree: the evaluator's own
            # limit, unless it ran out of time, disk space or the provider's quota: none is a
            # defect; a failure it found still goes to the owner
            full = got.get("storage_error")
            limit = limit or (verdict != "not verified" and not (
                got.get("capped") or full or OUT_OF_QUOTA.search(str(error))))
            verdict, summary = "could not check", (
                f"the evaluator ran out of disk space: {error}" if full and not limit
                else f"the evaluator's session failed: {error}")
        # nothing in the box can change the tree, so for a run on its own copy a change is
        # somebody else's work; Codex reads the tree itself and would have judged a mix
        elif not (box and own_copy) and _fingerprint(root) != before:
            verdict, summary, limit = "could not check", TREE_NOT_HELD, False
        elif uncopied and verdict != "verified":    # it may have failed for lack of them alone
            summary += f" (not in the evaluated copy, because not committed: {uncopied})"
        refused = [h for h in box.door.refused if not h.endswith(closed.NOISE)] if box else []
        if refused and verdict != "verified" and not error:   # it may be why
            summary += (" (the evaluator is closed off from the internet and was refused "
                        f"{', '.join(refused[:5])})")
        check, expect, failure = _read_check(workspace) if verdict == "could not check" \
            else ("", "", "")
        return Verdict(name, verdict, summary, Path(), checked, limit, check, expect, failure,
                       fault.read(workspace) if verdict == "not verified" else {},
                       _read_remarks(workspace) if verdict == "verified" else ())
    finally:
        closing.close()
        from iaso.understand.recover import forget_sessions_under

        forget_sessions_under(workspace)   # report-251bc353: nor the host's session folder
        shutil.rmtree(workspace, ignore_errors=True)


def _own_write(path: Path, text: str) -> None:
    """iaso's own write of a proof report (DEC-873): at a stage that freezes it the loop's
    fingerprint takes it in, so no turn end reports it as changed by other means."""
    from iaso import stages
    from iaso.paths import is_checkout

    root = next((p for p in path.parents if is_checkout(p)), None)
    if root is None:
        path.write_text(text, encoding="utf-8")
    else:
        stages.own_write(root, path, text.encode("utf-8"))


def _report(folder: Path, stamp: str, v: Verdict) -> Verdict:
    """SR-397 (owner 2026-11-12): the evidence is a small report in the repository (the
    verdict, what was checked, what was seen); the evaluator's run folder is not kept."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{v.name}-evaluator-{stamp}.md"
    n = 1
    while path.exists():
        n += 1
        path = folder / f"{v.name}-evaluator-{stamp}-{n}.md"
    check, summary = "", v.summary
    if v.check:     # v.check holds the script's text until it is kept here
        from iaso.capture import proof

        # report-16fc558a: read, never run here: the owner runs it, after reading it
        text = proof.with_prelude(v.check)
        script = path.with_name(path.stem + "-check.sh")
        _own_write(script, text)
        wrong = proof.guided_faults(text)
        if wrong:
            script.unlink(missing_ok=True)
            summary += f" (the check script it wrote is not offered: {' '.join(wrong.split())})"
        else:
            check = str(script)
    _own_write(path, f"# {v.name}: the evaluator's verdict\n\nVerdict: {v.verdict}\n\n"
                     f"Checked: {v.checked or 'not stated'}\n\nSaw: {summary}\n"
                     + ("\nOutside what was asked:\n" + "".join(f"- {r}\n" for r in v.remarks)
                        if v.remarks else ""))
    return replace(v, summary=summary, report=path, check=check)


def _relative(root: Any, path: str) -> str:
    """``path`` from the repository's root, as the owner runs it; unchanged outside it."""
    if path and Path(path).resolve().is_relative_to(Path(root).resolve()):
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    return path


def _intent_of(index: Any, record: Any) -> str:
    """The intent a requirement derives from (its first such link), else ``""``."""
    for link in record.links:
        target = index.get(link.target.record or "")
        if link.kind in ("derives_from", "decides") and target is not None \
                and target.kind == "intent":
            return str(target.id)
    return ""


def _log_run(core: Any, name: str, got: Verdict, level: str | None) -> None:
    """SR-467: the evaluator's run in the model-run log, with its provider and model; a run
    its provider could not serve is waiting, with the cause."""
    from iaso import modelruns
    from iaso.config import model_of
    from iaso.contracts import host_unavailable
    from iaso.hosts.hermes import models as hermes_models

    try:
        provider = _runs_on(Path(core.root))     # the provider evaluate() ran on
        level = level or owner_model(provider, Path(core.root)) or "sonnet"
        if provider == "hermes":   # as evaluate(): a Claude level is no OpenRouter id
            model = level if "/" in level else hermes_models.DEFAULT_MODEL
        else:
            model = model_of(core.config, level, provider)
    except Exception:  # noqa: BLE001 - no provider to name: nothing to log
        return
    if not provider:
        return
    waiting = got.verdict == "could not check" and host_unavailable(got.summary)
    modelruns.record(core.root, f"evaluator-{name}", "evaluator", provider, model,
                     "waiting" if waiting else "ran", got.summary if waiting else "")


def _assumptions(core: Any, intent: str) -> str:
    """SR-621: the assumptions of ``intent``, those it lists itself and the decisions that carry a
    check, each with the check and the result its loop holds; then what other work decided about
    its requirements: an old assumption failed a pane that followed the newer decision (SR-413)."""
    from iaso.capture.records import assumptions_of
    from iaso.query import superseded_ids
    from iaso.readback import _items
    from iaso.understand import cmd_intent, verification
    from iaso.understand.cmd_intent import requirements_of

    held: dict[str, Any] = {}
    for _path, data in cmd_intent.loops(Path(core.root)):
        if data.get("intent") == intent:
            held = (data.get("verification") or {}).get("lines") or {}
    out = ""
    for n, (item, text) in enumerate(_items(core.index()[intent].fields.get("assumptions")), 1):
        rid = f"{intent}/{item or f'A-{n}'}"
        row = held.get(rid, {})
        out += (f"Assumption {rid}: {text}; check: {row.get('check') or 'none set'}; "
                f"result: {row.get('summary') or 'not run yet'}\n")
    for a in assumptions_of(core, intent):
        row = held.get(a.id, {})
        out += (f"Assumption {a.id}: {a.fields.get('question')} "
                f"(assumed: {a.fields.get('chosen')}); "
                f"check: {row.get('check') or a.fields['check']}; "
                f"result: {verification.result(a, row) or 'not run yet'}\n")
    if not out:
        return ""
    index, members = core.index(), set(requirements_of(core, intent))
    old = superseded_ids(index)
    for d in index.values():
        if (d.kind == "decision" and d.id not in old and _intent_of(index, d) != intent
                and any(x.kind == "decides" and x.target.record in members for x in d.links)):
            out += f"Also decided, {d.id}: {d.fields.get('question')} {d.fields.get('chosen')}\n"
    return out + ("The assumptions are as they were when the work began. Where one differs from a "
                  "requirement or from what was also decided, it no longer counts: never "
                  "fail the work for following those newer words.\n")


def grouped(core: Any, ids: list[str]) -> dict[str, tuple[str, list[Any]]]:
    """The requirements of ``ids`` by the intent they derive from, each with what its evaluator
    is given: an intent id stands for its requirements that carry a proof, a requirement of no
    intent is alone. Refused for a proof the owner did not pick the evaluator for."""
    from iaso.capture import proof
    from iaso.understand.cmd_intent import requirements_of

    index = core.index()
    wanted: list[str] = []
    for i in dict.fromkeys(ids):
        record = index.get(i)
        if record is not None and record.kind == "intent":
            wanted += [r for r in requirements_of(core, i) if proof.proof_of(index[r])]
        else:
            wanted.append(i)
    records = [proof._requirement(core, i) for i in dict.fromkeys(wanted)]
    for record in records:
        if not proof.evaluator_picked(record, core):
            raise ValueError(f"the owner did not pick the evaluator for {record.id}: show the "
                             f"proof and ask them, iaso proof {record.id} --ask")
    groups: dict[str, list[Any]] = {}
    for record in records:
        groups.setdefault(_intent_of(index, record) or record.id, []).append(record)
    out = {}
    for name, members in groups.items():
        intent = index.get(name)
        said = "" if intent is None else str(
            intent.fields.get("readback") or intent.fields.get("statement") or "")
        told = "" if intent is None or intent.kind != "intent" else (
            f"{intent.id}: {intent.title}\n{said}\n"
            "Exercise this intent end to end through the proofs of its requirements below; "
            "give one verdict for the whole.\n\n")
        if told:   # SR-621: the assumptions with their checks and results, beside the requirements
            told += _assumptions(core, name) + "\n"
        out[name] = (told + "\n".join(subject(r) for r in members), members)
    return out


def guarded(run: Any, root: Path, name: str, text: str, **kw: Any) -> Verdict:
    try:
        return run(root, name, text, **kw)
    except Exception as exc:  # noqa: BLE001 - one evaluator's crash keeps the others' verdicts
        return Verdict(name, "could not check",
                       f"the evaluator's run failed: {type(exc).__name__}: {exc}", Path())


def evaluate_proofs(core: Any, ids: list[str], *, run: Any = evaluate,
                    **kw: Any) -> list[dict[str, Any]]:
    """One evaluator per intent (owner 2026-11-24, DEC-619; before that one per proof,
    SR-399): each group of ``grouped`` gets one run that exercises the intent through all their
    proofs and gives one verdict, recorded on each of them (SR-397). The groups run at the same
    time."""
    groups = grouped(core, ids)

    def one(item: tuple[str, tuple[str, list[Any]]]) -> Verdict:
        name, (text, members) = item
        # DEC-468: 30 minutes per proof unless another limit is named
        return guarded(run, Path(core.root), name, text,
                       **{**kw, "minutes": kw.get("minutes") or 30 * len(members)})

    with ThreadPoolExecutor(max_workers=len(groups) or 1) as pool:
        verdicts = list(pool.map(one, groups.items()))
    return record(core, {n: [r.id for r in members] for n, (_, members) in groups.items()},
                  {r.id: r.hash for _, members in groups.values() for r in members}, verdicts,
                  model=kw.get("model"), folder=kw.get("runs_dir"))


def record(core: Any, members: dict[str, list[str]], given: dict[str, str],
           verdicts: list[Verdict], *, model: str | None = None,
           folder: Path | None = None) -> list[dict[str, Any]]:
    """Record each evaluator's verdict on its ``members``, whose words were ``given`` to it."""
    from iaso.capture import proof

    for v in verdicts:
        _log_run(core, v.name, v, model)
    # written once every evaluator is done: a report in the tree while another runs would read
    # to that evaluator as the built tree changing under it (DEC-471)
    folder, stamp = folder or state_dir(Path(core.root)) / "proofs", \
        time.strftime("%Y%m%dT%H%M%S")
    verdicts = [_report(folder, stamp, v) for v in verdicts]
    from iaso import log

    for v in verdicts:   # a new name each time, so nothing of another session's is in it
        log.note_write(core.root, v.report, new=True)
        if v.check:
            log.note_write(core.root, Path(v.check), new=True)
    from iaso.api import open_core

    core = open_core(core.root)   # the records as they are now, not as read before the runs
    rows = []
    for v in verdicts:
        limited = []
        # SR-727: settled before the verdict is logged, which says which example it was
        said, against = fault.found(core, v, [i for i in members[v.name] if (
            r := core.index().get(i)) is not None and r.hash == given[i]])
        for sr_id in members[v.name]:
            verdict, summary = v.verdict, v.summary
            # SR-397 EX-6: a verdict counts only for the words the evaluator was given
            now = core.index().get(sr_id)
            same = now is not None and now.hash == given[sr_id]
            if verdict != "could not check" and not same:
                verdict, summary = "could not check", \
                    "the requirement was reworded while the evaluator ran"
            limit = verdict == "could not check" and bool(getattr(v, "limit", False)) and same
            got = proof.record_verdict(core, sr_id, verdict, summary, str(v.report), limit,
                                       fault.name(said), said)
            if limit:
                limited.append(sr_id)
            rows.append({"id": sr_id, "verdict": verdict, "summary": summary,
                         "report": str(v.report), "retry_left": got.get("retry_left", False),
                         "limit": limit, "check": _relative(core.root, getattr(v, "check", "")),
                         "expect": getattr(v, "expect", ""),
                         "failure": getattr(v, "failure", "")})
        done = fault.correct(core, said) if said else ""
        for row in rows[-len(members[v.name]):]:
            row.update(fault=done, against=against, code=v.fault.get("code", ""),
                       remarks=v.remarks)
        if limited:   # DEC-620: the limit is filed as a defect, once per evaluator run
            from iaso import debug

            debug.flag(core.root, "The proof evaluator could not check "
                       f"{', '.join(limited)} from its own sandbox limit: {v.summary}")
    return rows


def lines(rows: list[dict[str, Any]]) -> list[str]:
    """SR-397, SR-398: what the agent does next, one line per proof."""
    out: list[str] = []
    noted: dict[str, None] = {}     # one evaluator's remarks stand on each row it judged
    for r in rows:
        i, why = r["id"], r["summary"]
        # said as it is: agents told "the code" went on to repair code that works (2027-01-02)
        named = r.get("against") or r.get("code")
        code = f"at fault: the code ({named})" if named else (
            "the evaluator named no fault: see first whether the code, its trial or what stands "
            "around it kept this from being shown")
        if r["verdict"] == "verified":
            out.append(f"iaso: {i} verified: {why} (evidence: {r['report']}); the proof is "
                       "confirmed: tell the owner this verdict, that it is confirmed (not "
                       "pending their acceptance) and where the evidence is; ask nothing")
            noted.update(dict.fromkeys(r.get("remarks") or ()))
        elif r["verdict"] == "not verified" and r.get("fault"):   # SR-727
            out.append(f"iaso: {i} not verified: {why}; {r['fault']}")
        elif r["verdict"] == "not verified" and r["retry_left"]:
            out.append(f"iaso: {i} not verified: {why}; {code}; repair that and run iaso "
                       f"evaluate proof {i} again; the owner is not asked")
        elif r["verdict"] == "not verified":
            out.append(f"iaso: {i} still not verified after the retry: tell the owner in one "
                       f"plain line what was not shown ({why}); {code}; the loop stays "
                       "open and nothing is merged")
        else:   # SR-472: the owner checks it by hand
            filed = "; the evaluator's own sandbox limit is filed as a defect" \
                if r.get("limit") else ""
            run_it = (f"offer the guided check it wrote: iaso proof {i} --guided "
                      f"{shlex.quote(r['check'])} --expect {shlex.quote(r['expect'])} "
                      f"--failure {shlex.quote(r['failure'])}") if r.get("check") else (
                f"it left no script: write one in the repository that checks it with one "
                f"command, then iaso proof {i} --guided SCRIPT --expect ... --failure ...")
            out.append(f"iaso: {i} could not be checked: {why}{filed}. The merge waits; "
                       f"{run_it}, then iaso proof {i} --ask and ask the owner")
    if noted:
        out += [REMARKS, *(f"  - {remark}" for remark in noted)]
    return out


def check_fix(root: Path, case: dict[str, Any], branch: str, *, run: Any = evaluate,
              **kw: Any) -> str:
    """SR-396 EX-5, DEC-470: "" when the evaluator verified the fix of ``case`` on the worktree
    holding ``branch``, else the summary (not verified and could not check alike)."""
    from iaso import selfdebug

    tree = selfdebug._checked_out(Path(root), branch)
    made = None
    if tree is None:   # report-251bc353: the case copy is gone once its fix is committed;
        # the branch is checked out for the check alone, never another tree in its place
        from iaso import workcopy

        try:
            made = tree = workcopy.make(Path(root), "check", selfdebug._slug(str(case.get("id"))),
                                        {"case": case.get("id"), "pid": os.getpid()},
                                        branch=branch)
        except (workcopy.Refused, RuntimeError):
            return f"no worktree holds {branch}: the fix could not be checked"
    try:
        reported = case.get("detail") or case.get("what") or case.get("id")
        text = (f"Defect {case.get('id')}: {reported}\n\nCheck on this tree that the reported "
                "behaviour is gone.\n")
        v = run(tree, f"fix-{case.get('id')}", text, **kw)
        return "" if v.verdict == "verified" else v.summary
    finally:
        if made is not None:
            subprocess.run(["git", "worktree", "remove", "--force", str(made)], cwd=root,
                           capture_output=True)
