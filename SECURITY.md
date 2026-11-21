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

These are all the outgoing calls in the code: a search of `src/` for `urlopen(`, `http.client`,
`requests`, `httpx` and `aiohttp` finds exactly the three files above.

## Reporting a vulnerability

Open a private security advisory on https://github.com/Cols77/iaso/security/advisories/new.
