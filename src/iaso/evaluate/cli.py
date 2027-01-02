"""SR-344, SR-348: ``iaso evaluate <task> (--no-limits | --max-exchanges N --max-turns N
--max-minutes N) [--model M] [--owner-model M] [--rounds N] [--runs-dir D]``. SR-717: with
``--recipe NAME`` (several times) each recipe runs the task, and the runs are compared."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any


def _proof(command: str, argv: list[str], own: bool = False) -> int:
    """SR-397: ``iaso evaluate proof INT-### | SR-### ...``, one evaluator per intent. SR-726:
    the check is a process of its own (``own``), which this call starts or goes on with."""
    import argparse

    from iaso.api import open_core
    from iaso.capture.records import CaptureError
    from iaso.cliutil import resolve_root
    from iaso.evaluate import fault, proofcheck, waiting

    parser = argparse.ArgumentParser(
        prog=f"iaso {command} proof",
        description="Run the independent evaluator on the proofs the owner picked it for. While "
                    "it says still running (exit 3), run the same command again.")
    parser.add_argument("ids", nargs="+", metavar="INT-###|SR-###")
    # no default: the owner's pick for the evaluator (iaso models set evaluator ...), else sonnet
    parser.add_argument("--model", default=None)
    parser.add_argument("--max-minutes", type=int, default=None, metavar="N",
                        help="minutes per evaluator (default: 30 for each proof it checks)")
    parser.add_argument("--seconds", type=float, default=waiting.LIMIT_S, metavar="N",
                        help="return after this long while it still runs (default: %(default)g; "
                             "inf: wait until it ends)")
    parser.add_argument("--cloud", action="store_true",
                        help="on the owner's cloud machine; iaso evaluate fetch saves the answer")
    parser.add_argument("--root", default=None)
    args = parser.parse_args(argv)
    try:
        core = open_core(resolve_root(args.root))
        if not own and (settled := fault.settle(core, args.ids)):
            print("\n".join(settled))
            core = open_core(core.root)
        if args.cloud:
            from iaso.evaluate import cloud

            print("\n".join(cloud.start(core, args.ids, model=args.model,
                                        minutes=args.max_minutes)))
            return 0
        if not own:
            proofcheck.grouped(core, args.ids)      # what is refused starts nothing
    except (ValueError, CaptureError) as exc:
        print(f"iaso: evaluate proof: {exc}")
        return 2

    def work() -> tuple[str, int]:
        try:
            rows = proofcheck.evaluate_proofs(core, args.ids, model=args.model,
                                              minutes=args.max_minutes)
        except (ValueError, CaptureError) as exc:
            return f"iaso: evaluate proof: {exc}", 2
        return "\n".join(proofcheck.lines(rows)), \
            0 if all(r["verdict"] == "verified" for r in rows) else 1

    if own:
        return waiting.run(core.root, args.ids, work)
    return waiting.check(core.root, args.ids, [
        *(["--model", args.model] if args.model else []),
        *(["--max-minutes", str(args.max_minutes)] if args.max_minutes else [])], args.seconds)


def _fetch(command: str, argv: list[str]) -> int:
    """``iaso evaluate fetch``: save what the evaluator answered on the owner's cloud machine."""
    import argparse

    from iaso.api import open_core
    from iaso.cliutil import resolve_root
    from iaso.evaluate import cloud, proofcheck

    parser = argparse.ArgumentParser(
        prog=f"iaso {command} fetch",
        description="Read the evaluator's answers from the owner's cloud machine and save them.")
    parser.add_argument("--root", default=None)
    args = parser.parse_args(argv)
    try:
        rows, said, waiting = cloud.fetch(open_core(resolve_root(args.root)))
    except ValueError as exc:
        print(f"iaso: evaluate fetch: {exc}")
        return 2
    print("\n".join([*proofcheck.lines(rows), *said]))
    return 0 if rows and not said and all(r["verdict"] == "verified" for r in rows) else \
        3 if waiting else 1


