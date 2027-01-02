Status: current, partly: capability tables per host; Hermes runtime activation is unverified.

# iaso on other hosts: capability tables

Sub-project 4 (`docs/specs/sp4-hosts-mcp.md`, SR-053 to SR-057; SR-380: the Pi adapter and the MCP
server are removed; the Codex and Hermes adapters are kept and not frozen: their links and tests
count like any other part). Each table records the event
surface of the host version installed on this machine on 2026-10-06, read without running
the host's agent: its documentation or `--help`, and, for Codex, the JSON schemas embedded
in its binary. A row whose host has no mechanism uses the CLI-only fallback: the
instruction block plus `iaso turn start` and `iaso turn end`, which every adapter installs
whatever else the host supports.

Every adapter is thin: it turns the host's event into a `TurnEvent`, calls
`iaso.hosts.neutral.handle_event` (one `iaso` process per event, no daemon, no admission)
and renders the `TurnOutput`. The guard against self-approval is the same on every host:
every owner-only command writes through `approvals.require_owner`, which refuses under the
session marker and refuses, marker or not, unless stdin and stdout are an interactive
terminal where the owner answers `y`. In the tested marked/noninteractive shell boundary,
`iaso approve` (gone, SR-210: refused as no longer existing) exits 3 and writes nothing on
every host. This is not a guarantee about
every agent shell: PTYs, removable markers, and direct file writes are outside that tested
boundary. Marker and TTY checks are defense in depth, not authenticated owner provenance.

Prompts: a prompt that reaches iaso through a host's prompt hook is logged `via: hook`; one the
agent records itself with `iaso turn start` is logged `via: turn` and never confirms anything.

