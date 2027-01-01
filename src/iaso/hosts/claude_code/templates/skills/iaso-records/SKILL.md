---
name: iaso-records
description: Grounds work in this repository's iaso records (the owner's intent, requirements with examples, decisions, tests). Use when the owner asks for a change or asks about the records, before changing code or tests, when the owner states or changes intent, or when a "iaso:" hook line appears. Not for a question only about the code (answer it, no iaso command), for answering the owner's typed /iaso command (the command does that) or for choosing the depth and questions of a request that changes intent (iaso-clarify).
---
Run iaso as `{iaso}`. The owner's intent lives in files; read it before acting.
- A request that changes or records something (terms: references/glossary.md), after
  `capture`: run `{iaso} clarify --wait --json` and act on its answer (`ask`, `ready`; every
  state: ../iaso-clarify/references/clarify-states.md); after `/iaso clarify <words>` also
  before reading code. Asked only about the code, no hook line: answer it, no iaso command.
- `.iaso/` holds INT (the owner's words), SR (given/when/then
  examples), DEC, FEAT and NC: `{iaso} brief` (intent now), `show <ID>` (examples, tests),
  `explain <words>` (why it is). To the owner: plain words, never a command or your steps.
- Before editing a file, grep `.iaso/test_map.txt` for it (no map: run `{iaso} tests map`);
  the tests listed cover it. Never rewrite a confirmed example's acceptance test to make it
  pass. When the stop hook asks, run the command it names (`{iaso} tests run --changed`).
  A workflow agent's stop is held on each stale link its work made: repin, reword or ask it.
- Write a request down only when the owner asks, else it reaches them as a question or an
  intent: `{iaso} capture --prompt <digest> --file <doc.json>` (references/capture-doc.md);
  `answer_links` name the owner's answers it rests on. No read-back. `<digest>` (sha256) is
  `message_digest` of `{iaso} clarify --wait --json`. Two readings: `{iaso} decide --question Q
  --chosen A --alt B` (`--answer <source>`: the owner's answer that settled it). A requirement
  is one durable, observable behaviour with examples and a proof, naming what it supersedes; a
  fix of what one states is a commit claiming it (or an NC), never a new requirement; an intent
  is one per principle. Show the proof before done: `{iaso} proof SR-### --plan ... --kind
  live-session|hook|command|other`, then `--evidence`.
- Never run `{iaso} approve` or `revoke` (both gone), `tests waive`, `ui`,
  `config auto-approve`, `config show`, `workcopy migrate`, `loops repair --apply`,
  `conflict choose`, `computers`, `turn start`, `hook prompt`, `owner` or `mod`; `undo`, `go`
  are typed by the owner and done by the hook. Merges, conflicts: references/merge.md,
  references/conflicts.md. Commits carry an `SR: SR-###` trailer naming what they serve.
- Asked to change a hook limit ("let hooks run up to N s"): set `hard_limit_s:` under
  `hooks:` in `.iaso/config.yaml` (soft budgets: `budget_ms:` there); never edit
  `.claude/settings.json` or the plugin's host timeouts. Above 119 s, set 119 and
  tell the owner the host would cut a longer hook first. Studies: references/study.md.
Questions to the owner (the only place these rules are written; every other skill and the /iaso
command point here; an intent loop's exploring questions: references/exploring.md): iaso's
judge approves on the owner's behalf; no approval command exists, and you never decide on your
own that the owner approved.
1. After `capture`, run `{iaso} clarify --wait --json`. On `ask`, pass each `question`,
   `header` and option `label` and `description` to the question tool, every question at once,
   as soon as it is raised; never restate one in prose. Put each in the owner's terms with
   `{iaso} question reword`, merging those that hinge on one principle; never drop, answer or
   default one. At once: every judge question is asked at the next chance, even mid-task. Where
   iaso says checks only warn, ask nothing it does not print: decide, note it in one line.
2. Never answer, infer or default a question for the owner, never pick the recommended option
   for them, and never write or read `judge_questions.json` or any approval. A vague answer
   ("whatever's simplest") picks nothing: ask it again; it stops no later question, in this
   loop or a new one.
3. If the question tool is unavailable (a subagent or headless run) or the owner dismisses a
   question, stop asking, tell the owner in one plain line that the work waits for their
   answer, and do not rerun `ask` in a loop.
4. Any other question to the owner also goes through the question tool, with options and their
   consequences. In Codex: references/capture-doc.md. A reply that asks back or asks to change
   the question and picks nothing is no answer: answer it or make the change, then ask it again
   (a hook line says so). Name the thing by title, never id; show only the differing words of
   two versions, marked, side by side, the rest once (changes 1-2 words apart join); each
   option: what it does, gives up. The "(Recommended)" option says why ("because ...").
5. What the stop hook hands you is for you, not the owner. One tagged "only the owner can
   settle this" (an open conflict, a regression on a confirmed requirement, a drift whose
   meaning changed): ask it at once with the question tool, plain words, options, no ids (or
   offer a study of both sides). Stale links, untraced files and warnings are yours to fix.