def _case(command: str, argv: list[str]) -> int:
    """SR-397 EX-8: ``iaso evaluate case <folder>``: an evaluator's case, no fix rounds."""
    import argparse

    from iaso.cliutil import resolve_root
    from iaso.evaluate import owner, tasks

    parser = argparse.ArgumentParser(prog=f"iaso {command} case",
                                     description="Run an evaluation case folder.")
    parser.add_argument("folder")
    parser.add_argument("--model", default=None,
                        help="the working agent's model (default: the recipe's, else haiku)")
    parser.add_argument("--owner-model", default="haiku")
    parser.add_argument("--max-minutes", type=int, default=20, metavar="N")
    parser.add_argument("--max-turns", type=int, metavar="N")
    parser.add_argument("--max-exchanges", type=int, metavar="N")
    parser.add_argument("--host", choices=("claude-code", "hermes"), default="claude-code")
    parser.add_argument("--runs-dir", default=None)
    parser.add_argument("--root", default=None)
    parser.add_argument("--built-tree", action="store_true",
                        help="start the scratch repository from the files --root tracks")
    parser.add_argument("--recipe", default="", metavar="NAME",
                        help="open an intent loop on the first request, set to this recipe")
    parser.add_argument("--price-agreed", action="store_true",
                        help="with --recipe: the owner saw the expected price and said yes")
    args = parser.parse_args(argv)
    from iaso.evaluate import recipe

    try:
        task = tasks.load_case(args.folder)
        args.recipe = recipe.named(args.recipe) if args.recipe else None
        task = recipe.task(task, args.recipe) if args.recipe else task
        args.model = recipe.agent([args.recipe] if args.recipe else [], args.model, "haiku")
    except (OSError, ValueError) as exc:
        print(f"iaso: evaluate case: {exc}")
        return 2
    from iaso.evaluate import run as runmod

    # report-d00cbd91: inside the Hermes proof evaluator a case runs only in its own copy
    why = runmod.case_outside_copy(args.folder, args.runs_dir, resolve_root(args.root),
                                   [task.agent_brief, task.owner_brief, *task.requests])
    if why:
        print(f"iaso: evaluate case: {why}")
        return 2
    extra: dict[str, Any] = {}
    stand_in = owner.ScriptedOwner(args.owner_model, root=resolve_root(args.root))
    if args.host == "hermes":   # SR-477: Hermes works and plays the owner, no Claude
        import contextlib
        import functools
        import shutil

        from iaso.evaluate import hermes_host
        from iaso.hosts.hermes import models as hermes_models

        why = hermes_host.missing()
        if why:
            print(f"iaso: evaluate case: {why}")
            return 1
        from iaso.config import load_config

        log = hermes_host.ModelLog()
        # understand.paid_fallback false keeps the case's agent and stand-in owner on free models
        paid = load_config(resolve_root(args.root)).understand.paid_fallback
        args.model = args.model if "/" in args.model else hermes_models.DEFAULT_MODEL
        args.owner_model = args.model
        stand_in = owner.ScriptedOwner(
            args.owner_model, root=resolve_root(args.root),
            dispatcher=hermes_host.owner_dispatcher(args.owner_model, log, paid))
        binary = shutil.which("hermes")
        extra = {"claude": functools.partial(hermes_host.hermes_turn, log=log,
                                             paid_fallback=paid),
                 "host": "hermes", "models": log, "binary": binary}
        # the evaluator's own profile when it set one, else a throwaway of this run
        guard: Any = contextlib.nullcontext() if os.environ.get("HERMES_HOME") \
            else hermes_models.throwaway_profile(binary, paid_fallback=paid)
        with guard as home:
            if home is not None:
                os.environ["HERMES_HOME"] = str(home)
            try:
                return _run_case(args, task, stand_in, extra)
            finally:
                if home is not None:
                    os.environ.pop("HERMES_HOME", None)
    return _run_case(args, task, stand_in, extra)


