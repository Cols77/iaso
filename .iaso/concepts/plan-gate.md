---
title: "The plan gate"
summary: "The check a plan passes before any building starts."
explains: {"SR-602": "sha256:5b158a9a6d3dd46690e6689ef3efd162a53a9f924af69d81a5b28542cdf19963"}
---
```mermaid
flowchart LR
    Plan --> Gate{Plan gate}
    Gate -->|passes| Build
    Gate -->|refused| Plan
```

The plan gate refuses a plan whose requirements lack acceptance tests, and a [design presentation](concept:presentation-checks) that fails its plain checks. Passing it lets the build begin.