Hook commands that a host runs through the platform shell (Codex's `.codex/hooks.json`) are
rendered by one function, `iaso.hosts.common.shell_command`: POSIX `sh` quoting, and on
Windows a line that cmd and PowerShell both run (backslashed program path, no quoting; a
launcher that would need quoting is refused).

## Codex — `iaso hosts install codex` (SR-054)

Codex 0.160 has lifecycle hooks (`codex features list`: `hooks stable true`) with the
Claude Code wire: the input carries `session_id`, `cwd`, `hook_event_name`, `prompt`,
`source`, `stop_hook_active`; the output accepts `hookSpecificOutput.additionalContext`
(session start, prompt), `decision: block` with a `reason` (stop) and `systemMessage`. Hooks
are read from a layer's `hooks.json` (the project layer is `.codex/hooks.json`); Codex keeps
a trusted hash per hook, so the owner trusts iaso's hooks once in Codex before they run.

| iaso event | Codex mechanism | Installed | Fallback |
|---|---|---|---|
| session-start | `SessionStart` hook in `.codex/hooks.json`: `iaso hook session-start --host codex --format claude` | yes | `AGENTS.md` block, `iaso turn start` |
| prompt | `UserPromptSubmit` hook: `iaso hook prompt --host codex --format claude` (logged `via: hook`) | yes | `iaso turn start` (logged `via: turn`, self-recorded) |
| edit | none needed: the stop event's one `git status` catches every edit | n/a | same |
| stop | `Stop` hook: `iaso hook stop --host codex --format claude` (block at most once, never while `stop_hook_active`) | yes | `iaso turn end` |
| stop (owner summary) | `notify` in `.codex/config.toml`: `iaso hook stop --host codex --format text --notify`, Codex appends the turn's JSON; it refreshes the status, never blocks and never rewrites the stated set (`notify` output is not shown to the owner) | yes, unless the project or user configuration already sets `notify` (kept) | `iaso status` |
| session env | `register(ctx)` calls `ctx.register_session_env` for `IASO_SESSION_ID` and the agent-session marker: each session's tool subprocesses get its own `IASO_SESSION_ID` (the id the hooks pass to iaso) and `hermes`, resolved at spawn, only for sessions a hook has seen inside the project root; a Hermes without it falls back to the process-wide marker below | yes | marker |
| saving (SR-257) | Codex keeps `.git` read-only for the agent's commands. The `PreToolUse` hook, which Codex runs outside the sandbox (verified on Codex 0.177.4), starts the session's worker, and the worker makes the few writes there that a sandboxed iaso command asks for: it reserves record IDs, keeps the version of a file a link was made on, adds an idea of the agent's or notes a part a loop puts off, and makes git's part of a work copy. A request is a name and plain data in `.iaso/cache/git-writes/`; any other request is refused. The worker also asks the models and commits the records iaso wrote. A file it reads in the project (a request, a job) is never evidence: what a judge is shown is read from iaso's own data, and the folder named must be a checkout of this repository. Records are committed, and intent in flight is shared, by the next hook | yes, with trusted hooks | the owner approves that one command outside the sandbox |
| main-checkout write guard (SR-384) | `PreToolUse` on Bash and `apply_patch` (verified on Codex 0.173.0). A check that only warns sends its hint as `additionalContext` with the same call (read in Codex 0.177.4) | yes, with trusted hooks | Work in a linked worktree. The existing merge check still covers stray edits. |
| guided proof answer (DEC-257, SR-472) | `PostToolUse` on synchronous `request_user_input` (verified on Codex 0.173.0) | yes, where the tool is offered | An async reply delivered as a prompt leaves the proof open. |
| owner-only commands | owner-terminal guard (always); marker `IASO_AGENT_SESSION=codex` through `shell_environment_policy.set` in `.codex/config.toml` | yes, unless a foreign `shell_environment_policy` table exists (kept; status says the marker is missing) | `iaso hosts status codex` names the missing marker |

`iaso hosts install codex` and `iaso hosts install hermes` may write the project's own `.venv`
interpreter into the host's configuration, when no `iaso` is on the PATH: run them only in a project
whose code you trust. iaso's own hooks and panel never take a Python from a project.

With Codex, install iaso outside the project (`uv tool install`, or a venv elsewhere). The agent
may write everything in the project, so an iaso in the project's own `.venv`, or one started with
`uv run` there, runs outside the sandbox with code the agent can change. In Codex's sandbox `iaso heavy`
and the heavy commands wait for a job that holds the one-job lock, but do not take it.

Any program in the project can leave a job for the worker in `.iaso/session/<id>/jobs/`. At worst:

| Job | What one made by hand gets done |
|---|---|
| judge, tidy, clash, clarify, question, read | one more model call, on the records, questions and messages iaso reads itself |
| testchange, serves | one more reading; serves can also warn the agent about a commit without cause |
| rewordcheck | one more check of a registered wording; an answer is bound only to the words the judge read |
| issues, in iaso's own repository only | GitHub's open issues are read by an agent that can only read |
| selfdebug, in iaso's own repository only | nothing from a Codex session: the case waits for one in Claude Code. There, a fix for a case nobody had, on a branch; `iaso debug report` starts the same |

A link in `.iaso` that leads out of the project is removed, and said with its old target, where the
host keeps the agent's commands to the project: in Codex, and in Claude Code with its sandbox on.

The Claude status band uses Claude Code's module API (`atom`, `read`, `update`, and
`Register`). Codex uses text and commands for IASO status. A Codex status band
requires a supported UI extension surface and live proof before IASO claims parity.

## Hermes (Hermes Agent 0.23.6) — `iaso hosts install hermes` (SR-056)

Hermes plugins are directories with `plugin.yaml` and an `__init__.py` exposing
`register(ctx)` (hermes_cli/plugins.py). User plugins load from `<HERMES_HOME>/plugins/<name>/` when the profile's `plugins.enabled`
lists them; the gateway that runs every turn (including `hermes -z`) loads no project
`.hermes/plugins` (DEC-713). Hooks: `on_session_start` (return ignored),
`pre_llm_call` (returns `{"context": ...}`, appended to the turn's user message),
`pre_tool_call` (returns `{"action": "block", "message": ...}` to refuse a tool call), `post_tool_call`, `subagent_stop` (`parent_session_id`, `child_session_id`), `on_session_finalize`, `pre_verify` (accepts `{"decision": "block", "reason": ...}` to keep the
agent going, fires when the turn edited code), `transform_llm_output` (a returned string
replaces the reply), `post_llm_call` (`assistant_response`). Hermes runs its own
interpreter, so the plugin calls the iaso CLI (`--format json`) rather than importing iaso.

Each event has its own limit (`EVENT_LIMITS_S` in the plugin, SR-551): 60 s for session start,
prompt, stop and subagent stop (the Claude Code values, SR-310), 10 s for the pre-tool check and
the other events. An event that is cut is never failed open silently: the plugin prints and
returns a line naming the event and the limit. A cut pre-tool check blocks `write_file`, `patch` and `delegate_task`; a `terminal` command is blocked only when the plugin's short write-word pattern (`_WRITEISH`, coarser than iaso's own shell rule) matches it, so plain reads go through. How hard a cut check bites is the check `guard.timeout` (`iaso levels`): the plugin learns the level with each prompt, and until the first one it blocks.

