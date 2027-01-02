---
name: iaso-debug
description: Runs iaso's debug workflow. Use when the owner types /iaso debug, when a "iaso:" line says a debug case is open, or when `iaso debug` lists cases, a defect report or an owner question. Not for ordinary stale-link questions that `iaso explain` answers.
---
# iaso-debug

iaso opens a debug case the moment one of its own steps fails (a hook error, a refused
repin, a job that failed three times). This skill and `iaso debug` are the whole workflow;
nothing else is needed.

0. Cases given as text (a "iaso:" line listing open debug cases) run through iaso's shipped
   workflow `iaso:debug-cases`, with args {cases: [{id, kind, target, detail}], worktree}.
   It collects a case's facts at the Haiku-like level, then fixes and checks it at the
   Sonnet-like level, three rounds at most, and goes a level up only on the owner's pick;
   `models` in its args sets the model of a level (haiku, sonnet, opus, fable). Its
   result lists resolved, open and questions. You write no workflow script.
1. A fault the owner tells you about in iaso is filed in their words with
   `iaso debug report --owner <their words>`; a fault you found yourself, without `--owner`.
   Run `iaso debug`: it lists the cases and counts them open and resolved in seconds,
   running nothing. `iaso debug run` reruns each open case once and says which are resolved,
   open, or landed, not proven (the fix is in main, not yet seen working where it failed).
   A case that came back is reopened with its history; a known issue is matched by its
   symptom.
2. In iaso's own repository a case is worked on in the background, in a worktree and a branch
   of its own (`debug/<case>`), never in the main checkout; `iaso debug fix [<id>]` runs it
   now. It is first tried on today's main, then diagnosed: a case that cannot be fixed there
   gets its real next step and no fixer runs. The evidence stage runs at the Haiku-like level,
   the cause, test and fix stages at the Sonnet-like level, for at most three rounds; a usage,
   machine or time limit is waited for and not counted. After that only the owner's pick of a
   larger model goes on.
   `iaso debug next` lists every unfinished case with its next step, who acts and since when.
   The session the owner named coordinator (they type `/iaso coordinator`) gets that list at
   each turn and moves each step on: `iaso debug land <case>` puts a reviewed fix into main
   without asking the owner when every check is green and no requirement changed, else it says
   what holds it. Clear that yourself (a missing full test run: run it, never ask for a
   waiver), then run it again. It lands no other branch: an intent branch lands as before.
   `iaso debug backlog` tries every older case once on today's main and only lists its new
   state and why; show the owner that list, and on their word run it with `--apply`.
3. A case with a report: read it to the owner in their terms (what failed, what is missing).
   In another project no fix runs. When the owner's own settings on that machine name iaso's
   checkout (`iaso_source` under `understand:` in the `config.yaml` of iaso's home folder), a
   failure of iaso's own goes there by itself; with `post_defects: true` there and `gh`
   installed, it is filed once as an issue. Either way it carries only iaso's own error and
   version. A report in someone's words never leaves: read it to the owner.
4. A fix the judge reads as changing a requirement's meaning is not committed. It reaches the
   owner as one question through the question tool, with options and what each one does;
   pass their answer on and rerun `iaso debug run`. Ask the owner nothing any other way.
5. `iaso debug done <id>...` closes a case you settled by hand, or a landed one once you
   retried what failed and it worked. You confirm no record. A "reload plugins" line, or
   `done` refused with exit 1, means this session runs another build than main's: tell
   the owner in one line the fix that line names; the case stays landed, not proven.
   A stale or duplicate case closes with `iaso debug done <id>... --reason <words>`: it is
   listed closed with that reason, never counted as proven, and reopens if seen again.
6. When the owner launches iaso's own fixes from a session they attend (`iaso debug fix`,
   `iaso evaluate` with fix rounds), offer the independent proof evaluator once with the
   question tool, with the run's other choices. Yes: pass `--proof-evaluator`; a fix it does
   not verify is not merged and ends as a report. Ask nothing during the run.

Questions to the owner: follow iaso-records.
