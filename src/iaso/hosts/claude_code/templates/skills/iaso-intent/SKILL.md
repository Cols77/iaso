---
name: iaso-intent
description: Runs the intent loop the owner opened with /iaso intent <words>, stage by stage: clarify the idea with the question tool until it is clear on its own and against the confirmed records, pass it through one judge gate, update the records and the plan, build and show the proof the owner stated. Use after `intent open --wait` answers, and at every stage until `intent done`. Not for ordinary messages (they open no loop) or for choosing questions outside a loop (iaso-clarify).
---
# iaso-intent

Make the owner's idea an intent that is coherent on its own and with what is confirmed, then
build it and show it working. Three stages, each closed by a gate the next refuses to skip.
Each stage freezes files (`{iaso} intent status` names them): code and tests until the plan
gate passes, the intent's records from then on. Go back only with `{iaso} intent reopen`.
Stage A runs in this session: a blocking question is asked here, with the question tool,
never from a workflow agent. Once stage A has passed and the owner opts in to a workflow,
stages B and C run as its phases: the workflow is iaso's shipped `iaso:intent-build`
(Plan, Build, Prove; args {intent, plan, worktree, session, models}), and the branch lands
through the shipped `iaso:land` (args {branch, worktree, models}), `models` being what
`{iaso} intent status` prints as workflow models, when it does; you write no workflow script.
Each phase ends on its gate command
(`{iaso} intent gate plan`, `{iaso} intent done`) and the next starts only when it exits 0.
A phase's gate agent ends by reporting its gate to the owner's band:
`{iaso} intent progress --task "<phase> gate passed|failed" --done <k> --total <n>` (k
the phase's place among the script's n phases); the band draws only that, the workflow view
keeps the agents.

What you tell the owner is in plain words: never an iaso command, flag or file name (`capture
--prompt`), never your own steps or retries; a word of iaso's (judge, record, loop, repin) is
explained in a few words the first time you use it. A command you give the owner, in a question
or in your last message, is one only their eyes or hands can judge. Give it whole, with its
absolute path (`cd <folder> && ...`), what it shows, why it matters and what they asked for
that it proves; never a bare `python app.py`.

