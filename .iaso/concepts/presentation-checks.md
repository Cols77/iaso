---
title: "The presentation checks"
summary: "Plain code checks a design presentation passes before it is published."
explains: {"SR-602": "sha256:5b158a9a6d3dd46690e6689ef3efd162a53a9f924af69d81a5b28542cdf19963", "SR-603": "sha256:dc798b66e0dadf14ae431a0aa0212e2e80c597094bf8c0b10881f46fe6ca3ce5"}
---
```mermaid
flowchart LR
    Brief --> Checks{Checks}
    Checks -->|all pass| Published
    Checks -->|refused| Brief
```

The checks look at the section order, at least one diagram that parses, concept links that resolve to a note in the [concept base](concept:concept-base), and text cut with an ellipsis. They run at the [plan gate](concept:plan-gate); a refusal names what is missing.
