# Presenting the reviewed design

Start with the returning owner's question. Put the goal, a recognizable input, the old and
proposed outcomes, the reason for the choice and its cost or boundary in the opening. Hold the
input steady across both designs. For a refactor, follow the next maintainer's task and name
which responsibility moves. For a new feature, show the previous workflow or the evidence
that the task had no supported route. A small wording change may need only three sentences.

Distinguish observed runtime behaviour, expected behaviour in a record, the reviewed plan,
branch evidence and landing evidence. Name the evidence next to the claim. If a record
disagrees with the running baseline, show both. The loop captures the checkout's committed
HEAD at open. Observe or inspect that snapshot, and supply each repository-relative source
with `--baseline-source`. For a legacy loop, supply `--baseline` only when you can explain
how the historical commit was established. Report uncertainty where evidence is missing.

Favour diagrams over text: the owner already reads a lot of text from coding agents. Draw
architecture and block diagrams for structure, matched diagrams for a boundary and paired
stills for a visible change. Before writing, answer three questions for yourself: which
components must appear for the change to be understood; which other intents the change
touches; and what level of detail the change itself is at. Stay at that level: never
show code for a component change, never the whole product for a single rule. Offer the owner a
narrated trace only when the outcome depends on order, overlap, a retry or a handoff; a single
rule with no order or timing gets no video. Use the same
actors and positions across both routes. Keep a self-paced comparison in the text and label
mock-ups. For audio, write short, speakable clauses and time each visible change, spoken cue
and caption together. The reader can replay or mute the clip. Include the meaningful visual
events in the transcript.

## Fixed structure

A design presentation uses these `##` sections in this order. Skip a section with nothing to
say: do not write it empty. There is no length cap. Text only introduces a diagram or adds
what cannot be drawn. Keep the abstraction level of the change itself; use video only when
order or timing matters.

1. `## Which loop`: the loop, its intent and its stage.
2. `## Change at a glance`: one mermaid block diagram of today beside the diagram after
   landing, the changed blocks marked with the classes of "Diagram colours" below, and the
   reason for the change.
3. `## Where it sits`: the components it touches and the other intents it touches.
4. `## Changed part: <name>`, repeated once per changed part: a before and after diagram,
   what changes and why.
5. `## Cost and limits`: what each change costs. Always there; no cost is said as such.
6. `## Status`: a timeline, whether the review passed, the evidence and what comes next.

There is no "concepts used" section: concepts are linked inline (see "Concept notes").

## Concept notes