| iaso event | Hermes mechanism | Installed | Fallback |
|---|---|---|---|
| session-start | `on_session_start` only records a pending session; after ancestry filtering, the brief rides on the first `pre_llm_call` | yes | selected root-local context block |
| prompt | `pre_llm_call` (`user_message`): `iaso hook prompt --host hermes --format json`, `agent_context` returned as context (logged `via: hook`) | yes | `iaso turn start` |
| edit | `post_tool_call` for `write_file` and `patch`: `iaso hook post-edit` and `iaso hook edit-check` in the background | yes | stop's `git status` |
| write guard | `pre_tool_call` for `write_file`, `patch`, `terminal` and `delegate_task`: `iaso hook pre-tool --host hermes`, with the Claude names the guard expects (`Write`, `Edit`, `Bash`, `Agent`); a refusal returns `{"action": "block", "message": ...}` before the tool runs, so a write waits while a question waits. Every file of a multi-file `patch` is checked. A check that only warns lets the call through, and `transform_tool_result` puts its hint after the call's result (on a Hermes without that hook: with the next prompt) | yes | owner-terminal guard |
| owner's answer | `post_tool_call` for `clarify`: its questions and `user_response` become an AskUserQuestion payload for `iaso hook question-answer`, logged as the owner's (`via: question-tool`); a cancelled or unanswered question records nothing | yes | `iaso confirm` |
| subagent stop | `subagent_stop` (carries the parent's session id): `iaso hook subagent-stop` | yes | n/a |
| session end | `on_session_finalize` when the session itself ends (`/new`, `/reset`, a gateway session closed): `iaso hook session-end`. Not `on_session_end` (Hermes fires it after every turn) and not a process exit (reason `shutdown`): a Hermes session is resumed later, and an ended mark would make the worker leave its queue | yes | n/a |
| stop | `pre_verify` (edited turns): the stop event, `block` returned once (`attempt == 0`); `transform_llm_output` (other turns): the stop event, never a block | yes | `iaso turn end` |
| stop (owner summary) | `transform_llm_output` appends `owner_lines` to the reply the owner reads; `post_llm_call` checks the reply carries them, else (interrupted turn, empty reply, another plugin's transform won, an older Hermes) reruns the stop event `--unseen`, so no stated record stays marked shown | yes | `iaso status` |
| child agents | sessions with `parent_session_id` are skipped (including startup deferred until after filtering); this does not certify provenance for parentless synthetic or scheduled turns | yes | n/a |
| owner commands | `/iaso` is a Hermes profile skill (`<HERMES_HOME>/skills/iaso/SKILL.md`, written from the same command text Claude Code uses; the plugin registers no command, because a plugin command cannot reach the agent in a one-shot or gateway turn, DEC-714). Hermes expands `/iaso <words>` into an ordinary turn, and `pre_llm_call` hands iaso `/iaso <words>` recovered from that scaffold (`/iaso intent <words>` for the `iaso-intent` skill, likewise `iaso-clarify`) | yes | CLI |
| install location | the plugin is written to `<HERMES_HOME>/plugins/iaso/` with the project root inside it; each callback acts only when `ctx.session_cwd()` (else the process cwd) is inside that root, so one profile serves one iaso project and a second project's install is refused naming the first; an old `.hermes/plugins/iaso` copy iaso generated is removed on install | yes | n/a |
| guard | owner-terminal guard (always); `register(ctx)` sets `IASO_AGENT_SESSION=hermes` in Hermes' environment, which its local terminal tool inherits (not remote terminal backends) | yes | `iaso hosts status hermes` labels the CLI fallback and marker status as runtime-unverified |

Release A support boundary

The tested surface is a project-bound event bridge. The generated plugin binds subprocesses
to the project root written into it and does nothing for a session outside that root or when
the root has no `.iaso` directory; it does not route several projects through one profile. Context selection is root-only and follows Hermes' selected current
target; ancestor/nested files, Cursor rules and other context sources are not universally
preserved, and uninstall does not chase historical block locations. Installation is idempotent,
preserves foreign plugin files and recognized existing context, and conservatively keeps
Claude-named and `AGENTS.override.md` instruction blocks on uninstall because ownership is
shared or unknown.

Runtime activation remains unverified until the owner enables the plugin and observes a
delivered hook prompt. File presence and `iaso` in `plugins.enabled` are prerequisites, not
callback evidence. Delegated children are excluded when Hermes
supplies `parent_session_id`; that metadata is conditional, so desktop, background and cron
provenance are not certified. There is no native status
bar or streaming transport receipt. iaso's skills (`iaso-records`, `iaso-clarify`,
`iaso-intent`, `iaso-debug`) are plugin-owned files under `<HERMES_HOME>/plugins/iaso/skills/`;
the plugin registers them by their bare names and Hermes resolves them only as
`iaso:iaso-records`, `iaso:iaso-clarify` and so on, never in the flat available-skills index.
`/iaso` itself is the profile skill `<HERMES_HOME>/skills/iaso/SKILL.md` (DEC-714);
uninstall removes both.

Owner-run installation

```bash
iaso hosts install hermes --model-setup   # plugin into the profile, iaso in plugins.enabled
# or: iaso hosts install hermes && hermes plugins enable iaso
# Restart the intended Hermes process after enabling.
iaso hosts status hermes
```

These commands are Git Bash syntax on Windows. `HERMES_HOME` selects the profile (default
`~/.hermes`). `hermes plugins enable iaso` and `--model-setup` both add `iaso` to the profile's
`plugins.enabled`; neither proves that the plugin is active. `status` reports the plugin path,
the project it is bound to, and whether `iaso` is in `plugins.enabled`, and intentionally
reports runtime activation as unverified.
The CLI fallback remains in the selected context file and covers `turn start`/`turn end`,
owner words, proposed intent, and unseen-summary limitations.

## The understanding layer's dispatchers and the gate (SR-104, SR-103)

The jobs of the understanding layer (read, judge, clarify; `docs/specs/sp8-intent-by-exception.md`
section 4.4) each need one model call. `understand.dispatch` names the one dispatcher that makes
it; when it fails the job fails and nothing is confirmed (there is no second route).

| Host | Dispatcher | How |
|---|---|---|
| Claude Code | `claude-code` (the default there) | `claude -p` with the kind's agent from `understand/agents/<kind>.md`, no tools, the kind's answer schema (without iaso's own `id` label, which the command refuses), no session kept, none of the owner's settings, from a neutral directory; `understand.model` defaults to `haiku` |
| Hermes | `hermes` (the default there) | one delegated session behind `HermesDelegate`; a CLI one-shot fallback keeps Hermes' memory tool, as no toolless mode exists |
| any | `openrouter` | a direct chat-completions call with the answer schema, using the OpenRouter credential; chosen only by configuration |

The gate that refuses edits while a request's check is open is **Claude Code only**: it is a
`PreToolUse` hook on the edit tools (Edit, Write, NotebookEdit), a shell script that reads one
small state file. Edits made through a shell command are not checked, and the hook says so.
The legacy per-repository install (`gate.sh`) gates only the edit tools, not Bash: a shell
command that changes the work is held back only by the plugin's Python hook (SR-553).
Other hosts get the skill's instruction to run `iaso clarify --wait` first and the visible
card, but no refusal. The end-of-turn summary of the understanding layer (what the owner's words
confirmed, the cards) is written by the same stop hook on every host that has one.