def _run_case(args: Any, task: Any, stand_in: Any, extra: dict[str, Any]) -> int:
    from iaso.cliutil import resolve_root
    from iaso.evaluate import run as runmod

    if args.recipe and not os.environ.get(runmod.EVAL_WORKSPACE):   # the evaluator was picked
        from iaso.evaluate import recipe

        folder = Path(args.runs_dir) if args.runs_dir else recipe.runs_folder(
            resolve_root(args.root))
        if recipe.waits(args.model, 1, folder, len(task.requests), args.price_agreed):
            return 3
    try:
        done = runmod.run_task(resolve_root(args.root), task, model=args.model,
                        owner=stand_in, built=args.built_tree, **extra,
                        runs_dir=Path(args.runs_dir) if args.runs_dir else None,
                        limits={"exchanges": args.max_exchanges, "turns": args.max_turns,
                                "minutes": args.max_minutes})
    except (OSError, subprocess.CalledProcessError) as exc:   # --built-tree: no git, no repo
        print(f"iaso: evaluate case: {exc}")
        return 2
    except RuntimeError as exc:   # no claude or codex command, no free run folder: one line
        print(f"iaso: evaluate case: {exc}")
        return 1
    if args.recipe:
        from iaso.evaluate import recipe

        return 0 if recipe.keep(done, task.name, args.recipe, args.model) else 1
    return 0


# SR-344: the cap an evaluate run has when no flag changes it (--no-limits removes it)
DEFAULT_CAP = {"exchanges": 6, "turns": 30, "minutes": 30}


def capped(limits: dict[str, Any], no_limits: bool) -> dict[str, Any]:
    """SR-344: each part not named takes the default cap; --no-limits keeps none."""
    return limits if no_limits else {k: DEFAULT_CAP[k] if v is None else v
                                     for k, v in limits.items()}