Each project concept is a link in the sentence where it first appears, in the presentation or
in a note, the way an encyclopedia links a term. Write it `[the words](concept:<slug>)`,
with a lowercase slug of letters, digits and hyphens. Never list concepts at the end. The
note lives at `.iaso/concepts/<slug>.md`: a frontmatter block with `title`, `summary` (the
term's one agreed meaning, in one line), `explains` (the record IDs it comes from), `names`
(a list of what else the project calls it) and `relations` (`is part of`, `uses` or
`replaces`, each with a list of note slugs), leaving out the last two when there is none;
then one mermaid diagram and the text that adds what it cannot show. No two notes share a
name. The room opens the note when the owner clicks the link.

## Sketch, before the clarify gate

The sketch is the first stage of the loop's one design page. It uses the sections above, with
the options you weighed under the part they change, and suggests how each thing it promises
will be checked; the owner agrees the checks once, in the verification plan. Write it in the
project's own words and the owner's: no record number, and a word of iaso's only where it is
explained. So "Which loop" names this work by what the owner asked for and says where it
stands ("drawn, nothing built yet"), "Where it sits" which other parts of the project change,
and "Status" that the owner says next whether this is what they mean; none of them speaks of
intents, records, requirements, a judge, gates or stages. Your questions about the sketch keep
to the same words. Add a short clip only where a complex idea is clearer moving.

Say in one line why this loop gets a sketch, then run
`{iaso} intent sketch --intent <intent> --file <markdown> --reason "<that line>"`. It opens the
page the first time only, and prints the question to ask: ask it through the question tool in
those exact words, the parts most likely to be wrong as options.

- iaso prints no question: the owner is not asked. Hold the sketch against their words
  yourself, note what you decided in one line, and go on.
- It matches: run the clarify gate.
- A correction: change the sketch and run the command again; the new one is asked again.
- The wrong design: ask why through the question tool, then draw another from the reasons.
- The owner asks to skip it: `--no-sketch "<why>"` at the gate prints a question for the
  question tool; their yes passes the gate. They ask for one on a small loop: draw it.

The owner can comment on a section or a diagram of the page. The comment reaches you before
your next step, in their words. Revise the design on it, and ask any choice it raises through
the question tool, never on the page.

## What changed since the last stage

The plan and the delivery update the same page. From the plan on, add
`## What changed since the last stage`: what differs from what the owner last saw, and why.

## Writing and review

The loop agent writes the presentation. Before it is published it starts the
`concept-note-writer` subagent once per missing note, all in parallel, then the
`design-brief-reviewer` subagent for an independent two-pass read. Plain code checks at
`intent sketch` and `intent gate plan` refuse a presentation whose sections are out of order or
missing, with no mermaid diagram that parses, with a concept link that has no note, or with
text cut by an ellipsis; the refusal names what is missing.

Diagram colours: the room draws diagrams on a dark page with light text. Mark changed
boxes with these classes only, each with its text colour, so a highlight never hides its
label:

```
classDef new fill:#1f3d2b,stroke:#4ade80,stroke-width:2px,color:#ede7df
classDef changed fill:#3d2e0f,stroke:#c9a227,stroke-width:2px,color:#ede7df
classDef removed fill:#3a1d1d,stroke:#f87171,stroke-dasharray:4 3,color:#ede7df
```

## Plan review

The reviewer's two passes; its own instructions hold them, so never write them into its task:

1. Read the brief alone first, before opening the plan or evidence. Write down the goal,
   old decision, new decision, constraint, cost, result for one changed input, current status
   and next boundary. Cite the phrase or frame behind each answer. Mark gaps as unknown.
2. Compare those answers against the plan, pinned sources and examples. A wrong baseline,
   unsupported delivery claim, ambiguous owner choice or wrong causal trace needs correction
   before passing. Use the existing severity policy and identify the location, likely
   misreading, evidence and smallest correction. Keep the exercise inside review.

Every project term needs its note and its link before the first review, so write the notes
first. Then run
`{iaso} intent review-plan --intent <intent> --plan-file <plan> --preview-file <markdown>`
with the same session and baseline flags as the gate. The result contains the exact inputs,
their revision and three more things:

- `first`: links and notes that are wrong, and examples the plan names no test for. Settle all
  of them and run it again; until then there is no review.
- `terms`: words that look like the project's own, with neither a note nor a link. Link each
  one, or leave it when any reader knows it. Settle these too before you start the reviewer.
- `review` and `answer`: what the reviewer is given and where it saves what it found. Start
  `design-brief-reviewer` with one line, `Review the plan of <intent> in <work copy>`, and
  nothing else: it asks iaso for the brief, the plan and their revision itself.

After each review, before you change anything, pass its answer to `{iaso} intent gate plan
--findings <answer>` as it is. When the gate refuses, fix every finding in one go, run `{iaso}
intent review-plan` and start the reviewer again with the same line: it gets the earlier
findings and what changed, and reads only those. A plan gets two reviews at most. After the
second one iaso prepares no third: change nothing and go to the gate, which passes with what is
still open. That list is yours to settle while you build, and `{iaso} intent status` shows it
again. If the plan or a requirement's wording has to change after that, start no reviewer: the
same `{iaso} intent review-plan` checks the changed lines in seconds and names the next step.
What it isn't sure of goes on the list; a line against the owner's own words you change, or you
put the reviewed plan back with `{iaso} intent review-plan --intent <intent> --put-back`. Then
you build the reviewed plan, and the list names the lines of your version to leave out. Only a
reviewer's finding that quotes the owner, or a requirement added or dropped, brings another
review. A reviewer that could not save its answer returns it: save it unchanged and run the
command above with `--findings <that file>`. Keep a brief even when no study is offered.

## Optional study and delivery

In the owning loop, offer a walkthrough with
`{iaso} study propose --for-preview <slug> --title … --why … --depth video`.
Existing pending owner questions keep their place. Render only after the
owner chooses video, using the study-video skill. For this linked study, `study gather` adds
the exact reviewed design, archived plan and validated historical Git sources to the records.
Use that set. This extension applies only to studies attached to a reviewed design.

For delivery, return to the opening input. State the actual result, each material deviation and
any future work. After committing the implementation use `{iaso} intent delivery --intent
<intent> --revision <full revision> --file <comparison> --source <committed path>`, repeating
`--source` for consequential implementation evidence. It turns the draft into the one design
the project keeps. Commit that design and its delivery record with the change; drafts never
are. The room reads proof and landing evidence when the owner reopens it.
