---
title: "Design preview: iaso's settings open as a pane beside the chat, from the band,..."
topic: "Design preview: iaso's settings open as a pane beside the chat, from the band,..."
loop: "a39c2b441fcc40207c92ea0b"
step: "plan"
depth: "md"
design_preview: "yes"
presentation: {"intent": "INT-162", "baseline": "9ba2d6e3f1fac86289e446cfdf8b4d91a70323ba", "sources": [{"path": "src/iaso/understand/modelmenu.py", "object": "78ffe5c31986096aa317e71346cd511c698476ce"}, {"path": "src/iaso/selfdebug.py", "object": "e6eb7b936a6542b75d20e7bbc38695bf4da13877"}, {"path": "src/iaso/evaluate/loop.py", "object": "673e2bd2d7b76384b31a27bc6e61b8005f5bca2c"}, {"path": "src/iaso/understand/dispatch/providers.py", "object": "852cc548c5a67af4746f98908e22bbe2ad9978e2"}, {"path": "src/iaso/capture/evaluatorpref.py", "object": "cb2591ce4ae11b281af00b1042537a734a948928"}, {"path": "src/iaso/mod/cli.py", "object": "d07f3071f7d43136a3efab62801fb8da46b0c992"}, {"path": "plugin/hooks/iaso.ts", "object": "7f33461950e2c7d4adf5aaffd01b47d40261f7fe"}], "plan": "# Plan INT-162: the settings pane\n\nTests first: tests/mod/test_settings_pane.py, one test per example, each marked with its requirement.\n\n- P1 (SR-543): Settings pane opens from the band, stays beside the chat, with tabs models, self-fix, default agent, evaluator mode; changes saved in the owner's own settings and take effect.\n  Code: new src/iaso/settingspane.py (read, save), `iaso mod settings` in src/iaso/mod/cli.py, the band's pane in plugin/hooks/iaso.ts.\n- P2 (SR-544): Models tab is the INT-150 model menu in the pane, saving as the typed models command does.\n  Code: settingspane.read lists modelmenu.menu rows; save calls modelmenu.save.\n- P3 (SR-545): Self-fix tab sets wait, stay or up for failed rounds, saved in the owner's settings, used as the unattended pre-pick.\n  Code: understand.self_fix in the owner's config.yaml; selfdebug.fix reads it when an unattended run (benchmark given) names no \"next\".\n- P4 (SR-548): Default agent tab sets one default per coding agent, inherited by that agent's sessions; evaluator mode tab sets the evaluator mode.\n  Code: understand.agents.<agent> read by providers.resolve before the dispatch setting (SR-462), with a once-said line when the agent has none; the evaluator mode is written as the owner's standing choice evaluatorpref reads.\n- P5 (SR-547): Typed /iaso models and the pane read and write the same settings.\n  Code: both go through modelmenu.save / modelmenu.pick.", "previous": "", "revision": "3ffe2d98a379a231869c1ea98757e1fd8dc440ea8380956ea2762967c9717f9a"}
records: [{"id": "INT-162", "title": "iaso's settings open as a pane beside the chat, from the band,...", "hash": "sha256:6ddb790bac9d8e49cc1677ed7a9304b9d0c00779da3b6a858c9681f8768aaa40"}, {"id": "SR-543", "title": "iaso's settings open as a pane beside the chat from the band", "hash": "sha256:459f71fba97f893e8d5cdacec7095d8d0cba6663276d822f8184a8718863d378"}, {"id": "SR-544", "title": "The models tab is the model menu in the pane", "hash": "sha256:8b0ddc95ad92d7b8a3397ddd474af832d63d04c5df0c507e66390d7c1463f426"}, {"id": "SR-545", "title": "The self-fix tab sets what a failed round does", "hash": "sha256:441be6697bf136a198ec6f8dcf0ae73d66e5f872ce2261a4c2b116df16a8b040"}, {"id": "SR-547", "title": "The typed models command and the pane share the same settings", "hash": "sha256:a5a69ee91ac66f4d75ab226bd13ea6b7ec59b9991487d3af7c19de39ed197f1a"}, {"id": "SR-548", "title": "The default agent tab sets a default per coding agent, inherited...", "hash": "sha256:f1df930688165f4b57cd7bc7cfd6ef5a35665eedcc9541ddec8890d285a6009d"}, {"id": "DEC-800", "title": "Does SR-543 change SR-481?", "hash": "sha256:fc723a58b733f17b2c3440496f296b307e4f17706cfcc6cacbd0024f567747d0"}, {"id": "DEC-801", "title": "Does SR-544 change SR-481?", "hash": "sha256:52e255cc193c74ae4100160f813ca28cd30edc445b7f3d68a7f5350823017c35"}, {"id": "DEC-802", "title": "Does SR-547 change SR-481?", "hash": "sha256:2ab570b837a533ab9badf836cc9a4ab5f680822a6ace0fbd4f131a8943631b56"}, {"id": "DEC-803", "title": "Does SR-545 change SR-514?", "hash": "sha256:a540565d9dc67528b83fad7eb6a6c76664574f01eb12ea86ffd558c5cc599d5f"}, {"id": "DEC-804", "title": "Does SR-548 conflict with SR-462 or SR-463?", "hash": "sha256:4940353cfe698d36c53bf488a457fa9bc7ead91f498e3d47470d35110433ca59"}, {"id": "DEC-805", "title": "Does the pane's default agent contradict SR-462?", "hash": "sha256:cbcd76faae709cd3fd854ee5de038d9f2ed3537c433af64bd7df59e6a257c41e"}]
status: "opened"
---

