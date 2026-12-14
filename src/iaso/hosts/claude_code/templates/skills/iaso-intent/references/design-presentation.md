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

Pick the lowest depth that teaches the example. Use prose or a table for a short rule,
matched diagrams for a boundary and paired stills for a visible change. Offer the owner a
narrated trace when the outcome depends on order, overlap, a retry or a handoff. Use the same
actors and positions across both routes. Keep a self-paced comparison in the text and label
mock-ups. For audio, write short, speakable clauses and time each visible change, spoken cue
and caption together. The reader can replay or mute the clip. Include the meaningful visual
events in the transcript.

Diagram colours: the room draws diagrams on a dark page with light text. Mark changed
boxes with these classes only, each with its text colour, so a highlight never hides its
label:

```
classDef new fill:#1f3d2b,stroke:#4ade80,stroke-width:2px,color:#ede7df
classDef changed fill:#3d2e0f,stroke:#c9a227,stroke-width:2px,color:#ede7df
classDef removed fill:#3a1d1d,stroke:#f87171,stroke-dasharray:4 3,color:#ede7df
```

## Plan review

1. Read the brief alone first, before opening the plan or evidence. Write down the goal,
   old decision, new decision, constraint, cost, result for one changed input, current status
   and next boundary. Cite the phrase or frame behind each answer. Mark gaps as unknown.
2. Compare those answers against the plan, pinned sources and examples. A wrong baseline,
   unsupported delivery claim, ambiguous owner choice or wrong causal trace needs correction
   before passing. Use the existing severity policy and identify the location, likely
   misreading, evidence and smallest correction. Keep the exercise inside review.

Use `{iaso} intent review-plan --intent <intent> --plan-file <plan> --preview-file <markdown>`
with the same session and baseline flags as the gate. The result contains the exact inputs
and their revision. Write findings as `{"revision":"…","findings":[…]}` using that version.
Pass to `intent gate plan` only after reviewing it. If the inputs change, review the new
revision. Keep a brief even when no study is offered.

## Optional study and delivery

In the owning loop, offer a walkthrough with
`{iaso} study propose --for-preview <slug> --title … --why … --depth video`.
Existing pending owner questions keep their place. Render only after the
owner chooses video, using the study-video skill. For this linked study, `study gather` adds
the exact reviewed design, archived plan and validated historical Git sources to the records.
Use that set. This extension applies only to studies attached to a reviewed design.

For delivery, return to the opening input. State the actual result, each material deviation
and any future work. After committing the implementation use `{iaso} intent delivery --intent
<intent> --revision <full revision> --file <comparison> --source <committed path>`, repeating
`--source` for consequential implementation evidence. Commit the delivery record and reviewed
brief with the change. The room reads proof and landing evidence when the owner reopens it.
