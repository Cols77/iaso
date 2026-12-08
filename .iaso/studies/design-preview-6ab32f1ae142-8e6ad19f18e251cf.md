---
title: "Design preview: Preview the proposed product design when an intent loop finishes design"
topic: "Design preview: Preview the proposed product design when an intent loop finishes design"
loop: "6ab32f1ae142"
step: "plan"
depth: "video"
design_preview: "yes"
records: [{"id": "INT-152", "title": "Preview the proposed product design when an intent loop finishes design", "hash": "sha256:b11daf37a1ce439cc7f0445682cf21de8a92983436f0ce7b500af0c2c0e23995"}, {"id": "SR-491", "title": "An intent loop creates a study of its reviewed design", "hash": "sha256:f4b0bf755c4aed48ed5c24475bb9d4f1b179a3ebd2977fd224f9a64adb0237d4"}, {"id": "SR-492", "title": "The browser opens automatically on a new design preview", "hash": "sha256:bf0fca785add999664056c79b1ff907a1ce07dca7a3b0aed97d63aa00346b1ef"}, {"id": "SR-493", "title": "A design preview uses diagrams and Manim where they explain the change", "hash": "sha256:07b3f8a5329d05c8bce94690199f8130c57901b1ad015c1a0f06ce2f7f7401b5"}]
clips: {"when-the-preview-opens": {"state": "ready", "reason": "low: Audio peaks near full scale, with no clipping detected.", "revisions": 0}}
status: "opened"
---

## What changes at the end of design

Today an IASO agent can suggest a study during an intent loop. The owner chooses a depth, then opens the written study from the study room.

This branch adds a design preview to plan review. When review passes, IASO publishes the preview and opens its page in the browser. The page compares the current behavior with what would change if the branch lands. A plan returned for revision stays in design review.

```mermaid
flowchart LR
  subgraph Today
    Idea[Study idea] --> Choice[Choose depth] --> Page[Written study] --> Select[Open study]
  end
  subgraph Proposed
    Plan[Reviewed design] --> Preview[Written design preview] --> Browser[Browser opens on preview]
  end
```

### When the preview becomes visible

Watch where the plan goes while review still has findings, and where it goes once those findings are resolved. The browser opens on the written study while optional clips can continue rendering.

```video
when-the-preview-opens
```

Written from: INT-152 Preview the proposed product design when an intent loop finishes design, SR-491 An intent loop creates a study of its reviewed design, SR-492 The browser opens automatically on a new design preview, SR-493 A design preview uses diagrams and Manim where they explain the change
