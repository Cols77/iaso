---
title: "The coverage judge"
summary: "The model that compares what the owner said with what was written down, and names what is missing."
explains: {"SR-634": "sha256:d7e02c547bbe6214946956c92f48faf5e54a8826fe2ad20f7a973a91119a9ed9"}
relations: {"is part of": ["intent-loop"], "uses": ["shared-vocabulary"]}
---
```mermaid
flowchart LR
    Words[Owner's words and answers] --> Judge{Coverage judge}
    Records[What was written down] --> Judge
    Judge -->|gap| Question[Question to the owner]
    Judge -->|none| Pass
```

It runs at the end of the clarify stage of the [intent loop](concept:intent-loop). After this change it also reads the problem answers, the [design sketch](concept:design-sketch) and the [shared vocabulary](concept:shared-vocabulary).
