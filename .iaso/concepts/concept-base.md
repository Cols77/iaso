---
title: "The concept base"
summary: "The folder of concept notes, with its index and its checks."
explains: {"SR-604": "sha256:8128aa59dd5dad858b4cfe44cb223c01a8a8ff2c9fcad293670caeb7fc0f81fa"}
---
```mermaid
flowchart LR
    Notes --> Index
    Notes --> Check
    Records -->|change| Flag[Out of date]
```

The concept base keeps one [concept note](concept:concept-note) per idea beside the records, in `.iaso/concepts`. An index lists each note in one line. A check names broken links and notes nothing links to. A note whose records change is flagged out of date and no turn is held. The owner reads the notes in the room, and the [presentation checks](concept:presentation-checks) refuse a link to a missing note.