Open: `{iaso} intent open --wait` on the owner's words. It first gives one question, how
strictly iaso checks this loop; recommend an answer from the models you plan to use, with
`--profile <trial|landing|clarify|full, or a recipe of theirs> --why <reason>`, ask it alone
and as printed, then open again. A step their recipe skips is not done, and is reported as
skipped, never as passed.
It drafts the candidates (what will be done, what won't, assumptions labelled) and says which
check it ran; act on that answer as iaso-clarify does (ready, ask, a choice question, couldn't
check, waiting).
In Codex the loop opens only from this thread's request as Codex's own hook recorded it. When
`intent open` says none is recorded, tell the owner what it printed and stop: never record the
message yourself (`{iaso} turn start`) to open the loop.

The owner's band shows the loop's step and the current task: as you go, run
`{iaso} intent progress --task <words> --done N --total M` in the owner's words
(`clarifying` with the questions answered of those to ask, `writing the plan` with the plan
items written of the plan's, `building` with the plan items built; leave `--total` out when
it is not known); while building, add `--left "<item>"` for each plan item not built yet, which
the owner's loop pane names. A refused gate shows on the band by itself, and so does the
build's real state: once evidence is recorded for one of the intent's requirements, or
`{iaso} intent done` refuses, the band's task reads the proofs shown over those required and
the pane names the requirements not shown, whatever words were set last.

Stage A, clarify and integrate, until `{iaso} intent gate clarify` passes:

- Every blocking question goes through Claude Code's question tool (AskUserQuestion),
  invariants first: the principle that settles several gaps is asked once and the
  gaps are derived from it. Explore first, before any record is written, as iaso-records
  says (its references/exploring.md); a labelled assumption is recorded with
  `{iaso} decide --question Q --chosen <it> --alt B --recommend <it>`; what the owner's answer
  settled, with `--answer <source>` too, else the judge never sees that answer.
- The problem comes first: who it is for, the situation, what hurts, what success looks like,
  what is out of scope. `{iaso} intent open` said how, and `{iaso} intent status` says it
  again. The owner is not asked: work all five out from their words and write down what you
  assumed. To ask in one call: ask once, only what their words leave open. Neither: ask all
  five before any detail, one question per question-tool call, even when the request repeats
  an earlier record (ask that after); write down only what the owner said, as the gate names
  a topic left out or filled in by you.
- The project's words: read the titles in `.iaso/concepts/`. A project word of the request that
  has no note there, or is meant otherwise than its note says: ask which meaning holds, and
  right after the answer write or correct `.iaso/concepts/<word>.md` (the format is under
  "Concept notes" in [the design presentation guide](references/design-presentation.md)).
- Then the design sketch before the clarify gate: when the loop has three or more
  requirements, adds a feature, or touches a screen or another host, draw it as [the design
  presentation guide](references/design-presentation.md) says under "Sketch". Else pass the
  gate with `--no-sketch "<why, in one line>"`.
- Check each candidate against every live record, confirmed or still proposed:
  `{iaso} brief --all` lists them, `{iaso} show <ID>` gives the examples it
  touches, `{iaso} inflight` the same intent on another branch, and capture prints "may
  change" and "contradicts" lines. A contradiction, an overlap or an extension is a question
  to the owner, naming the earlier intent or requirement by title and its example, with
  replace, keep both and merge as options, asked before the candidate is written; never a
  silent choice, nor a plain "is this the same?". On the answer that the new one replaces it,
  capture with `"supersedes": ["INT-###"]` in the intent (and in each requirement that
  replaces one); on the answer that both stand, capture a decision with `"decides"` naming
  the earlier record. The clarify gate judges the records itself and refuses while a
  contradicted intent or requirement is neither superseded nor decided.
- When the owner's opening request itself states how they will see it working, that is the
  proof: do not ask for it again. When its last line is exactly `Evaluator: yes`, add
  `--evaluator` without asking; when it is exactly `Evaluator: no`, add nothing and do not
  offer it. Any other wording about the evaluator, or none, is no choice: offer it.
  `--evaluator` refused: ask the question below, once.
- Ask the owner how they will see this working ("how will you see this working?"); that is
  the proof, recorded on each requirement with `{iaso} proof SR-### --plan ... --kind
  live-session|hook|command|other`. A proof that can only be shown once the branch is in main
  (the plugin reloaded from main) is agreed with the owner as post-merge now: add
  `--post-merge`; the merge check does not hold on it and the turn after the landing asks
  for it. The question's first option, marked as the suggestion, is "An independent
  evaluator checks it for me": offer it in every loop, never take it as picked from an
  earlier one. Unless the owner's standing choice is on (they typed `/iaso evaluator
  always`): then do not offer it, add `--evaluator` to every proof as if picked, and run it.
  Otherwise, picked: add `--evaluator` to each `{iaso} proof --plan` of the loop
  (`"evaluator": true` in a capture document's proof). Declined: nothing changes.
- Capture with `{iaso} capture --prompt <digest> --file <doc.json>` (`"mode": "escalated"`
  in the intent for a big one). A record of this loop that an answer changes is corrected in
  place, under `updates`, the intent's own assumptions and problem too: never capture it again
  as a new one. Name in `supersedes` every earlier record a new one replaces, and in
  `answer_links` each answer of the owner a record rests on: the judge sees no other answer,
  and asks them again what they already settled (iaso-records, references/capture-doc.md).
  A part the owner agrees to put off, here or in a later stage, goes under `later` with why:
  it becomes an idea they can come back to. What they rule out for good stays under `wont`.
- Last, the step's study: run `{iaso} study candidates --json` and propose at most
  one study idea, none when nothing valuable stands out, none on a topic in `known` and never
  one in `declined`. Pick from: a key architectural choice being made or built, a gap in the
  owner's understanding (`picture`, `prompts`; a `deeper` line asks for more depth), what they
  need to know to choose well later, an open conflict in `conflicts` laid out on both sides
  choosing nothing, or a feature the work makes easy, labelled a suggestion. Propose the idea
  only, never the study: `{iaso} study propose --title <it> --topic <what it is about>
  --why <one line> --depth md|diagrams|video`, with the depth you recommend (diagrams when it
  is about structure or flow). The band shows it; the owner accepts it at a depth or says not
  now, and chooses, not you.
- Findings for the gate, in a file: open conflicts (high), unanswered blocking questions
  (high), "may change" flags with no decision and no supersedes link (medium), weak edges from
  `{iaso} align` (low). Fix and judge again until only low remain, then `{iaso} intent gate
  clarify --findings <file>`. An important suggestion it prints is asked before you go on, any
  other is listed in your reply and not asked: the step stays passed, and you go back to it
  only when the owner takes the suggestion.

Stage B, update records and plans, only once `{iaso} intent status` shows clarify passed,
until `{iaso} intent gate plan` passes: apply the record updates (`{iaso} relink` moves
each link of a superseded requirement to the new one with a note;
`{iaso} repin --after-tests` pins it once the linked tests pass;
`{iaso} unlink --note` drops the test of a retired example, deleted at build),
run `{iaso} stale` for what the new and reworded requirements leave uncovered, write the plan
(one acceptance test named per example, written at build; the code the proof needs),
review it against the intent,
the requirements and staleness, and fix until only low findings remain or the plan had its two
reviews. At plan authoring and review, use
[the design presentation guide](references/design-presentation.md). Write a brief
showing current behaviour and what would happen if the branch lands. Keep it with the plan.
Run the two-pass read in the same plan review. Before the gate, check the plan step's
optional study with `{iaso} study candidates --json`. Use `{iaso} study propose` if a
separate topic is worth studying. If the reviewed brief itself needs a narrated walkthrough,
reserve this step's study for the linked offer described in the guide.

Verification plan, after clarify passes and before the plan gate: run `{iaso} intent verify
--intent <intent> --show`. It has one line per requirement and per labelled assumption of the
intent (its listed assumptions and the decisions recorded with `{iaso} decide`); write down any
assumption it misses first. For each assumption say, before the owner sees the plan, whether it
depends on the real environment (a terminal UI or drawing on screen, another host such as Codex
or Hermes, another operating system): `verify --line <ID> --env` or `--no-env`; the plan gate
refuses while one is unsaid. `--env` makes it a probe before planning. Run the probe in that
environment itself, in a throwaway: for a terminal, one that draws (a tmux pane read back with
`capture-pane -e`; where tmux is missing or refused, a small script on Python's `pty` module
with the window size set), never output sent to a file. Both are a real terminal: when the
owner asks for one, either answers it, and a refused tool is no question to the owner (never
ask them to change a permission); use the other way. Try what the project draws today too, in a
window of 80 columns by 24 lines, and record everything that looks wrong there, not only the
assumption. Change no source before the plan gate passes; the gate refuses until the result is
recorded (`--probe-summary`, `--probe-output`, `--runs-on
this-machine|cloud-vm|docker|unavailable`). `--show` ends with a question: put exactly that
question to the owner in the question tool, word for word, never one of your own; it is where
they change any check, and there is no other approval. Where it says the plan is too long for
that, give the owner the plan in your reply and word the decision yourself in a short question
(`--show --ask "<question>"`): their yes to it counts for the plan as shown. Make each change they ask for with
`verify --line <ID> --check --by --when`, then `--show` again and put the new plan through the
question tool again: the plan gate passes only on their yes to that question. A requirement
that can only be shown once landed takes `--when "after landing" --reason "<why not before>"`,
and its proof `--post-merge` with that same reason. A probe is
skipped only on the owner's yes: `verify --line <ID> --ask-skip --reason --cost --unchecked`
prints the question to put to the owner. Where iaso prints no question, the owner is not
asked: choose the checks yourself and note the choice in one line.

Pass the revision-bound findings through
`{iaso} intent gate plan --findings <file> --intent <intent> --plan-file <plan>
--preview-file <markdown>`, with the same session and evidence flags as `intent review-plan`.
When the plan passes, IASO publishes the brief and opens it in the browser. Use the guide's
linked-study offer if you reserved the study for a walkthrough. Continue building while the
owner chooses the depth or a clip is rendered.
On return to the loop, open its saved brief to recover the same reviewed example against its
pinned baseline. The link stays available even if the owner declined the walkthrough.

Stage C, build and prove: build the plan, show the proof the owner stated, record it with
`{iaso} proof SR-### --evidence ...`, pick the build step's study as in stage A
(`{iaso} study candidates --json`, then `{iaso} study propose` one idea or none), then
`{iaso} intent done`. It refuses while a proof is missing; `{iaso} intent status` says
which gate is open. When the edit hook reports a link stale, before the turn ends: repin it
after its tests pass, relink it when the code moved, or ask it with the question tool when
the meaning changed.

Proofs the owner picked the evaluator for are not shown by you: run `{iaso} evaluate proof
INT-###` once the build is done (one evaluator exercises the intent through all its
proofs and gives one verdict), the same command again while it says still running, and do
what its line says.
Verified: the proof is confirmed; tell the owner the verdict, that it is
confirmed (never that their acceptance is pending) and where the evidence is in your
final message, ask nothing. Not verified: fix what it names and run it again, asking
nothing; still not verified after that retry: tell the owner in one plain line what was not
shown, and leave the loop open. Could not check, and every proof checked by hand (no
evaluator picked): give the owner a guided check, one script in the repository that makes
what it needs and runs with one command in another terminal (the evaluator's when it left
one, else you write it), record it with `{iaso} proof SR-### --guided SCRIPT --expect TEXT
--failure TEXT`, then ask with `{iaso} proof SR-### --ask`: only their yes releases it.
Never for a proof the evaluator said not verified. The owner says they do not accept a
verdict: `{iaso} proof SR-### --overrule`. Never record a verdict by hand. A post-merge
proof with the evaluator picked is checked the same way the turn after the landing.

Studies: write none before the owner accepts its idea. When iaso tells you an idea was
accepted or a rewrite asked (the prompt's line, or `accepted` in the candidates), first run
`{iaso} study gather <slug> --json`: the records on its topic, their examples and test states.
For a study attached to a reviewed design, the gathered set also includes the plan and
its pinned historical sources. Write from that set only, at that depth, in plain words: no
diagram at `md`, diagrams where they help at `diagrams`, and at `video` diagrams and clips by
the iaso-study-video skill; a topic no record covers: say so. Then `{iaso} study add <slug>
--records <the IDs you drew on> --file <body.md>`; the band announces it and the owner
reads it in the room when they choose. Never open the room, and never take 'I know this' or
'Go deeper' as an answer: they correct the picture only.

A loop the owner no longer wants (a probe, an idea given up) goes on their word only:
`{iaso} intent drop --digest <id>` (or `--from-session`, `--intent`) removes every copy, so no
new session reopens it, and lets go the session it held. When the loop was started on an
idea, it prints one question, whether the idea goes back on the list: ask it at once.

A session that opens with iaso's own brief on an idea takes the loop over as the brief says,
in place of `intent open`. The owner agreed to start it and nothing more: an idea an agent
wrote is never their words, so explore it with them as any request.

The loop's gates approve nothing. Speak in the owner's terms; paste nothing capture prints.

Questions to the owner: follow iaso-records.