# Design brief INT-162: iaso's settings in a pane beside the chat

Baseline: commit 9ba2d6e3f (the checkout's HEAD when the loop opened).

## The question

Can the owner change iaso's model, self-fix, default-agent and evaluator settings from the band in Claude Code, without typing, and see the change take effect?

## Today (observed at the baseline, by reading the code)

- Models: `iaso models menu --json` lists each part with its current model, offered models (recommended first, with a reason, free marked) and models not offered with the reason; `iaso models set <part> <provider>:<model>` saves the pick under `understand.parts.<part>` in the owner's `$IASO_HOME/config.yaml` (src/iaso/understand/modelmenu.py). Only typed.
- Self-fix: a failed fix round waits for the owner's pick (SR-514). An unattended run avoids the wait only if its caller passes `next` up or stay (`--next-model`, a benchmark's settings); with none, the run ends waiting (src/iaso/selfdebug.py, src/iaso/evaluate/loop.py). The owner's settings hold no such choice.
- Default agent: the provider a job runs on comes from `understand.roles.<role>`, then `understand.dispatch`, then the project's setting, then the one installed or the running agent (src/iaso/understand/dispatch/providers.py, SR-462). There is one setting for all agents, none per coding agent.
- Evaluator mode: the owner types `/iaso evaluator always|ask` or runs `iaso config evaluator ...`; it is a logged owner event that `evaluatorpref.always` reads (src/iaso/capture/evaluatorpref.py, SR-434).
- The band (plugin/hooks/iaso.ts) already has panes (known problems, loops) fed by `iaso mod <action>` (src/iaso/mod/cli.py). It has no settings pane.

## Proposed (when the branch lands; expected, not yet observed)

One input, held steady: the owner wants fixer runs to use Codex and unattended failed rounds to stay on their model.

- Before: type `/iaso models set fixer codex:gpt-6.2-astra`; set `--next-model stay` on every unattended run; edit `config.yaml` by hand for the agent default; type `/iaso evaluator always`.
- After: open the settings pane from the band; it stays beside the chat. The models tab picks the fixer's model; the self-fix tab sets stay; the default agent tab sets Codex's default; the evaluator mode tab sets always. Each change is saved in the owner's own settings on this machine, never the project's committed settings, and the pane shows the new value at once.

Decisions and boundaries:
- The new engine, `iaso.settingspane` (`read`, `save`), reuses INT-150's menu and saving; the typed `/iaso models` and the pane read and write the same settings (SR-547), so a pick in one shows in the other.
- Self-fix: `understand.self_fix` (wait, stay or up) is only the pre-pick of an unattended run; a run's own `next` wins; attended work still waits for the owner's pick (SR-514 unchanged).
- Default agent: `understand.agents.<agent>` names the provider a session of that coding agent inherits; an agent with none falls back to today's settings order and says so once (SR-548, SR-462). SR-546 is superseded by SR-548.
- Evaluator mode: written as the owner's standing choice that evaluatorpref reads, so the next evaluator run follows it.
- Cost: a new settings engine, one new `iaso mod` action, a new pane in the band's plugin code; Codex keeps the typed command only (INT-162 assumption).

## Evidence

- Acceptance tests in tests/mod/test_settings_pane.py written and failing for the missing module `iaso.settingspane`; branch evidence arrives with the build.
- The band opening the pane and the pane staying beside the chat are live-session proofs, checked after landing.

Written from: INT-162 iaso's settings open as a pane beside the chat, from the band,..., SR-543 iaso's settings open as a pane beside the chat from the band, SR-544 The models tab is the model menu in the pane, SR-545 The self-fix tab sets what a failed round does, SR-547 The typed models command and the pane share the same settings, SR-548 The default agent tab sets a default per coding agent, inherited..., DEC-800 Does SR-543 change SR-481?, DEC-801 Does SR-544 change SR-481?, DEC-802 Does SR-547 change SR-481?, DEC-803 Does SR-545 change SR-514?, DEC-804 Does SR-548 conflict with SR-462 or SR-463?, DEC-805 Does the pane's default agent contradict SR-462?
