---
title: "The shared vocabulary"
summary: "The project's words, each with one meaning the owner and the AI agreed on."
explains: {"SR-636": "sha256:2658d8a3ac827ce31a3252cfcd700078d74e2e73bd3482a34206eb92c6edb1d2", "SR-637": "sha256:91bf5863e1876ca6e1b77ae36ea36eb2596d9dc56ade17de8f62e9d16bcbabee"}
names: ["ontology", "vocabulary"]
relations: {"is part of": ["intent-loop"], "uses": ["concept-note"]}
---
```mermaid
flowchart LR
    Word[New or unclear word] --> Ask[Owner picks the meaning]
    Ask --> Note
    Note -->|is part of, uses, replaces| Other[Other notes]
```

Each word is kept in a [concept note](concept:concept-note), and the notes together form the [concept base](concept:concept-base). A design links each project word it uses to its note.
