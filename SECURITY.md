# Security

## What leaves the machine

iaso sends no telemetry. It keeps its records in your repository and calls out only in these cases.

- `claude -p`: the judge, the evaluator and the background fixer run your local `claude` CLI
  (`src/iaso/selfdebug.py` and `src/iaso/evaluate/`). It runs on your machine under your own Claude login.
- JEV (the intent judge): sent only when you set a key (`TYPESAFE_API_KEY`, or `OPENROUTER_API_KEY`
  with the OpenRouter provider). The request goes to `api.typesafe.ai` (default) or `openrouter.ai`.
  With no key set, nothing is sent. The calls are in `src/iaso/judgment/jev.py`
  and `src/iaso/understand/dispatch/openrouter.py`.
- Loopback only: `src/iaso/browser/launch.py` checks the local browser server on `127.0.0.1`.
- Update check: since the plugin's `plugin.json` names its repository, a detached process runs
  `git ls-remote https://github.com/Cols77/iaso refs/heads/main` at most every 15 minutes, to tell you
  whether the installed plugin is behind GitHub's main (`src/iaso/build.py`). It reads one commit id
  and sends nothing from your repository.
- Defect issues, off by default: with `debug.report_issues: true` in `.iaso/config.yaml` and the `gh`
  CLI installed, a defect iaso could not fix itself is filed as a GitHub issue under your `gh` login
  on `Cols77/iaso` (`src/iaso/selfdebug.py`). The issue holds the defect's description, its log
  entry name and its repro command, never the content of your records or code.

These are all the outgoing calls in the code: a search of `src/` for `urlopen(`, `http.client`,
`requests`, `httpx` and `aiohttp` finds exactly the three files above, and a search of its subprocess
calls for `git ls-remote`, `fetch`, `clone`, `push` and `pull`, `gh`, `curl`, `pip` and `npm` finds
only the update check and the defect issues.

## Reporting a vulnerability

Open a private security advisory on https://github.com/Cols77/iaso/security/advisories/new.
