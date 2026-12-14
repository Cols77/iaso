## Which loop

Loop of INT-172, "Design presentations are visual, complete and linked to concept notes". Status: at the [plan gate](concept:plan-gate), clarify passed, nothing built.

## Change at a glance

Today a design brief is free prose that the loop agent writes under a short guide, with few diagrams and titles cut with "...". After landing it has a fixed shape, diagrams carry the explanation and every project concept is a link, in the sentence where it first appears, to a short [concept note](concept:concept-note).

```mermaid
flowchart LR
    subgraph Today
      A1[Loop agent] --> B1[Free-form brief, mostly text]
      B1 --> C1[Plan gate publishes it]
    end
    subgraph After landing
      A2[Loop agent] --> B2[Fixed-section brief, diagrams first]
      B2 --> K2[Plain checks]:::new
      K2 --> C2[Plan gate publishes it]
      B2 -. inline links .-> N2[Concept notes]:::new
    end
    classDef new fill:#1f3d2b,stroke:#4ade80,stroke-width:2px,color:#ede7df
```

Why: the owner runs several loops at once, is overloaded by text, and cannot tell which design is shown.

## Where it sits

```mermaid
flowchart LR
    Guide[Presentation guide] --> Gate[Plan gate]
    Gate --> Room[Browser room]
    Concepts[Concept base]:::new -- notes open here --> Room
    Bench[Benchmark runs] -. switched off .-> Gate
    classDef new fill:#1f3d2b,stroke:#4ade80,stroke-width:2px,color:#ede7df
```

```mermaid
flowchart LR
    Concepts[Concept base]:::new --> Obsidian[Obsidian view]
    Concepts --> Know[What the owner knows]
    Capture[Capture titles] --> Records[Records]
    classDef new fill:#1f3d2b,stroke:#4ade80,stroke-width:2px,color:#ede7df
```

Other intents touched: the Obsidian view (SR-205), studies (SR-293), the owner's understanding picture (SR-292) and the docked pane (SR-410).

## Changed part: the presentation structure and its checks (SR-602)

```mermaid
flowchart LR
    subgraph Before
      B1[Guide asks for an opening, publishes any text]
    end
    subgraph After
      A1[Guide fixes six sections] --> A2[Checks: sections, diagram parses, links open, no cut text]:::new --> A3[Publish or refuse naming the gap]
    end
    classDef new fill:#1f3d2b,stroke:#4ade80,stroke-width:2px,color:#ede7df
```

The [presentation checks](concept:presentation-checks) are plain code at the plan gate. The refusal names the missing section or broken link, so the agent fixes it before the owner sees anything. A section with nothing to say is left out (DEC-892): small changes and benchmark runs show only the sections they have, in the fixed order. Two shipped subagents already exist and are reused, not duplicated: concept-note-writer writes missing notes, design-brief-reviewer reads the brief alone and then against the plan.

## Changed part: concept notes and the base (SR-603, SR-604)

```mermaid
flowchart LR
    Brief[Brief] -->|link| Note[Note: diagram first]
    Note --> Rec[Records it explains]
    Rec -. reworded .-> Stale[Note flagged out of date]
    Note --> Index[Index, one line each]
```

The notes form the [concept base](concept:concept-base): a folder beside the records with an index, a check for broken links and orphan notes, and an out-of-date flag. A link in the browser room is a highlighted link that opens the note in the room (it was dead text before: the room did not render `concept:` links and no notes existed). A missing note is written at once by the concept-note-writer subagent (Sonnet). A stale note never holds a turn (DEC-889). Notes also appear in the generated Obsidian view, not only in the browser room (DEC-893).

## Changed part: no cut text (SR-605, SR-606)

```mermaid
flowchart LR
    Title[Long title] --> Capture{Over limit?}
    Capture -- yes --> Ask[Refused: give a shorter complete title]
    Capture -- no --> Store[Stored whole]
    Store --> Pane[Pane wraps it]
```

About 459 existing titles end in an ellipsis; Sonnet rewrites each from its statement, the judge confirms.

## Changed part: benchmark switch (SR-607)

A benchmark run publishes no brief and writes no note. The signal is the existing evaluator sandbox flag, to be confirmed while building.

## Cost and limits

Each plan gate now runs the checks and may write notes (Sonnet calls). Diagrams cannot be proved to teach well by code: only that they parse; the owner's reading is the proof. The title limit and the note folder layout are assumptions settled in this plan.

## Status

```mermaid
timeline
    clarify passed : records written
    plan : acceptance tests fail now, plan under review
    build : next
```

Evidence: acceptance tests in tests/understand/test_design_visuals.py, tests/capture/test_no_cut_title.py and tests/plugin/mod/titlewrap.test.tsx fail now because the feature is missing. Next: review, then build P1 to P6.
