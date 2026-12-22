---
title: "The design sketch"
summary: "The first picture of a design, shown before the plan so the owner can correct it."
explains: {"SR-631": "sha256:7032333b72453f328b15ce463cfcdf95e0c43deaedc587f01e433382cc9694a6", "SR-632": "sha256:95b738b00e7b0e657ee474b13317d184f5d0687989cb642a7f27cc4fb6a5bc0a"}
names: ["sketch"]
relations: {"is part of": ["intent-loop"], "uses": ["shared-vocabulary"]}
---
```mermaid
flowchart LR
    Problem --> Sketch{Does it match?}
    Sketch -->|matches| Plan
    Sketch -->|corrected or rejected| Redraw --> Sketch
```

The sketch belongs to the clarify stage of the [intent loop](concept:intent-loop). It is the first stage of the one design page that later shows the plan and the delivered result.
