# Security

## What leaves the machine

iaso sends no telemetry. It keeps its records in your repository and calls out only in these cases.

- `claude -p`: the judge, the evaluator and, when selected, the background fixer run your local `claude` CLI
  (`src/iaso/understand/dispatch/claude_code.py`, `src/iaso/selfdebug.py` and `src/iaso/evaluate/`).
  It runs on your machine under your own Claude login.
- Shipped Claude Code workflows start Claude model agents under your Claude login when invoked
  (`plugin/workflows/intent-build.js`, `plugin/workflows/debug-cases.js`, and
  `plugin/workflows/land.js`). Intent build supplies the intent and session IDs, plan summaries,
  and any notes provided by the main session. Debug supplies each case's ID, kind, target,
  and detail. Landing supplies the branch, worktree, and the checks to run. Prompts can include
  previous agents' findings, and the agents can read context from their assigned worktree.
- Reopening an intent loop starts a local interactive Claude session and passes it the loop's
  intent brief as the initial prompt. Claude processes it under your login (`src/iaso/understand/loops.py`).
- Intent judge: with `OPENROUTER_API_KEY` configured, iaso sends judgment requests to OpenRouter
  for HeyGen Decision Turbo and falls back to Perplexity Decider when HeyGen is unavailable or out
  of credits. With no key configured, it sends no request. The calls are in `src/iaso/judgment/decider.py`.
  If you configure a different `judgment.judge.base_url` or `judgment.judge.path`, requests use
  that endpoint and carry the configured judge credential.
- OpenRouter model dispatch: when `understand.dispatch` selects `openrouter`, iaso sends the model
  job's instructions, inputs and response schema to OpenRouter's chat-completions endpoint. This
  dispatch uses its configured model and requires an OpenRouter key. If `OPENROUTER_BASE_URL` is
  set, it sends the job and bearer credential to that destination. The calls are in
  `src/iaso/understand/dispatch/openrouter.py`.
- Codex and Hermes model dispatch: when `understand.dispatch` selects `codex` or `hermes`, iaso
  passes the model job to the local `codex exec` or `hermes -z` command. The CLI sends the job to
  its configured model provider. The adapters are `src/iaso/understand/dispatch/codex.py` and
  `src/iaso/understand/dispatch/hermes.py`.
- Background fixer through Codex: when `understand.dispatch` routes the fixer to `codex`, iaso
  invokes the local `codex exec` command with the defect's id, kind, target and detail, its log
  entry, the referenced record text, the diagnosis and notes from earlier rounds. Codex can read
  and write the isolated fix worktree; its CLI sends the job and any worktree context it reads to
  its configured model provider (`src/iaso/selfdebug.py`).
- Loopback only: `src/iaso/browser/launch.py` checks the local browser server on `127.0.0.1`.
  The browser UI uses the same origin and sends the room token to the local API for workspace details,
  studies and their media, and reading or updating your understanding of the project
  (`ui/src/lib/api.ts`, `ui/src/App.svelte`, and `ui/src/components/Studies.svelte`).
- First use of the plugin: `plugin/scripts/iaso` builds iaso's own Python environment once. With `uv`
  it runs `uv venv --python 3.12` (uv may download Python 3.12) and `uv pip install` of the wheel
  shipped in the plugin; without uv, `python -m venv` and `pip install` of that wheel. Installing the
  wheel downloads its one dependency, PyYAML, from PyPI. Nothing from your repository is sent.
- Update check: since the plugin's `plugin.json` names its repository, a detached process runs
  `git ls-remote https://github.com/Cols77/iaso refs/heads/main` to tell you whether the installed
  plugin is behind GitHub's main (`src/iaso/build.py`). A successful check is cached for 15 minutes.
  A failed check can be retried after 60 seconds. The check reads one commit ID and sends nothing
  from your repository.
- Defect issues, off by default: with `post_defects: true` under `understand:` in your own settings
  (`~/.iaso/config.yaml`; a project's shared settings turn nothing on) and the `gh` CLI installed, a
  defect of iaso's own that it could not fix is filed as a GitHub issue under your `gh` login on
  `Cols77/iaso` (`src/iaso/selfdebug.py`). The issue holds iaso's version, the step of iaso that
  failed, the places in iaso's own code and the error text made again from iaso's own source
  (`src/iaso/elsewhere.py`); no project name, path, file name, record or word of yours.
- Open issues, in iaso's own repository only: a new session lists the open issues of `Cols77/iaso`
  with `gh issue list`, and reads them only after your yes (`src/iaso/understand/issues.py`). Nothing
  is written there.

These are all the outgoing calls in the code: a search of `src/` and `plugin/` for `urlopen(`,
`http.client`, `requests`, `httpx`, `aiohttp` and `fetch(` finds exactly the three files above,
and a search of their subprocess calls for `git ls-remote`, `fetch`, `clone`, `push` and `pull`,
`gh`, `curl`, `uv`, `pip` and `npm` finds only the first-use install, the update check, the
defect issues and the list of open issues.

## Reporting a vulnerability

Open a private security advisory on https://github.com/Cols77/iaso/security/advisories/new.