def run(command: str, argv: list[str]) -> int:
    import argparse

    from iaso.cliutil import resolve_root
    from iaso.evaluate import owner, tasks
    from iaso.evaluate import run as runmod

    if argv[:1] == ["proof"]:
        return _proof(command, argv[1:])
    if argv[:1] == ["proof-run"]:       # the check's own process (``waiting.start``)
        return _proof(command, argv[1:], own=True)
    if argv[:1] == ["fetch"]:
        return _fetch(command, argv[1:])
    if argv[:1] == ["remote"] and len(argv) == 3:    # iaso's own step on the cloud machine
        from iaso.evaluate import cloud

        return cloud.remote(Path(argv[1]), Path(argv[2]))
    if argv[:1] == ["case"]:
        return _case(command, argv[1:])
    if argv[:1] == ["compare"]:
        from iaso.evaluate import compare

        return compare.main(argv[1:])

    parser = argparse.ArgumentParser(
        prog=f"iaso {command}",
        description="Benchmark: a cheap model works through a task with iaso; prints the score.")
    parser.add_argument("task", choices=tasks.NAMES)
    parser.add_argument("--model", default=None,
                        help="the working agent's model (default: haiku; with --host hermes "
                             "the free OpenRouter default)")
    parser.add_argument("--owner-model", default=None,
                        help="the stand-in owner's model (default: haiku; with --host hermes "
                             "the --model)")
    parser.add_argument("--host", choices=("claude-code", "hermes"), default="claude-code",
                        help="the agent that does the work (hermes: Hermes on OpenRouter, "
                             "no Claude at all; --model is then an OpenRouter model id)")
    parser.add_argument("--rounds", type=int, default=1, metavar="N",
                        help="fix rounds after a run: the issues become debug cases, the debug "
                             "workflow fixes them, the fixes merge, the task runs again "
                             "(default 1; 0 only documents the issues)")
    parser.add_argument("--max-exchanges", type=int, metavar="N",
                        help="owner answers per request; beyond it a question counts unanswered")
    parser.add_argument("--max-turns", type=int, metavar="N", help="agent turns per request")
    parser.add_argument("--max-minutes", type=int, metavar="N", help="minutes per run")
    parser.add_argument("--no-limits", action="store_true", help="run without any limit")
    parser.add_argument("--runs-dir", default=None)
    parser.add_argument("--proof-evaluator", action="store_true",
                        help="the owner picked the independent evaluator for this run's fixes "
                             "at launch")
    parser.add_argument("--next-model", choices=("up", "stay"), default="",
                        help="the owner's pick, made up front, for a fix round that failed: "
                             "the next model up or stay on this model; the run goes on and "
                             "logs it (without it the run ends as waiting for the pick)")
    parser.add_argument("--recipe", action="append", default=[], metavar="NAME",
                        help="run the task in an intent loop set to this recipe; named several "
                             "times, each one runs and the runs are compared (no fix rounds)")
    parser.add_argument("--times", type=int, default=1, metavar="N",
                        help="with --recipe: runs of the task with each recipe (default 1)")
    parser.add_argument("--price-agreed", action="store_true",
                        help="with --recipe: the owner saw the expected price and said yes")
    parser.add_argument("--root", default=None)
    args = parser.parse_args(argv)
    limits = {"exchanges": args.max_exchanges, "turns": args.max_turns,
              "minutes": args.max_minutes}
    limits = capped(limits, args.no_limits)
    root = resolve_root(args.root)
    if args.recipe:
        from iaso.evaluate import recipe

        try:
            args.recipe = [recipe.named(n) for n in dict.fromkeys(args.recipe)]
            args.model = recipe.agent(args.recipe, args.model, None)
        except ValueError as exc:
            print(f"iaso: evaluate: {exc}")
            return 2
    if args.host == "hermes":
        import functools
        import shutil

        from iaso.evaluate import hermes_host

        why = hermes_host.missing()
        if why:
            print(f"iaso: evaluate: {why}")
            return 1
        from iaso.hosts.hermes.models import DEFAULT_MODEL

        # with Hermes every model is an OpenRouter id: the free default, never Claude's haiku
        args.model = args.model or DEFAULT_MODEL
        args.owner_model = args.owner_model or args.model
        named = [m for m in (args.model, args.owner_model) if "/" not in m]
        if named:
            print(f"iaso: evaluate: --host hermes takes OpenRouter model ids (provider/name), "
                  f"not {', '.join(named)}")
            return 2
        from iaso.config import load_config

        paid = load_config(resolve_root(args.root)).understand.paid_fallback
        log = hermes_host.ModelLog()
        binary = shutil.which("hermes")
        stand_in = owner.ScriptedOwner(
            args.owner_model, root=root,
            dispatcher=hermes_host.owner_dispatcher(args.owner_model, log, paid))
        extra = {"claude": functools.partial(hermes_host.hermes_turn, log=log,
                                             paid_fallback=paid),
                 "host": "hermes", "models": log}
    else:
        try:
            provider = runmod.provider_of_session(root)
        except RuntimeError as exc:
            print(f"iaso: evaluate: {exc}")
            return 1
        binary = None   # SR-466: under Codex run_task finds codex itself
        if provider == "codex":
            if runmod.codex_binary() is None:
                print(f"iaso: evaluate: {runmod.CODEX_MISSING}")
                return 1
        else:
            from iaso.hosts.claude_code import claude_binary, claude_missing

            binary = claude_binary()
            if binary is None:
                print(f"iaso: evaluate: {claude_missing()}")
                return 1
        args.model = args.model or "haiku"
        args.owner_model = args.owner_model or "haiku"
        stand_in, extra = owner.ScriptedOwner(args.owner_model, root=root), {}
    kw = {"model": args.model, "binary": binary, "owner": stand_in, **extra,
          "runs_dir": Path(args.runs_dir) if args.runs_dir else None, "limits": limits}
    task = tasks.load(args.task)
    if args.host == "hermes":
        # DEC-712: the run uses a throwaway Hermes profile holding the key in its own
        # secrets file; it is deleted when the run ends
        from iaso.hosts.hermes import models as hermes_models

        saved = os.environ.get("HERMES_HOME")
        with hermes_models.throwaway_profile(binary, paid_fallback=paid) as home:
            os.environ["HERMES_HOME"] = str(home)
            try:
                return _run(root, task, args, kw)
            finally:
                if saved is None:
                    os.environ.pop("HERMES_HOME", None)
                else:
                    os.environ["HERMES_HOME"] = saved
    return _run(root, task, args, kw)


def _run(root: Path, task: Any, args: Any, kw: dict[str, Any]) -> int:
    from iaso.evaluate import loop, proofcheck
    from iaso.evaluate import run as runmod

    if args.recipe:
        from iaso.evaluate import recipe

        return recipe.run(root, task, args.recipe, times=args.times, agreed=args.price_agreed, **kw)
    if args.rounds > 0:   # DEC-309: the loop runs by itself; each fix round ends in a rerun
        check = proofcheck.check_fix if args.proof_evaluator else None
        return loop.run_loop(root, task, rounds=args.rounds + 1, check=check,
                             next_model=args.next_model, **kw)
    name = loop.start(root, task, args.model, 0)
    try:
        runmod.run_task(root, task, **kw)
    finally:
        loop.note(root, name, ended=True)
    return 0
