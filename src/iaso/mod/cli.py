"""``iaso mod hello|room|study|known|loops|reopen|send``: the commands only iaso's panel (the
Claude Code mod)
runs.

All of them take ``--session <id>`` and read one JSON object on stdin; none takes a key in argv.

- ``hello``  stdin ``{"key_digest": "<sha256 hex of the 32 key bytes>"}``: registers the panel
  for the session (the first registration wins). Answer ``{active, since, session}``.
- ``room``   ``--study <slug>``, stdin ``{"key": "<64 hex>"}``: the owner pressed the band's new
  study line: the browser room opens on it and the study is marked opened (SR-294). Answer
  ``{origin, slug, status}``. ``--overview`` in place of ``--study``: the owner pressed the
  band's overview button: the room opens on that page (SR-665). Answer ``{origin, page}``.
- ``study``  ``--study <slug> --depth md|diagrams|none``, stdin ``{"key": "<64 hex>"}``: the
  owner's choice on a study idea in the band: accepted at that depth, or declined ('not now',
  ``none``) (SR-294 EX-7..EX-9, DEC-207). ``video`` is refused until video studies exist.
  Answer ``{slug, status, depth}``. Never opens the room. ``--refresh yes|no`` in place of
  ``--depth``: the owner's press on a study whose records changed: rewrite it at the same
  depth, or not now (SR-360 EX-2, DEC-336). Answer ``{slug, status, depth, refresh}``.
- ``known``  stdin ``{}``: the known problems the band counts and its pane lists (SR-367), read
  only. Answer ``{open, issues: [{id, title, symptom, cause, fix, fixed, state, history}]}``.
- ``loops``  stdin ``{}``: the loops of the project the band counts and its pane lists (SR-393),
  read only: what ``iaso loops --json`` answers, with the one change stamp's path.
- ``settings`` stdin ``{}`` or ``{"tab": ..., <change>}``: the settings pane (SR-543): saves the
  change when one is given (refused, exit 3, when it is not valid), answers
  ``iaso.settingspane.read``.
- ``reopen`` ``--loop <id>``, stdin ``{"key": "<64 hex>"}``: the owner pressed reopen on an idle
  loop's row: a new session opens on it in its own window (SR-394). Answer ``{opened, command,
  line}``; on a live loop its window is brought forward instead (SR-414, answer ``{opened: false,
  shown, line}``); exit 1 when nothing opened or shown (the line gives the command by hand).
- ``send``   ``--loop <id>``, stdin ``{"key": "<64 hex>", "text": "<words>"}``: the owner typed
  a message on a working loop's row: it is queued for that session (SR-395). Answer ``{sent,
  line}``; exit 1 when no session works on the loop.

Exit codes: 0 done, 1 no such study or it did not start, 2 usage, 3 refused (the agent
session marker, no panel registered, no key, another key): nothing written."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from iaso.cliutil import EXIT_OK, EXIT_REFUSED, EXIT_USAGE, add_common, resolve_root


def _answer(data: Any, as_json: bool) -> None:
    if as_json:
        sys.stdout.write(json.dumps(data, ensure_ascii=False, sort_keys=True) + "\n")
    elif isinstance(data, dict) and data.get("line"):
        print(data["line"])


def run(command: str, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="iaso mod")
    parser.add_argument("action",
                        choices=("hello", "room", "study", "known", "loops", "reopen", "send",
                                 "settings"))
    add_common(parser)
    parser.add_argument("--session", required=True)
    parser.add_argument("--study", default=None)
    parser.add_argument("--overview", action="store_true")
    parser.add_argument("--loop-map", action="store_true")
    parser.add_argument("--loop", default="")
    parser.add_argument("--depth", default=None)
    parser.add_argument("--refresh", choices=("yes", "no"), default=None)
    args = parser.parse_args(argv)
    from iaso.api import open_core
    from iaso.mod import session

    payload = session.read_stdin_json(sys.stdin)
    root = Path(resolve_root(args.root))
    try:
        if args.action == "hello":
            core = open_core(root)
            data = session.hello(core, args.session, payload.get("key_digest"))
            _answer({"active": bool(data["active"]), "since": data["since"],
                     "session": args.session}, args.as_json)
            return EXIT_OK
        if args.action == "known":
            from iaso import debug

            _answer(debug.known_pane(root), args.as_json)
            return EXIT_OK
        if args.action == "loops":
            from iaso.understand import loops

            _answer(loops.shared(root), args.as_json)
            return EXIT_OK
        if args.action == "settings":
            from iaso import settingspane

            if payload.get("tab"):
                # a change is the owner's press in the panel: its key, never an agent's shell
                session.check_key(root, args.session, payload, "settings")
                refusal = settingspane.save(root, str(payload["tab"]),
                                            **{k: v for k, v in payload.items()
                                               if k not in ("tab", "key")})
                if refusal:
                    print(f"iaso mod settings: {refusal}", file=sys.stderr)
                    return EXIT_REFUSED
            _answer(settingspane.read(root), args.as_json)
            return EXIT_OK
        if args.action == "reopen":
            from iaso.understand import loops

            session.check_key(root, args.session, payload, "reopen")
            if not args.loop:
                print("iaso mod reopen: --loop is required", file=sys.stderr)
                return EXIT_USAGE
            done = loops.reopen(root, loop=args.loop)
            _answer(done, args.as_json)
            return EXIT_OK if done["opened"] or done.get("shown") else 1
        if args.action == "send":
            from iaso.understand import loops

            session.check_key(root, args.session, payload, "send")
            if not args.loop:
                print("iaso mod send: --loop is required", file=sys.stderr)
                return EXIT_USAGE
            _answer(loops.send(root, words=args.loop, text=str(payload.get("text") or "")),
                    args.as_json)
            return EXIT_OK
        if args.action == "room":
            from iaso.browser import launch

            session.check_key(root, args.session, payload, "room")
            key = str(payload["key"]).lower()
            if args.overview:
                _answer(launch.open_overview(root, args.session, key), args.as_json)
                return EXIT_OK
            if args.loop_map:
                _answer(launch.open_loop(root, args.session, key), args.as_json)
                return EXIT_OK
            if not args.study:
                print("iaso mod room: --study, --overview or --loop-map is required",
                      file=sys.stderr)
                return EXIT_USAGE
            _answer(launch.open_study(root, args.session, key, args.study), args.as_json)
            return EXIT_OK
        if args.action == "study":
            from iaso import study

            session.check_key(root, args.session, payload, "study")
            if not args.study or not (args.depth or args.refresh):
                print("iaso mod study: --study and --depth (or --refresh) are required",
                      file=sys.stderr)
                return EXIT_USAGE
            try:
                if args.refresh:
                    chosen = study.refresh(root, args.study, args.refresh == "yes")
                    _answer({"slug": args.study, "status": chosen["status"],
                             "depth": chosen.get("depth", ""), "refresh": chosen["refresh"]},
                            args.as_json)
                    return EXIT_OK
                chosen = study.choose(root, args.study,
                                      None if args.depth == "none" else args.depth)
            except ValueError as exc:
                print(f"iaso mod study: {exc}", file=sys.stderr)
                return EXIT_USAGE
            _answer({"slug": args.study, "status": chosen["status"],
                     "depth": chosen.get("depth", "")}, args.as_json)
            return EXIT_OK
    except session.Refused as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_REFUSED
    except (LookupError, ValueError, OSError) as exc:   # no such study or loop, or it did not start
        print(f"iaso mod {args.action}: {exc}", file=sys.stderr)
        return 1
